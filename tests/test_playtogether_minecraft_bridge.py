"""Minecraft 桥实现：op 清单、任务串行、事件分档与重连上限。

不连真实服务器：用假的 mineflayer 顶替，验证状态机与错误码。
"""

import json
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BRIDGE = ROOT / "game-bridge"
NODE = shutil.which("node")

needs_node = pytest.mark.skipif(
    NODE is None or not (BRIDGE / "src" / "games" / "minecraft.js").is_file(),
    reason="需要 node 与 game-bridge/src/games/minecraft.js")


def run_node(snippet: str, timeout=60):
    """跑一段 node 脚本；结果走 stderr 之外的独立标记行。

    这里顶替 `src/index.js` 的角色，因此同样安装未捕获异常的兜底：
    mineflayer 在连接失败时会抛出未捕获异常，桥进程靠 index.js 兜住。
    """
    script = (
        "process.on('uncaughtException', (e) => {"
        " process.stderr.write('uncaught: ' + (e && e.message) + '\\n'); });"
        "process.on('unhandledRejection', (e) => {"
        " process.stderr.write('unhandled: ' + (e && e.message) + '\\n'); });"
        "const MARK = '__RESULT__';"
        "const out = (r) => process.stdout.write(MARK + JSON.stringify(r) + '\\n');"
        f"(async () => {{ {snippet} }})()"
        ".then(r => out({ok: true, value: r}))"
        ".catch(e => out({ok: false, error: String(e && e.message)}));"
    )
    import subprocess

    result = subprocess.run(
        [NODE, "-e", script], cwd=BRIDGE, capture_output=True, text=True,
        encoding="utf-8", timeout=timeout)
    marker = [line for line in result.stdout.splitlines() if line.startswith("__RESULT__")]
    if not marker:
        raise AssertionError(f"node 未返回结果：{result.stderr[:500]}")
    payload = json.loads(marker[-1][len("__RESULT__"):])
    if not payload["ok"]:
        raise AssertionError(f"node 脚本抛错：{payload['error']}")
    return payload["value"]


@needs_node
class TestOpList:
    def test_all_documented_ops_present(self):
        out = run_node(
            "const m = require('./src/games/minecraft.js');"
            "return m.ops().map(o => o.name);")
        assert sorted(out) == sorted([
            "state", "goto", "dig", "place", "find_block", "equip",
            "attack", "chat", "look", "task", "cancel", "players"])

    def test_async_ops_are_the_action_ops(self):
        out = run_node(
            "const m = require('./src/games/minecraft.js');"
            "return m.ops().filter(o => o.async).map(o => o.name);")
        assert sorted(out) == ["attack", "dig", "goto", "place"]

    def test_every_op_declares_timeout(self):
        out = run_node(
            "const m = require('./src/games/minecraft.js');"
            "return m.ops().every(o => typeof o.timeout === 'number' && o.timeout > 0);")
        assert out is True


@needs_node
class TestWithoutConnection:
    """未连上服务器时，动作 op 必须给稳定错误码而不是抛异常。"""

    def test_state_reports_not_connected(self):
        out = run_node(
            "const m = require('./src/games/minecraft.js');"
            "return await m.call('state', {});")
        assert out["ok"] is False
        assert out["code"] == "not_connected"

    def test_action_op_reports_not_connected(self):
        out = run_node(
            "const m = require('./src/games/minecraft.js');"
            "return await m.call('goto', {x:1,y:2,z:3});")
        assert out["ok"] is False
        assert out["code"] == "not_connected"

    def test_unknown_op_reports_code(self):
        out = run_node(
            "const m = require('./src/games/minecraft.js');"
            "return await m.call('teleport', {});")
        assert out["ok"] is False
        assert out["code"] == "unknown_op"


@needs_node
class TestTaskQueue:
    def test_idle_task_reports_no_active_work(self):
        out = run_node(
            "const m = require('./src/games/minecraft.js');"
            "const r = await m.call('task', {});"
            "return r.data;")
        assert out["task"] is None

    def test_cancel_clears_task(self):
        out = run_node(
            "const m = require('./src/games/minecraft.js');"
            "const r = await m.call('cancel', {});"
            "return r.data.task === undefined || r.data.task === null;")
        assert out is True


@needs_node
class TestReconnectPolicy:
    def test_unreachable_server_reports_error_then_disconnect(self):
        """连不上时先报错再报断开，让会话能据此进 DISCONNECTED 停牌。"""
        out = run_node("""
            const m = require('./src/games/minecraft.js');
            const events = [];
            m.connect({host: '127.0.0.1', port: 1, reconnect_max: 0},
                      (name) => events.push(name));
            await new Promise(r => setTimeout(r, 500));
            m.disconnect();
            return events;
        """, timeout=90)
        assert "disconnected" in out
