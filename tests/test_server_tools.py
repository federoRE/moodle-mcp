import base64
import unittest
from unittest.mock import patch

from mcp.server.mcpserver import MCPServer
from starlette.testclient import TestClient

from moodle_mcp import reader, server, transport
from test_transport import ACCEPT, env, rpc_result

PROTOCOL = {"MCP-Protocol-Version": "2025-06-18"}


def tool_names(mcp_server):
    return {tool.name for tool in mcp_server._tool_manager.list_tools()}


class HiddenToolsTests(unittest.TestCase):
    def test_hidden_names_exist(self):
        # Guards against a rename silently leaving a local-disk tool exposed.
        self.assertTrue(set(server.HTTP_HIDDEN_TOOLS) <= tool_names(server.mcp))

    def test_hide_removes_only_local_tools(self):
        fresh = MCPServer("test")
        for name in (*server.HTTP_HIDDEN_TOOLS, "read_course_file", "get_my_courses"):
            fresh.add_tool(lambda: None, name=name)
        server.hide_tools_for_http(fresh)
        self.assertEqual(tool_names(fresh), {"read_course_file", "get_my_courses"})

    def test_new_tools_are_read_only(self):
        tools = {tool.name: tool for tool in server.mcp._tool_manager.list_tools()}
        for name in ("read_course_file", "view_course_page"):
            self.assertTrue(tools[name].annotations.read_only_hint, name)


class HttpToolCallTests(unittest.TestCase):
    def setUp(self):
        # The flag local Inspector tests use.
        with env({"MOODLE_MCP_CF_ACCESS_DISABLED": "true"}, with_access=False):
            config = transport.resolve_http_config()
        self.assertIsNone(config.cf_access)
        self.client = TestClient(transport.build_http_app(server.mcp, config),
                                 base_url="http://localhost:8000")
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def call(self, method, params=None):
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
        response = self.client.post("/mcp", json=body, headers={**ACCEPT, **PROTOCOL})
        self.assertEqual(response.status_code, 200)
        return rpc_result(response)["result"]

    def test_new_tools_listed(self):
        names = {tool["name"] for tool in self.call("tools/list")["tools"]}
        self.assertTrue({"read_course_file", "view_course_page"} <= names)

    def test_view_course_page_returns_image_content(self):
        fake = (b"\x89PNGfake", "png", 12, "lesson.pdf")
        with patch.object(reader, "view_course_page", return_value=fake) as view:
            result = self.call("tools/call", {"name": "view_course_page", "arguments": {
                "courseid": 42, "moduleid": 7, "page": 3}})
        view.assert_called_once_with(42, 7, None, None, 3)
        self.assertFalse(result.get("isError"))
        text, image = result["content"]
        self.assertEqual(text, {"type": "text", "text": "lesson.pdf: page 3 of 12"})
        self.assertEqual(image["type"], "image")
        self.assertEqual(image["mimeType"], "image/png")
        self.assertEqual(base64.b64decode(image["data"]), b"\x89PNGfake")

    def test_read_course_file_is_sent_once_as_plain_text(self):
        units = ["x" * 400 + "\n"] * 600  # 240,600 characters over 600 pages
        page = reader.paginate(units, "pdf", "big.pdf")
        with patch.object(reader, "read_course_file", return_value=page):
            result = self.call("tools/call", {"name": "read_course_file", "arguments": {
                "courseid": 42, "moduleid": 7}})
        self.assertNotIn("structuredContent", result)
        header, body = result["content"]
        self.assertEqual(body["text"], page["text"])
        self.assertLessEqual(len(header["text"]) + len(body["text"]), 101_000)
        self.assertIn(f"offset={page['next_offset']}", header["text"])
        self.assertIn("big.pdf: PDF, 600 pages", header["text"])

    def test_pages_may_be_a_number(self):
        page = reader.paginate(["one", "two", "three"], "pdf", "a.pdf", "3")
        with patch.object(reader, "read_course_file", return_value=page) as read:
            result = self.call("tools/call", {"name": "read_course_file", "arguments": {
                "courseid": 42, "moduleid": 7, "pages": 3}})
        self.assertFalse(result.get("isError"))
        read.assert_called_once_with(42, 7, None, None, "3", 0)

    def test_read_course_file_errors_are_tool_errors(self):
        with patch.object(reader, "read_course_file", side_effect=ValueError("Page 9 does not exist")):
            result = self.call("tools/call", {"name": "read_course_file", "arguments": {
                "courseid": 42, "moduleid": 7, "pages": "9"}})
        self.assertTrue(result["isError"])
        self.assertIn("Page 9 does not exist", result["content"][0]["text"])

    def test_unexpected_errors_stay_generic(self):
        leak = KeyError("https://moodle.example/x?token=private-token")
        with patch.object(reader, "read_course_file", side_effect=leak):
            result = self.call("tools/call", {"name": "read_course_file", "arguments": {
                "courseid": 42, "moduleid": 7}})
        self.assertTrue(result["isError"])
        self.assertEqual(result["content"][0]["text"], "Error executing tool read_course_file")


if __name__ == "__main__":
    unittest.main()
