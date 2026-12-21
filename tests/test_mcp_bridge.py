"""MCP 注册桥接：注册形状、确认判定、异步回执、per-server 锁。"""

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

    def __init__(self, cfg):
        self.cfg = cfg
        self.server_info = {"name": "fake", "version": "1.0"}
        self.alive = True

    def connect(self):
        if self.fail_connect:
            raise McpError("连不上")

    def list_tools(self):
        return list(self.tools)

    def call_tool(self, name, arguments, timeout):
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
        monkeypatch.setattr(TOOL_CTX, "confirm", lambda request: False)
        registry = ToolRegistry()
        register_servers(registry, [_cfg()])
        out = registry.get_method("fake__delete").handler()
        assert "error" in out
        assert _FakeClient.calls == []


class TestCall:
    def test_sync_result(self, monkeypatch):
        monkeypatch.setattr(TOOL_CTX, "confirm", lambda request: True)
        registry = ToolRegistry()
        register_servers(registry, [_cfg()])
        out = registry.get_method("fake__read").handler(path="a.txt")
        assert out["body"] == "read done"

    def test_async_receipt(self, monkeypatch):
        _FakeClient.delay = 0.6
        receipts = []
        done = threading.Event()

        def complete(call_id, brief, ok=True):
            receipts.append((call_id, brief, ok))
            done.set()

        monkeypatch.setattr(bridge, "_INLINE_MAX_S", 0.1)
        monkeypatch.setattr(TOOL_CTX, "confirm", lambda request: True)
        monkeypatch.setattr(TOOL_CTX, "complete_async", complete)
        monkeypatch.setattr(type(TOOL_CTX), "current_call_id",
                            property(lambda self: "c9"))
        registry = ToolRegistry()
        register_servers(registry, [_cfg(timeout_s=5)])
        out = registry.get_method("fake__slow").handler()
        assert isinstance(out["headline"], str) and out["headline"]
        assert done.wait(3)
        assert receipts[0][0] == "c9"
        assert receipts[0][2] is True
        assert "slow done" in receipts[0][1]

    def test_lock_queue_timeout(self, monkeypatch):
        _FakeClient.delay = 1.2
        monkeypatch.setattr(bridge, "_INLINE_MAX_S", 0.1)
        receipts = []
        done = threading.Event()

        def complete(call_id, brief, ok=True):
            receipts.append((brief, ok))
            done.set()

        monkeypatch.setattr(TOOL_CTX, "confirm", lambda request: True)
        monkeypatch.setattr(TOOL_CTX, "complete_async", complete)
        registry = ToolRegistry()
        register_servers(registry, [_cfg(timeout_s=0.5)])
        handler = registry.get_method("fake__slow").handler
        first = threading.Thread(target=lambda: handler(), daemon=True)
        first.start()
        time.sleep(0.1)
        out = handler()
        assert isinstance(out["headline"], str) and out["headline"]
        assert done.wait(3)
        assert receipts[0][1] is False
        first.join(3)
        # 等第一条调用的回执线程收尾，避免守护线程跨用例运行
        deadline = time.monotonic() + 3
        while len(receipts) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert len(receipts) == 2
