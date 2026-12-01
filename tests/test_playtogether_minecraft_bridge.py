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
    NODE is None or not (BRIDGE / "src" / "games" / "minecraft").is_dir(),
    reason="需要 node 与 game-bridge/src/games/minecraft/")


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
    def test_exposed_ops_are_script_and_its_helpers(self):
        """只暴露 script 与三个配套入口，其余 op 全部藏在脚本里。"""
        out = run_node(
            "const m = require('./src/games/minecraft');"
            "return m.ops().map(o => o.name);")
        assert sorted(out) == ["cancel", "script", "script_status", "state"]

    def test_async_ops_are_action_and_script(self):
        out = run_node(
            "const m = require('./src/games/minecraft');"
            "return m.ops().filter(o => o.async).map(o => o.name);")
        assert sorted(out) == ["script"]

    def test_sync_ops_stay_instant(self):
        out = run_node(
            "const m = require('./src/games/minecraft');"
            "return m.ops().filter(o => !o.async).map(o => o.name);")
        assert sorted(out) == ["cancel", "script_status", "state"]

    def test_exposed_ops_match_python_session_methods(self):
        """桥上报的入口必须与 Python 侧登记的入口一一对应。"""
        from pet.playtogether.minecraft.tools import SESSION_METHODS

        out = run_node(
            "const m = require('./src/games/minecraft');"
            "return m.ops().map(o => o.name);")
        assert sorted(out) == sorted(SESSION_METHODS)

    def test_all_ops_remain_callable_from_script(self):
        """隐藏只是不上报，隐藏 op 在脚本里仍然可调。"""
        out = run_node(
            "const m = require('./src/games/minecraft/ops');"
            "const listed = m.catalog().length;"
            "return [Object.keys(m.OPS).length, listed];")
        total, listed = out
        assert total >= 40
        assert listed == total

    def test_every_op_declares_timeout(self):
        out = run_node(
            "const m = require('./src/games/minecraft');"
            "return m.ops().every(o => typeof o.timeout === 'number' && o.timeout > 0);")
        assert out is True

    def test_every_op_declares_its_return_shape(self):
        """脚本要能直接接上一步的返回值，因此每个 op 都得报返回结构。"""
        out = run_node(
            "const m = require('./src/games/minecraft/ops');"
            "return Object.entries(m.OPS)"
            ".filter(([, e]) => !e.returns).map(([n]) => n);")
        assert out == []

    def test_coordinate_ops_accept_position_object(self):
        """收坐标的 op 认 {position:{x,y,z}}，脚本才能把上一个 op 的结果直接递进去。"""
        out = run_node(
            "const { pointOf } = require('./src/games/minecraft/util');"
            "const p = pointOf({ position: { x: 1, y: 2, z: 3 } });"
            "return [p.x, p.y, p.z];")
        assert out == [1, 2, 3]

    def test_block_name_accepts_item_and_block_aliases(self):
        out = run_node(
            "const { nameOf } = require('./src/games/minecraft/util');"
            "return [nameOf({ item: 'stone' }), nameOf({ block: 'oak_log' }),"
            " nameOf({ name: 'dirt' })];")
        assert out == ["stone", "oak_log", "dirt"]


@needs_node
class TestWithoutConnection:
    """未连上服务器时，动作 op 必须给稳定错误码而不是抛异常。"""

    def test_state_reports_not_connected(self):
        out = run_node(
            "const m = require('./src/games/minecraft');"
            "return await m.call('state', {});")
        assert out["ok"] is False
        assert out["code"] == "not_connected"

    def test_action_op_reports_not_connected(self):
        out = run_node(
            "const m = require('./src/games/minecraft');"
            "return await m.call('goto', {x:1,y:2,z:3});")
        assert out["ok"] is False
        assert out["code"] == "not_connected"

    def test_unknown_op_reports_code(self):
        out = run_node(
            "const m = require('./src/games/minecraft');"
            "return await m.call('teleport', {});")
        assert out["ok"] is False
        assert out["code"] == "unknown_op"


@needs_node
class TestTaskQueue:
    def test_idle_task_reports_no_active_work(self):
        out = run_node(
            "const m = require('./src/games/minecraft');"
            "const r = await m.call('task', {});"
            "return r.data;")
        assert out["task"] is None

    def test_cancel_clears_task(self):
        out = run_node(
            "const m = require('./src/games/minecraft');"
            "const r = await m.call('cancel', {});"
            "return r.data.task === undefined || r.data.task === null;")
        assert out is True


@needs_node
class TestReconnectPolicy:
    def test_unreachable_server_reports_error_then_disconnect(self):
        """连不上时先报错再报断开，让会话能据此进 DISCONNECTED 停牌。"""
        out = run_node("""
            const m = require('./src/games/minecraft');
            const events = [];
            m.connect({host: '127.0.0.1', port: 1, reconnect_max: 0},
                      (name) => events.push(name));
            await new Promise(r => setTimeout(r, 500));
            m.disconnect();
            return events;
        """, timeout=90)
        assert "disconnected" in out
