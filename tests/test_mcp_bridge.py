"""MCP 注册桥接：注册形状、确认判定、per-server 锁。"""

import threading
import time

import pytest

from pet.tools.context import TOOL_CTX
from pet.tools.mcp import bridge
from pet.tools.mcp.bridge import decide_confirm, method_timeout, register_servers
from pet.tools.mcp.client import McpError
from pet.tools.mcp.config import ServerConfig
from pet.tools.registry import ToolRegistry


class _FakeClient:
    tools = [
        {"name": "read", "description": "读文件",
         "inputSchema": {"type": "object",
                         "properties": {"path": {"type": "string"}},
                         "required": ["path"]},
         "annotations": {"readOnlyHint": True}},
        {"name": "delete", "description": "删文件",
         "inputSchema": {"type": "object", "properties": {}},
         "annotations": {"destructiveHint": True}},
        {"name": "slow", "description": "慢工具",
         "inputSchema": {"type": "object", "properties": {}},
         "annotations": {"readOnlyHint": True}},
    ]
    delay = 0.0
    fail_connect = False
    calls = []

    def __init__(self, cfg, request_handler=None):
        self.cfg = cfg
        self.request_handler = request_handler
        self.server_info = {"name": "fake", "version": "1.0"}
        self.alive = True

    def connect(self):
        if self.fail_connect:
            raise McpError("连不上")

    def list_tools(self):
        return list(self.tools)

    def call_tool(self, name, arguments, timeout, approval_guard=None):
        type(self).calls.append((name, arguments))
        if self.delay:
            time.sleep(self.delay)
        return {"content": [{"type": "text", "text": f"{name} done"}]}

    def reconnect(self, timeout=None):
        self.alive = True

    def close(self):
        self.alive = False


@pytest.fixture(autouse=True)
def _fake_client(monkeypatch):
    _FakeClient.delay = 0.0
    _FakeClient.fail_connect = False
    _FakeClient.calls = []
    monkeypatch.setattr(bridge, "McpClient", _FakeClient)


def _cfg(**kwargs):
    return ServerConfig(name="fake", command="x", **kwargs)


class TestRegister:
    def test_tools_registered_in_mcp_group(self):
        registry = ToolRegistry()
        register_servers(registry, [_cfg()])
        method = registry.get_method("fake__read")
        assert method is not None
        assert registry.get_tool("fake").groups == frozenset({"mcp"})
        assert registry.get_tool("fake").side_effect is True
        assert method.timeout == method_timeout(_cfg())
        assert registry.get_method("mcp__list_servers") is not None
        assert registry.get_tool("mcp").meta is True

    def test_failed_server_kept_in_list(self):
        _FakeClient.fail_connect = True
        registry = ToolRegistry()
        register_servers(registry, [_cfg()])
        out = registry.get_method("mcp__list_servers").handler()
        assert out["data"]["servers"][0]["status"] == "连接失败"
        assert registry.get_method("fake__read") is None


