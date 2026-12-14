import importlib
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import jsonschema
import pytest
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_auth import parse, rpc  # noqa: E402

PROJECT = {"@id": "p1", "@type": "Project", "name": "n", "created": "2024-01-01T00:00:00Z",
           "description": "d", "defaultBranch": {"@id": "b1"}}


class SysmlApi(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/projects":
            status, body = 200, [PROJECT]
        elif self.path == "/projects/p1":
            status, body = 200, PROJECT
        else:
            status, body = 404, {"error": "not found"}
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def client(monkeypatch):
    api = ThreadingHTTPServer(("127.0.0.1", 0), SysmlApi)
    threading.Thread(target=api.serve_forever, daemon=True).start()
    monkeypatch.setenv("SYSMLV2_URL", f"http://127.0.0.1:{api.server_address[1]}")
    monkeypatch.setenv("READ_ONLY", "false")
    for name in ("AUTH_ISSUER_URL", "MCP_BASE_URL", "JWKS_URL", "JWT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    import server
    server = importlib.reload(server)
    with TestClient(server.mcp.http_app(path="/mcp")) as c:
        init = rpc(c, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "test", "version": "1"}}, "token")
        session = init.headers.get("mcp-session-id")
        rpc(c, "notifications/initialized", token_value="token", session=session, id_=None)
        yield lambda method, params: parse(rpc(c, method, params, "token", session, id_=2))
    api.shutdown()


def tool_schemas(call):
    return {t["name"]: t for t in call("tools/list", {})["result"]["tools"]}


@pytest.mark.parametrize("name,arguments", [("get_projects", {}), ("get_project_by_id", {"projectId": "p1"})])
def test_results_match_output_schema(client, name, arguments):
    schema = tool_schemas(client)[name]["outputSchema"]
    result = client("tools/call", {"name": name, "arguments": arguments})["result"]
    assert result["isError"] is False, result
    jsonschema.validate(result["structuredContent"], schema)
    assert "@id" in json.dumps(schema)


def test_input_schema_uses_json_ld_names(client):
    body = tool_schemas(client)["post_project"]["inputSchema"]
    assert "@id" in json.dumps(body)


def test_api_errors_are_tool_errors(client):
    result = client("tools/call", {"name": "get_project_by_id", "arguments": {"projectId": "missing"}})["result"]
    assert result["isError"] is True
    assert "HTTP 404" in result["content"][0]["text"]
