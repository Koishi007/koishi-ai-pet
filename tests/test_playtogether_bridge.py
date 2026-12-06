"""控制桥：纯函数、桩桥联调、握手错误码与分档节流。

桩桥部分需要 node；缺失时跳过，不让无 Node 环境的 CI 红。
"""

import json
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from pet.playtogether.bridge import (
    REPLY_TIMEOUT_S, BridgeError, PlaytogetherBridgeClient, PlaytogetherBridgeProcess, bridge_dir,
    parse_ready_line, tool_timeout_for,
)

ROOT = Path(__file__).resolve().parent.parent
BRIDGE = ROOT / "game-bridge"
NODE = shutil.which("node")

needs_node = pytest.mark.skipif(
    NODE is None or not (BRIDGE / "src" / "index.js").is_file(),
    reason="需要 node 与 game-bridge/src/index.js")


class TestPureFunctions:
    def test_tool_timeout_always_exceeds_channel(self):
        assert tool_timeout_for(5) == REPLY_TIMEOUT_S + 5
        assert tool_timeout_for(10) == REPLY_TIMEOUT_S + 5
        assert tool_timeout_for(30) == 35.0

    def test_tool_timeout_has_floor(self):
        for reported in (0, 1, 5, None, "x"):
            assert tool_timeout_for(reported) >= REPLY_TIMEOUT_S + 5

    def test_ready_line_parsed(self):
        line = 'KOISHI_BRIDGE_READY {"port": 51234, "game": "stub", "protocol": 1}'
        parsed = parse_ready_line(line)
        assert parsed == {"port": 51234, "game": "stub", "protocol": 1}

    def test_non_ready_line_ignored(self):
        assert parse_ready_line("added 1 package in 2s") is None
        assert parse_ready_line("KOISHI_BRIDGE_READY not-json") is None

    def test_bridge_dir_resolves_repo_copy(self):
        assert Path(bridge_dir()).name == "game-bridge"
        assert Path(bridge_dir("/explicit")).as_posix() == "/explicit"


class TestProtocolContract:
    """Node 侧的协议校验，直接跑脚本断言稳定错误码。"""

    def run_protocol(self, snippet: str):
        script = (
            "const p = require('./src/protocol');"
            f"process.stdout.write(JSON.stringify((() => {{ {snippet} }})()));"
        )
        result = subprocess.run(
            [NODE, "-e", script], cwd=BRIDGE, capture_output=True, text=True,
            encoding="utf-8", check=True)
        return json.loads(result.stdout)

    @needs_node
    def test_version_mismatch_code(self):
        out = self.run_protocol(
            "return p.validateHello({id:'1', token:'t', version: 99});")
        assert out["code"] == "version_mismatch"
        assert out["supported"] == [1]

    @needs_node
    def test_bad_json_code(self):
        out = self.run_protocol("return p.parse('{not json');")
        assert out["code"] == "bad_message"

    @needs_node
    def test_missing_token_rejected(self):
        out = self.run_protocol("return p.validateHello({id:'1', version: 1});")
        assert out["code"] == "bad_message"


class TestReplyWaking:
    """回执唤醒排在先到的事件之后：事件入队、回执唤醒、按队列顺序执行。"""

    def client_with_pending_reply(self, waker, inline=False):
        client = PlaytogetherBridgeClient(0, "t")
        slot = {"event": threading.Event(), "result": None, "inline": inline}
        client._pending["call-1"] = slot
        client.reply_waker = waker
        client._on_message(json.dumps({"type": "reply", "id": "call-1", "ok": True}))
        return client, slot

    def test_reply_wake_is_handed_to_waker(self):
        queue = []
        client, slot = self.client_with_pending_reply(queue.append)
        assert slot["event"].is_set() is False
        assert len(queue) == 1
        queue[0]()
        assert slot["event"].is_set() is True

    def test_main_thread_waiter_is_woken_inline(self):
        """主线程在 wait 上阻塞时排空不会发生，唤醒必须就地完成。"""
        queue = []
        client, slot = self.client_with_pending_reply(queue.append, inline=True)
        assert queue == []
        assert slot["event"].is_set() is True

    def test_reply_wakes_directly_without_waker(self):
        client, slot = self.client_with_pending_reply(None)
        assert slot["event"].is_set() is True

    def test_earlier_event_runs_before_reply_wake(self):
        queue = []
        handled = []
        client = PlaytogetherBridgeClient(0, "t")
        client.on_event = lambda name, _payload: queue.append(lambda: handled.append(name))
        client.reply_waker = queue.append
        slot = {"event": threading.Event(), "result": None, "inline": False}
        client._pending["call-1"] = slot
        client._on_message(json.dumps({"type": "event", "event": "minecraft_chat"}))
        client._on_message(json.dumps({"type": "reply", "id": "call-1", "ok": True}))
        for step in queue:
            step()
        assert handled == ["minecraft_chat"]
        assert slot["event"].is_set() is True


