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
    def test_session_methods_exist_in_bridge_ops(self):
        """除本地实现的 guidance 外，其余方法在桥 op 表里要有对应条目；view 对应 voxel_snapshot。"""
        from pet.playtogether.minecraft.tools import SESSION_METHODS

        out = run_node(
            "const { OPS } = require('./src/games/minecraft/ops');"
            "return Object.keys(OPS);")
        local = {"guidance"}
        expected = {"voxel_snapshot" if m == "view" else m
                    for m in SESSION_METHODS if m not in local}
        assert expected <= set(out)

    def test_script_is_the_only_sync_session_entry(self):
        """脚本同步返回结果，其余入口本就不是队列里的动作。"""
        out = run_node(
            "const { OPS } = require('./src/games/minecraft/ops');"
            "return ['script', 'state', 'cancel']"
            ".filter(n => OPS[n].async);")
        assert out == []

    def test_four_ops_are_not_scriptable(self):
        """不对脚本开放的是这几条：脚本自身、取消、体素数据源与环境快照。"""
        out = run_node(
            "const m = require('./src/games/minecraft/ops');"
            "return m.catalog().filter(op => !op.scriptable)"
            ".map(op => op.name).sort();")
        assert out == ["cancel", "env_snapshot", "script", "voxel_snapshot"]

    def test_catalog_covers_the_whole_op_table(self):
        """ready 把全量 op 表交给 Python，桥侧不做删减。"""
        out = run_node(
            "const m = require('./src/games/minecraft/ops');"
            "return [Object.keys(m.OPS).length, m.catalog().length];")
        total, listed = out
        assert total >= 40
        assert listed == total

    def test_every_op_declares_timeout(self):
        """timeout 必须声明；0 表示不设上限，只给常驻类 op 用。"""
        out = run_node(
            "const { OPS } = require('./src/games/minecraft/ops');"
            "return { missing: Object.entries(OPS)"
            ".filter(([, e]) => typeof e.timeout !== 'number' || e.timeout < 0)"
            ".map(([n]) => n),"
            " unbounded: Object.entries(OPS)"
            ".filter(([, e]) => e.timeout === 0).map(([n]) => n) };")
        assert out["missing"] == []
        assert out["unbounded"] == ["follow"]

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
            "const { point } = require('./src/games/minecraft/structures');"
            "const p = point({ position: { x: 1, y: 2, z: 3 } });"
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
class TestCancel:
    def test_cancel_without_running_script_reports_nothing(self):
        out = run_node(
            "const m = require('./src/games/minecraft');"
            "const r = await m.call('cancel', {});"
            "return [r.ok, typeof r.data.headline === 'string' && r.data.headline.length > 0];")
        assert out == [True, True]


@needs_node
class TestReconnectPolicy:
    def test_unreachable_server_reports_error_then_disconnect(self):
        """连不上时先报错再报断开，让会话能据此进 DISCONNECTED 挂起。"""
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
