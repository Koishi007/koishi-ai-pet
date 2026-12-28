"""MCP 传输：假 stdio server 往返、入站请求、HTTP JSON 与 SSE。"""

import json
import sys
import threading

import httpx
import pytest

from pet.tools.mcp import client as mcp_client
from pet.tools.mcp.client import (HttpTransport, McpClient, McpError,
                                  StdioTransport)
from pet.tools.mcp.config import ServerConfig

_FAKE_SERVER = '''
import json
import sys

sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")

TOOLS = [
    {"name": "echo", "description": "回声",
     "inputSchema": {"type": "object",
                     "properties": {"text": {"type": "string"}},
                     "required": ["text"]}},
    {"name": "ask_ping", "description": "先 ping 客户端",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "ask_elicit", "description": "先发 elicitation",
     "inputSchema": {"type": "object", "properties": {}}},
]

for line in sys.stdin:
    msg = json.loads(line)
    method = msg.get("method")
    if method == "initialize":
        result = {"protocolVersion": "2025-03-26",
                  "serverInfo": {"name": "fake", "version": "1.0"}}
    elif method == "tools/list":
        if msg.get("params", {}).get("cursor"):
            result = {"tools": TOOLS[1:]}
        else:
            result = {"tools": TOOLS[:1], "nextCursor": "page2"}
    elif method == "tools/call":
        name = msg["params"]["name"]
        if name == "ask_ping":
            print(json.dumps({"jsonrpc": "2.0", "id": 999,
                              "method": "ping"}), flush=True)
            reply = json.loads(sys.stdin.readline())
            text = "pong" if reply.get("result") == {} else "bad"
        elif name == "ask_elicit":
            print(json.dumps({
                "jsonrpc": "2.0", "id": 1000,
                "method": "elicitation/create",
                "params": {
                    "mode": "form", "message": "allow?",
                    "requestedSchema": {
                        "type": "object",
                        "properties": {"decision": {
                            "type": "string",
                            "enum": ["allow_once", "deny"]}},
                        "required": ["decision"]}}}), flush=True)
            reply = json.loads(sys.stdin.readline())
            text = (reply.get("result") or {}).get("content", {}).get(
                "decision", "bad")
        else:
            text = msg["params"]["arguments"]["text"]
        result = {"content": [{"type": "text", "text": text}]}
    elif "id" not in msg:
        continue
    else:
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"],
                          "error": {"code": -32601, "message": "no"}}),
              flush=True)
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": msg["id"],
                      "result": result}), flush=True)
'''


def _answer_elicit(method, params):
    if method != "elicitation/create":
        return None
    labels = params["requestedSchema"]["properties"]["decision"]["enum"]
    return {"action": "accept", "content": {"decision": labels[0]}}


@pytest.fixture
def stdio_client(tmp_path):
    script = tmp_path / "fake_server.py"
    script.write_text(_FAKE_SERVER, encoding="utf-8")
    cfg = ServerConfig(name="fake", command=sys.executable,
                       args=[str(script)], connect_timeout_s=10)
    client = McpClient(cfg, request_handler=_answer_elicit)
    client.connect()
    yield client
    client.close()


class TestStdio:
    def test_handshake_and_pagination(self, stdio_client):
        assert stdio_client.protocol_version == "2025-03-26"
        assert stdio_client.server_info["name"] == "fake"
        names = [t["name"] for t in stdio_client.list_tools()]
        assert names == ["echo", "ask_ping", "ask_elicit"]

    def test_call_roundtrip(self, stdio_client):
        result = stdio_client.call_tool("echo", {"text": "你好"}, 5)
        assert result["content"][0]["text"] == "你好"

    def test_child_env_defaults_to_utf8(self, monkeypatch):
        captured = {}

        class FakeProc:
            stdout = []
            stderr = []

            def poll(self):
                return None

        def fake_popen(argv, **kwargs):
            captured.update(kwargs)
            return FakeProc()

        monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
        monkeypatch.setattr(mcp_client.subprocess, "Popen", fake_popen)
        StdioTransport("fake", "python", [], {}).start()
        assert captured["env"]["PYTHONIOENCODING"] == "utf-8"
        StdioTransport("fake", "python", [],
                       {"PYTHONIOENCODING": "gbk"}).start()
        assert captured["env"]["PYTHONIOENCODING"] == "gbk"

    def test_inbound_ping_answered(self, stdio_client):
        result = stdio_client.call_tool("ask_ping", {}, 5)
        assert result["content"][0]["text"] == "pong"

    def test_inbound_elicitation_answered(self, stdio_client):
        result = stdio_client.call_tool("ask_elicit", {}, 5)
        assert result["content"][0]["text"] == "allow_once"

    def test_dead_process_raises(self, stdio_client):
        stdio_client.close()
        with pytest.raises(McpError):
            stdio_client.call_tool("echo", {"text": "x"}, 5)


