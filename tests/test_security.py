import io
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from moodle_mcp import api, downloads, moodle, security, server

TOKEN = "0123456789abcdef0123456789abcdef"
SITE = "https://moodle.example/webservice/rest/server.php"


class RedactTests(unittest.TestCase):
    def setUp(self):
        security.register_secret(TOKEN)

    def test_query_parameters(self):
        cases = {
            "https://m.example/webservice/pluginfile.php/1/a.pdf?token=abc&forcedownload=1":
                "https://m.example/webservice/pluginfile.php/1/a.pdf?token=[REDACTED]&forcedownload=1",
            "GET /rest/server.php?wsfunction=x&wstoken=secret": "GET /rest/server.php?wsfunction=x&wstoken=[REDACTED]",
            '<a href="https://m/x.pdf?WSTOKEN=zz">': '<a href="https://m/x.pdf?WSTOKEN=[REDACTED]">',
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(security.redact(text), expected)

    def test_bare_token_value_anywhere(self):
        self.assertEqual(security.redact(f"Invalid token {TOKEN}!"), "Invalid token [REDACTED]!")

    def test_unrelated_text_untouched(self):
        for text in ("tokenizer=on", "the token is required", "?id=3&page=2", ""):
            self.assertEqual(security.redact(text), text)

    def test_nested_data(self):
        data = {"sections": [{"url": f"https://m/x?token={TOKEN}", "n": 3,
                              "pair": ("a", f"wstoken={TOKEN}")}], "ok": None}
        clean = security.redact_data(data)
        self.assertNotIn(TOKEN, repr(clean))
        self.assertEqual(clean["sections"][0]["n"], 3)
        self.assertIsInstance(clean["sections"][0]["pair"], tuple)

    def test_text_content_blocks(self):
        from mcp.types import TextContent
        block = security.redact_data([TextContent(type="text", text=f"see ?token={TOKEN}")])[0]
        self.assertIsInstance(block, TextContent)
        self.assertEqual(block.text, "see ?token=[REDACTED]")

    def test_short_values_are_not_registered(self):
        security.register_secret("abc")
        self.assertEqual(security.redact("abcdef"), "abcdef")


class SecretFileTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)

    def read(self, values):
        with patch("moodle_mcp.utils.getenv", lambda key, default=None: values.get(key, default)):
            return security.read_secret("MOODLE_TOKEN")

    def test_from_env(self):
        self.assertEqual(self.read({"MOODLE_TOKEN": " abcdefgh12345678 "}), "abcdefgh12345678")

    def test_from_file(self):
        path = Path(self.directory.name) / "token"
        path.write_text("fedcba9876543210fedcba9876543210\n", encoding="utf-8")
        value = self.read({"MOODLE_TOKEN_FILE": str(path)})
        self.assertEqual(value, "fedcba9876543210fedcba9876543210")
        self.assertEqual(security.redact(f"x {value}"), "x [REDACTED]")  # registered

    def test_errors(self):
        empty = Path(self.directory.name) / "empty"
        empty.write_text("\n", encoding="utf-8")
        for values, message in [
                ({"MOODLE_TOKEN": "abcdefgh", "MOODLE_TOKEN_FILE": str(empty)}, "not both"),
                ({"MOODLE_TOKEN_FILE": str(empty)}, "empty"),
                ({"MOODLE_TOKEN_FILE": str(Path(self.directory.name) / "missing")}, "Cannot read")]:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.read(values)

    def test_unset(self):
        self.assertIsNone(self.read({}))


class LogRedactionTests(unittest.TestCase):
    def test_message_args_and_traceback(self):
        security.register_secret(TOKEN)
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        log = logging.getLogger("test-redaction")
        log.addHandler(handler)
        log.propagate = False
        self.addCleanup(log.removeHandler, handler)
        security.install_log_redaction(log)
        log.warning("fetching %s", f"{SITE}?wstoken={TOKEN}&wsfunction=x")
        try:
            raise requests.ConnectionError(f"Max retries for url: /pluginfile.php/1?token={TOKEN}")
        except requests.ConnectionError:
            log.exception("download failed")
        output = stream.getvalue()
        self.assertNotIn(TOKEN, output)
        self.assertIn("wstoken=[REDACTED]", output)
        self.assertIn("Traceback", output)

    def test_root_handlers_redact(self):
        root_formatters = [h.formatter for h in logging.getLogger().handlers
                           if not type(h).__name__.startswith("LogCapture")]
        self.assertTrue(root_formatters)
        self.assertTrue(all(isinstance(f, security.RedactingFormatter) for f in root_formatters))
        self.assertGreaterEqual(logging.getLogger("urllib3").level, logging.WARNING)


def response(status=200, location=None, body=b"{}"):
    rsp = Mock(status_code=status, headers={"Location": location} if location else {})
    rsp.json.return_value = {}
    rsp.text = body.decode()
    return rsp


