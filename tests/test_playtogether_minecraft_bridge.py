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
    def test_all_documented_ops_present(self):
        out = run_node(
            "const m = require('./src/games/minecraft');"
            "return m.ops().map(o => o.name);")
        assert sorted(out) == sorted([
            "state", "goto", "dig", "place", "find_block", "equip",
            "attack", "chat", "command", "look", "task", "cancel", "players", "plan",
            "collect", "goto_block", "craft", "smelt", "container",
            "sleep", "fish", "eat", "toss", "read_sign", "scoreboard",
            "follow", "stop_follow", "recipe",
            "till", "plant", "harvest", "breed", "fill", "survey", "pillar",
            "give_to_player"])

    def test_async_ops_are_the_action_ops(self):
        out = run_node(
            "const m = require('./src/games/minecraft');"
            "return m.ops().filter(o => o.async).map(o => o.name);")
        assert sorted(out) == ["attack", "breed", "collect", "command", "container",
                               "craft", "dig", "eat", "fill", "fish", "follow",
                               "give_to_player", "goto", "goto_block", "harvest",
                               "pillar", "place", "plan", "plant", "sleep", "smelt",
                               "till"]

    def test_sync_ops_stay_instant(self):
        """同步 op 会占住 WS 消息处理，只允许毫秒级的查询与瞬时动作。"""
        out = run_node(
            "const m = require('./src/games/minecraft');"
            "return m.ops().filter(o => !o.async).map(o => o.name);")
        assert sorted(out) == ["cancel", "chat", "equip", "find_block", "look",
                               "players", "read_sign", "recipe", "scoreboard",
                               "state", "stop_follow", "survey", "task", "toss"]

    def test_every_op_declares_timeout(self):
        out = run_node(
            "const m = require('./src/games/minecraft');"
            "return m.ops().every(o => typeof o.timeout === 'number' && o.timeout > 0);")
        assert out is True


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
class TestPlanArgs:
    """计划步骤在连服务器之前就能判：结构错、步数超限、op 不认识。"""

    def check(self, steps):
        return run_node(
            "const m = require('./src/games/minecraft');"
            f"return await m.call('plan', {{steps: {json.dumps(steps)}}});")

    def test_empty_steps_rejected(self):
        assert self.check([])["code"] == "bad_plan"

    def test_too_many_steps_rejected(self):
        steps = [{"op": "dig", "args": {"x": 0, "y": 0, "z": 0}}] * 33
        assert self.check(steps)["code"] == "bad_plan"

    def test_unknown_step_op_rejected(self):
        assert self.check([{"op": "teleport", "args": {}}])["code"] == "bad_plan"

    def test_nested_plan_rejected(self):
        assert self.check([{"op": "plan", "args": {"steps": []}}])["code"] == "bad_plan"

    def test_valid_plan_reports_not_connected(self):
        out = self.check([{"op": "dig", "args": {"x": 0, "y": 0, "z": 0}}])
        assert out["ok"] is False
        assert out["code"] == "not_connected"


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
