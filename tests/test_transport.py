import json
import unittest
from unittest.mock import patch

from starlette.testclient import TestClient

from moodle_mcp import server, transport

ACCEPT = {"Accept": "application/json, text/event-stream",
          "Content-Type": "application/json"}
INITIALIZE = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {},
    "clientInfo": {"name": "test", "version": "1"}}}


def env(values):
    """Patch transport.getenv so a local .env file cannot leak into the test."""
    return patch.object(transport, "getenv", lambda key, default=None: values.get(key, default))


def rpc_result(response):
    """Parse a JSON or single-event SSE JSON-RPC response."""
    if response.headers["content-type"].startswith("text/event-stream"):
        data = [line[5:].strip() for line in response.text.splitlines() if line.startswith("data:")]
        return json.loads(data[-1])
    return response.json()


class TransportConfigTests(unittest.TestCase):
    def test_default_is_stdio(self):
        with env({}):
            self.assertEqual(transport.resolve_transport(), transport.STDIO)

    def test_http_aliases(self):
        for value in ("streamable-http", "http", " HTTP "):
            with env({"MOODLE_MCP_TRANSPORT": value}):
                self.assertEqual(transport.resolve_transport(), transport.HTTP)

    def test_invalid_transport(self):
        with env({"MOODLE_MCP_TRANSPORT": "sse"}), self.assertRaises(ValueError):
            transport.resolve_transport()

    def test_loopback_defaults(self):
        with env({}):
            config = transport.resolve_http_config()
        self.assertEqual((config.host, config.port, config.stateless), ("127.0.0.1", 8000, True))
        self.assertIn("localhost:*", config.allowed_hosts)
        self.assertIn("http://localhost:*", config.allowed_origins)

    def test_public_bind_requires_allowed_hosts(self):
        with env({"MOODLE_MCP_HOST": "0.0.0.0"}), self.assertRaises(ValueError):
            transport.resolve_http_config()

    def test_public_bind_with_allowed_hosts(self):
        with env({"MOODLE_MCP_HOST": "0.0.0.0",
                  "MOODLE_MCP_ALLOWED_HOSTS": "moodle.example.com, localhost:8000",
                  "MOODLE_MCP_STATELESS_HTTP": "false"}):
            config = transport.resolve_http_config()
        self.assertEqual(config.allowed_hosts, ["moodle.example.com", "localhost:8000"])
        self.assertEqual(config.allowed_origins,
                         ["https://moodle.example.com", "http://localhost:8000"])
        self.assertFalse(config.stateless)

    def test_explicit_origins(self):
        with env({"MOODLE_MCP_ALLOWED_HOSTS": "a.example",
                  "MOODLE_MCP_ALLOWED_ORIGINS": "https://b.example"}):
            self.assertEqual(transport.resolve_http_config().allowed_origins, ["https://b.example"])

    def test_invalid_values(self):
        for values in ({"MOODLE_MCP_PORT": "abc"}, {"MOODLE_MCP_PORT": "70000"},
                       {"MOODLE_MCP_STATELESS_HTTP": "maybe"},
                       {"MOODLE_MCP_ALLOWED_HOSTS": "*"},
                       {"MOODLE_MCP_ALLOWED_HOSTS": "https://x.example"}):
            with self.subTest(values=values), env(values), self.assertRaises(ValueError):
                transport.resolve_http_config()


class MainTests(unittest.TestCase):
    def test_stdio_runs_unchanged(self):
        with env({}), patch.object(server.mcp, "run") as run, \
                patch.object(transport, "run_http") as run_http:
            server.main()
        run.assert_called_once_with()
        run_http.assert_not_called()

    def test_http_runs_uvicorn_app(self):
        with env({"MOODLE_MCP_TRANSPORT": "http"}), patch.object(server.mcp, "run") as run, \
                patch.object(transport, "run_http") as run_http:
            server.main()
        run.assert_not_called()
        run_http.assert_called_once()

    def test_bad_config_exits(self):
        with env({"MOODLE_MCP_TRANSPORT": "carrier-pigeon"}), \
                patch.object(server.mcp, "run") as run, self.assertRaises(SystemExit) as exit_:
            server.main()
        self.assertEqual(exit_.exception.code, 1)
        run.assert_not_called()


class HttpAppTests(unittest.TestCase):
    def setUp(self):
        with env({"MOODLE_MCP_HOST": "0.0.0.0", "MOODLE_MCP_ALLOWED_HOSTS": "moodle.example.com"}):
            config = transport.resolve_http_config()
        self.client = TestClient(transport.build_http_app(server.mcp, config),
                                 base_url="https://moodle.example.com")
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def post(self, body, **headers):
        return self.client.post("/mcp", json=body, headers={**ACCEPT, **headers})

    def test_healthz(self):
        response = self.client.get("/healthz")
        self.assertEqual((response.status_code, response.text), (200, "ok"))

    def test_initialize_without_origin(self):
        response = self.post(INITIALIZE)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("mcp-session-id", response.headers)  # stateless
        self.assertEqual(rpc_result(response)["result"]["serverInfo"]["name"], "moodle-mcp")

    def test_allowed_origin(self):
        self.assertEqual(self.post(INITIALIZE, Origin="https://moodle.example.com").status_code, 200)

    def test_rejects_foreign_host(self):
        self.assertEqual(self.post(INITIALIZE, Host="attacker.example").status_code, 421)

    def test_rejects_foreign_origin(self):
        self.assertEqual(self.post(INITIALIZE, Origin="https://attacker.example").status_code, 403)

    def test_tools_list(self):
        response = self.post({"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                             **{"MCP-Protocol-Version": "2025-06-18"})
        self.assertEqual(response.status_code, 200)
        names = {tool["name"] for tool in rpc_result(response)["result"]["tools"]}
        self.assertIn("get_my_courses", names)


if __name__ == "__main__":
    unittest.main()