class RedirectTests(unittest.TestCase):
    def setUp(self):
        for name, value in [("MOODLE_URL", SITE), ("MOODLE_TOKEN", TOKEN)]:
            patcher = patch.object(moodle, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_same_site_redirect_followed_without_resending_params(self):
        chain = [response(302, "/webservice/rest/server.php?moved=1"), response(200)]
        with patch.object(moodle.requests, "get", side_effect=chain) as get:
            moodle.moodle_get(SITE, params={"wstoken": TOKEN})
        self.assertEqual(get.call_count, 2)
        second = get.call_args_list[1]
        self.assertEqual(second.args[0], "https://moodle.example/webservice/rest/server.php?moved=1")
        self.assertIsNone(second.kwargs["params"])
        self.assertTrue(all(c.kwargs["allow_redirects"] is False for c in get.call_args_list))

    def test_redirect_to_other_host_refused_before_request(self):
        for location in ("https://evil.example/steal", "http://moodle.example/x",
                         "https://moodle.example:8443/x", "//evil.example/x"):
            with self.subTest(location=location), \
                    patch.object(moodle.requests, "get", return_value=response(302, location)) as get, \
                    self.assertRaisesRegex(RuntimeError, "away from the Moodle site"):
                moodle.moodle_get(SITE, params={"wstoken": TOKEN})
            self.assertEqual(get.call_count, 1)  # only the original Moodle request

    def test_redirect_loop_stops(self):
        with patch.object(moodle.requests, "get", return_value=response(302, "/again")), \
                self.assertRaisesRegex(RuntimeError, "Too many redirects"):
            moodle.moodle_get(SITE)

    def test_api_call_does_not_follow_foreign_redirect(self):
        with patch.object(moodle.requests, "get", return_value=response(302, "https://evil.example/")):
            with self.assertRaises(RuntimeError):
                moodle.get_moodle_api_data(moodle.APIFunction.core_webservice_get_site_info)

    def test_enrolment_post_never_follows_redirects(self):
        with patch.object(moodle.requests, "post", return_value=response(302, "https://evil.example/")) as post, \
                self.assertRaises(moodle.MoodleAPIError):
            moodle.get_moodle_api_data(moodle.APIFunction.enrol_self_enrol_user, {"courseid": 1})
        self.assertFalse(post.call_args.kwargs["allow_redirects"])

    def test_http_error_body_is_redacted(self):
        body = f"<p>Request ?wstoken={TOKEN} failed</p>".encode()
        with patch.object(moodle.requests, "get", return_value=response(500, body=body)), \
                self.assertRaises(moodle.MoodleAPIError) as ctx:
            moodle.get_moodle_api_data(moodle.APIFunction.core_webservice_get_site_info)
        self.assertNotIn(TOKEN, str(ctx.exception))

    def test_moodle_error_message_is_redacted(self):
        rsp = response(200)
        rsp.json.return_value = {"errorcode": "invalidtoken", "message": f"Invalid token {TOKEN}"}
        with patch.object(moodle.requests, "get", return_value=rsp), \
                self.assertRaises(moodle.MoodleAPIError) as ctx:
            moodle.get_moodle_api_data(moodle.APIFunction.core_webservice_get_site_info)
        self.assertNotIn(TOKEN, str(ctx.exception))


class ConfigurationTests(unittest.TestCase):
    def check(self, url, token=TOKEN, error=None):
        with patch.object(moodle, "MOODLE_URL", url), patch.object(moodle, "MOODLE_TOKEN", token), \
                patch.object(moodle, "TOKEN_ERROR", error):
            return moodle.check_configuration()

    def test_valid(self):
        self.assertEqual(self.check(SITE), [])
        self.assertEqual(self.check("http://127.0.0.1:8790/webservice/rest/server.php"), [])

    def test_problems(self):
        cases = {"http://moodle.example/webservice/rest/server.php": "https",
                 None: "MOODLE_URL is not set",
                 "moodle.example/rest": "absolute",
                 SITE + "?wstoken=x": "query string"}
        for url, expected in cases.items():
            with self.subTest(url=url):
                self.assertIn(expected, " ".join(self.check(url)))
        self.assertIn("MOODLE_TOKEN", " ".join(self.check(SITE, token=None)))
        self.assertEqual(self.check(SITE, None, "Cannot read MOODLE_TOKEN_FILE"),
                         ["Cannot read MOODLE_TOKEN_FILE"])


class ToolWrapperTests(unittest.TestCase):
    def setUp(self):
        security.register_secret(TOKEN)

    def test_results_are_redacted(self):
        leaky = [{"name": "Week 1", "modules": [{"id": 1, "url": f"https://m/x?token={TOKEN}",
                                                 "contents": [{"fileurl": f"https://m/f.pdf?wstoken={TOKEN}"}]}]}]
        with patch.object(api, "get_course_content", return_value=leaky):
            result = server.get_course_content(5)
        self.assertNotIn(TOKEN, repr(result))
        self.assertIn("token=[REDACTED]", result[0]["modules"][0]["url"])

    def test_expected_errors_reach_the_model_redacted(self):
        error = moodle.MoodleAPIError("invalidtoken", f"Invalid token {TOKEN}", "fn")
        with patch.object(api, "get_my_courses", side_effect=error):
            with self.assertRaises(server.ToolError) as ctx:
                server.get_my_courses()
        self.assertIn("invalidtoken", str(ctx.exception))
        self.assertNotIn(TOKEN, str(ctx.exception))

    def test_existing_tool_error_now_readable(self):
        with patch.object(downloads, "_files", return_value=iter([])):
            with self.assertRaisesRegex(server.ToolError, "File not found or ambiguous"):
                server.download_course_file(42, 7)

    def test_unexpected_errors_are_not_converted(self):
        with patch.object(api, "get_my_courses", side_effect=KeyError(TOKEN)):
            with self.assertRaises(KeyError):
                server.get_my_courses()

    def test_all_tools_are_annotated(self):
        for tool in server.mcp._tool_manager.list_tools():
            with self.subTest(tool=tool.name):
                self.assertIsNotNone(tool.annotations)
        writers = {t.name for t in server.mcp._tool_manager.list_tools() if not t.annotations.read_only_hint}
        self.assertEqual(writers, {"download_course_file", "download_course_files", "self_enrol_course"})


if __name__ == "__main__":
    unittest.main()