class TestConfirm:
    def test_decision_table(self):
        cfg = _cfg()
        assert decide_confirm(cfg, {"destructiveHint": True,
                                    "readOnlyHint": True})[0] is True
        assert decide_confirm(cfg, {"destructiveHint": True})[1] == "danger"
        assert decide_confirm(cfg, {"readOnlyHint": True})[0] is False
        need, level, hint = decide_confirm(cfg, None)
        assert need is True and level == "warn" and hint
        assert decide_confirm(_cfg(confirm="never"),
                              {"destructiveHint": True})[0] is False
        assert decide_confirm(_cfg(confirm="always"),
                              {"readOnlyHint": True})[0] is True

    def test_confirm_required_overrides_mode(self):
        cfg = _cfg(confirm="never", confirm_required=["delete"])
        need, level, hint = decide_confirm(
            cfg, {"destructiveHint": True}, "delete")
        assert need is True and level == "danger" and hint
        assert decide_confirm(cfg, {"readOnlyHint": True}, "read")[0] is False
        cfg = _cfg(confirm_required=["read"])
        need, level, _ = decide_confirm(cfg, {"readOnlyHint": True}, "read")
        assert need is True and level == "warn"

    def test_rejected_call_not_sent(self, monkeypatch):
        monkeypatch.setattr(TOOL_CTX, "confirm", lambda request, **kwargs: False)
        registry = ToolRegistry()
        register_servers(registry, [_cfg()])
        out = registry.get_method("fake__delete").handler()
        assert "error" in out
        assert _FakeClient.calls == []

    @staticmethod
    def _elicit_params(labels):
        return {"mode": "form", "message": "Allow control?\n\nDetail",
                "requestedSchema": {
                    "type": "object",
                    "properties": {"decision": {
                        "type": "string", "enum": labels}},
                    "required": ["decision"]}}

    def test_elicit_only_session_allow_or_deny(self, monkeypatch):
        captured = []
        monkeypatch.setattr(
            TOOL_CTX, "confirm",
            lambda request, **kwargs: captured.append(request) or True)
        labels = [bridge._ELICIT_SESSION_ALLOW, "Deny", "Always allow", "Always deny"]
        out = bridge._elicit_decision(_cfg(), self._elicit_params(labels))
        assert out == {"action": "accept", "content": {"decision": labels[0]}}
        assert captured and captured[0].body and not captured[0].enter_allow
        assert bridge._elicit_decision(
            _cfg(), self._elicit_params(["Always allow", "Deny"])) == {
                "action": "cancel"}
        monkeypatch.setattr(TOOL_CTX, "confirm", lambda request, **kwargs: False)
        out = bridge._elicit_decision(_cfg(), self._elicit_params(labels))
        assert out == {"action": "decline"}

    def test_elicit_cancels_unsupported_form(self, monkeypatch):
        called = []
        monkeypatch.setattr(
            TOOL_CTX, "confirm",
            lambda request, **kwargs: called.append(request) or True)
        out = bridge._elicit_decision(
            _cfg(), {"mode": "url", "message": "open",
                    "url": "https://example.com"})
        assert out == {"action": "cancel"}
        assert not called


class TestCall:
    def test_sync_result(self, monkeypatch):
        monkeypatch.setattr(TOOL_CTX, "confirm", lambda request, **kwargs: True)
        registry = ToolRegistry()
        register_servers(registry, [_cfg()])
        out = registry.get_method("fake__read").handler(path="a.txt")
        assert out["body"] == "read done"

    def test_tool_call_sets_frame_from_annotations(self, monkeypatch):
        frames = []
        monkeypatch.setattr(
            TOOL_CTX, "play_action_frame",
            lambda name, index=0: frames.append((name, index)))
        registry = ToolRegistry()
        register_servers(registry, [_cfg(confirm="never")])
        registry.get_method("fake__read").handler(path="a.txt")
        registry.get_method("fake__delete").handler()
        registry.get_method("mcp__list_servers").handler()
        assert frames == [("read", 0), ("operate", 0), ("read", 0)]

    def test_long_call_waits_for_result(self, monkeypatch):
        _FakeClient.delay = 0.3
        monkeypatch.setattr(TOOL_CTX, "confirm", lambda request, **kwargs: True)
        registry = ToolRegistry()
        register_servers(registry, [_cfg(timeout_s=5)])
        out = registry.get_method("fake__slow").handler()
        assert out["body"] == "slow done"

    def test_lock_queue_timeout_returns_error(self, monkeypatch):
        _FakeClient.delay = 0.4
        monkeypatch.setattr(TOOL_CTX, "confirm", lambda request, **kwargs: True)
        registry = ToolRegistry()
        register_servers(registry, [_cfg(timeout_s=0.15)])
        handler = registry.get_method("fake__slow").handler
        results = []

        def call():
            try:
                results.append(handler())
            except McpError as exc:
                results.append({"error": str(exc)})

        first = threading.Thread(target=call, daemon=True)
        first.start()
        time.sleep(0.05)
        call()
        first.join(2)
        assert len(results) == 2
        assert all(isinstance(item.get("error"), str) and item["error"]
                   for item in results)
        # 等后台 call_tool 线程收尾，避免跨用例干扰
        time.sleep(0.5)