class TestThrottle:
    def run_throttle(self, snippet: str):
        script = (
            "const {Throttle, CLASSES} = require('./src/throttle');"
            "let t = 0;"
            "const th = new Throttle({urgent: 1000, normal: 2000}, () => t);"
            f"const out = (() => {{ {snippet} }})();"
            "process.stdout.write(JSON.stringify(out));"
        )
        result = subprocess.run(
            [NODE, "-e", script], cwd=BRIDGE, capture_output=True, text=True,
            encoding="utf-8", check=True)
        return json.loads(result.stdout)

    @needs_node
    def test_immediate_class_never_merged(self):
        out = self.run_throttle(
            "const a = th.offer(CLASSES.IMMEDIATE, 'chat', {n:1});"
            "const b = th.offer(CLASSES.IMMEDIATE, 'chat', {n:2});"
            "return [a.emit, b.emit];")
        assert out == [True, True]

    @needs_node
    def test_urgent_class_merges_within_window(self):
        out = self.run_throttle(
            "const a = th.offer(CLASSES.URGENT, 'hurt', {n:1}, 1);"
            "const b = th.offer(CLASSES.URGENT, 'hurt', {n:2}, 2);"
            "return [a.emit, b.emit, th.flush().length];")
        assert out == [False, False, 0]

    @needs_node
    def test_urgent_keeps_most_severe(self):
        out = self.run_throttle(
            "th.offer(CLASSES.URGENT, 'hurt', {n:'minor'}, 1);"
            "th.offer(CLASSES.URGENT, 'hurt', {n:'severe'}, 9);"
            "t = 1000;"
            "return th.flush();")
        assert out[0]["payload"]["n"] == "severe"

    @needs_node
    def test_normal_window_longer_than_urgent(self):
        out = self.run_throttle(
            "th.offer(CLASSES.NORMAL, 'inv', {n:1});"
            "t = 999; const early = th.flush().length;"
            "t = 2000; const late = th.flush().length;"
            "return [early, late];")
        assert out == [0, 1]


@needs_node
class TestStubBridge:
    """桩桥联调：call 往返、event 接收、三种握手失败。"""

    def start_bridge(self, token="test-token", playtogether="stub", settings=None):
        proc = PlaytogetherBridgeProcess(
            node=NODE, directory=str(BRIDGE), playtogether=playtogether,
            settings=settings or {"event_merge_ms": 2000, "event_urgent_ms": 1000},
            token=token)
        ready = proc.start(timeout_s=30)
        return proc, ready

    def test_ready_line_reports_port_and_game(self):
        proc, ready = self.start_bridge()
        try:
            assert ready["game"] == "stub"
            assert ready["port"] > 0
        finally:
            proc.stop()

    def test_call_roundtrip(self):
        proc, ready = self.start_bridge()
        client = PlaytogetherBridgeClient(ready["port"], proc.token)
        try:
            ops = client.start()
            assert [op["name"] for op in ops] == ["state", "goto", "echo"]
            data = client.call("echo", {"text": "你好"})
            assert data["text"] == "你好"
        finally:
            client.stop()
            proc.stop()

    def test_capability_listing_carries_async_and_timeout(self):
        proc, ready = self.start_bridge()
        client = PlaytogetherBridgeClient(ready["port"], proc.token)
        try:
            ops = {op["name"]: op for op in client.start()}
            assert ops["goto"]["async"] is True
            assert ops["state"]["async"] is False
            assert ops["goto"]["args"] == {"x": "number", "y": "number", "z": "number"}
        finally:
            client.stop()
            proc.stop()

    def test_catalog_carries_every_op(self):
        proc, ready = self.start_bridge()
        client = PlaytogetherBridgeClient(ready["port"], proc.token)
        try:
            client.start()
            assert [op["name"] for op in client.catalog] == ["state", "goto", "echo"]
        finally:
            client.stop()
            proc.stop()

    def test_task_done_event_reaches_callback(self):
        proc, ready = self.start_bridge()
        events: list = []
        client = PlaytogetherBridgeClient(ready["port"], proc.token)
        client.on_event = lambda name, payload: events.append((name, payload))
        try:
            client.start()
            client.call("goto", {"x": 1, "y": 2, "z": 3}, tool_call_id="call-1")
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not events:
                time.sleep(0.05)
            assert events, "应收到 task_done 事件"
            assert events[0][0] == "task_done"
            assert events[0][1]["tool_call_id"] == "call-1"
        finally:
            client.stop()
            proc.stop()

    def test_unauthorized_token_rejected(self):
        proc, ready = self.start_bridge()
        client = PlaytogetherBridgeClient(ready["port"], "wrong-token")
        try:
            with pytest.raises(BridgeError) as excinfo:
                client.start()
            assert excinfo.value.code == "unauthorized"
        finally:
            client.stop()
            proc.stop()

    def test_version_mismatch_rejected(self):
        import pet.playtogether.bridge as module

        proc, ready = self.start_bridge()
        original = module.PROTOCOL_VERSION
        module.PROTOCOL_VERSION = 99
        client = PlaytogetherBridgeClient(ready["port"], proc.token)
        try:
            with pytest.raises(BridgeError) as excinfo:
                client.start()
            assert excinfo.value.code == "version_mismatch"
        finally:
            module.PROTOCOL_VERSION = original
            client.stop()
            proc.stop()

    def test_unknown_op_has_code(self):
        proc, ready = self.start_bridge()
        client = PlaytogetherBridgeClient(ready["port"], proc.token)
        try:
            client.start()
            with pytest.raises(BridgeError) as excinfo:
                client.call("teleport")
            assert excinfo.value.code == "unknown_op"
        finally:
            client.stop()
            proc.stop()