def _http_transport(handler, request_handler=None) -> HttpTransport:
    transport = HttpTransport("remote", "https://example.com/mcp", {},
                              request_handler=request_handler)
    transport._client = httpx.Client(
        transport=httpx.MockTransport(handler))
    return transport


class TestHttp:
    def test_json_response_and_session(self):
        seen = []

        def handler(request):
            seen.append(request)
            body = json.loads(request.content)
            return httpx.Response(
                200, json={"jsonrpc": "2.0", "id": body["id"],
                           "result": {"ok": True}},
                headers={"Mcp-Session-Id": "sess-1"})

        transport = _http_transport(handler)
        assert transport.request("tools/list", {}, 5) == {"ok": True}
        transport.request("tools/list", {}, 5)
        assert seen[0].headers["Accept"] == \
            "application/json, text/event-stream"
        assert seen[1].headers["Mcp-Session-Id"] == "sess-1"

    def test_sse_response(self):
        def handler(request):
            body = json.loads(request.content)
            payload = json.dumps({"jsonrpc": "2.0", "id": body["id"],
                                  "result": {"tools": []}})
            return httpx.Response(
                200, text=f"event: message\ndata: {payload}\n\n",
                headers={"Content-Type": "text/event-stream"})

        transport = _http_transport(handler)
        assert transport.request("tools/list", {}, 5) == {"tools": []}

    def test_sse_elicitation_reply(self):
        replies = []
        answered = threading.Event()

        def handler(request):
            body = json.loads(request.content)
            if body.get("method") == "tools/call":
                messages = [
                    {"jsonrpc": "2.0", "id": 900,
                     "method": "elicitation/create",
                     "params": {"mode": "form", "message": "allow?",
                                "requestedSchema": {
                                    "type": "object",
                                    "properties": {"decision": {
                                        "type": "string",
                                        "enum": ["allow_once", "deny"]}},
                                    "required": ["decision"]}}},
                    {"jsonrpc": "2.0", "id": body["id"],
                     "result": {"content": []}},
                ]
                text = "".join(
                    "event: message\ndata: " + json.dumps(item) + "\n\n"
                    for item in messages)
                return httpx.Response(
                    200, text=text,
                    headers={"Content-Type": "text/event-stream"})
            replies.append(body)
            answered.set()
            return httpx.Response(202)

        transport = _http_transport(handler, request_handler=_answer_elicit)
        result = transport.request("tools/call", {"name": "x"}, 5)
        assert result == {"content": []}
        assert answered.wait(3)
        assert replies[0]["id"] == 900
        assert replies[0]["result"]["content"]["decision"] == "allow_once"

    def test_http_error(self):
        transport = _http_transport(
            lambda request: httpx.Response(500, text="boom"))
        with pytest.raises(McpError):
            transport.request("tools/list", {}, 5)


class TestSessionExpiry:
    def _client(self, expire_on):
        counts = {}

        def handler(request):
            body = json.loads(request.content)
            method = body.get("method")
            counts[method] = counts.get(method, 0) + 1
            if method == expire_on and counts[method] == 1:
                return httpx.Response(404, text="session gone")
            if method == "initialize":
                result = {"protocolVersion": "2025-06-18",
                          "serverInfo": {"name": "remote"}}
            elif method == "tools/list":
                result = {"tools": [{"name": "echo"}]}
            else:
                result = {"content": []}
            if "id" not in body:
                return httpx.Response(202)
            return httpx.Response(
                200, json={"jsonrpc": "2.0", "id": body["id"],
                           "result": result},
                headers={"Mcp-Session-Id": "sess-1"})

        cfg = ServerConfig(name="remote", url="https://example.com/mcp",
                           connect_timeout_s=5)
        client = McpClient(cfg)
        client._transport._client = httpx.Client(
            transport=httpx.MockTransport(handler))
        client.connect()
        return client, counts

    def test_list_tools_retries_after_404(self):
        client, counts = self._client("tools/list")
        tools = client.list_tools()
        assert [t["name"] for t in tools] == ["echo"]
        assert counts["tools/list"] == 2
        assert counts["initialize"] == 2

    def test_call_tool_not_retried_after_404(self):
        client, counts = self._client("tools/call")
        with pytest.raises(McpError):
            client.call_tool("echo", {}, 5)
        assert counts["tools/call"] == 1
        assert counts["initialize"] == 2
