"""Minecraft 适配器：观察字段、实时场面、节奏与收场判定。"""

from types import SimpleNamespace

from pet.playtogether.minecraft.core import (
    OBSERVE_FAIL_LIMIT, PLAYTOGETHER_NAME, MinecraftAdapter,
)

STATE = {
    "headline": "在 (10.5, 64, -3)，血量 18/20",
    "position": {"x": 10.5, "y": 64, "z": -3},
    "health": 18.4,
    "food": 15,
    "task": None,
    "entities": [{"name": "zombie", "kind": "mob", "distance": 4.2}],
    "inventory": [{"name": "oak_log", "count": 12}],
    "chat": [],
}

SETTINGS = {
    "min_turn_gap_ms": 1500,
    "inbox_cap": 120,
    "context_entries": 150,
    "context_tokens": 16384,
    "wake_s": 2.0,
    "task_poll_s": 8.0,
    "idle_s": 20.0,
}


class FakeClient:
    def __init__(self, data=None, raises=None):
        self.data = data or STATE
        self.raises = raises
        self.calls: list = []

    def call(self, op, args=None, timeout_s=None, tool_call_id=""):
        self.calls.append(op)
        if self.raises:
            raise self.raises
        return self.data


def make_adapter(client=None, settings=None):
    adapter = MinecraftAdapter()
    adapter.connect(settings or dict(SETTINGS), client or FakeClient())
    return adapter


class TestObserve:
    def test_returns_three_fields(self):
        out = make_adapter().observe()
        assert set(out) == {"headline", "body", "data"}
        assert out["headline"] == STATE["headline"]

    def test_reads_state_op_not_game_network(self):
        client = FakeClient()
        make_adapter(client).observe()
        assert client.calls == ["state"]

    def test_body_carries_key_numbers(self):
        body = make_adapter().observe()["body"]
        assert "64" in body and "18" in body and "15" in body

    def test_failure_propagates_for_caller_to_count(self):
        import pytest

        adapter = make_adapter(FakeClient(raises=RuntimeError("bridge down")))
        with pytest.raises(RuntimeError):
            adapter.observe()


class TestSceneText:
    def test_includes_position_health_and_task(self):
        adapter = make_adapter()
        text = adapter.scene_text(adapter.observe())
        assert PLAYTOGETHER_NAME in text
        assert "64" in text
        assert "18" in text
        assert "没有进行中的动作" in text

    def test_running_task_reported(self):
        adapter = make_adapter(FakeClient(dict(STATE, task={"op": "goto", "state": "running"})))
        text = adapter.scene_text(adapter.observe())
        assert "goto" in text and "running" in text

    def test_entities_and_inventory_listed(self):
        adapter = make_adapter()
        text = adapter.scene_text(adapter.observe())
        assert "zombie" in text
        assert "oak_log" in text


class TestPromptGuide:
    def test_guide_teaches_script_ops(self):
        text = make_adapter().prompt_guide()
        assert "bot.<op名>" in text
        assert "script" in text

    def test_guide_lists_bridge_catalog(self):
        adapter = make_adapter()
        adapter.client.catalog = [
            {"name": "goto", "args": {"x": "number", "range": "number?"},
             "returns": "{position:{x,y,z}}", "desc": "寻路到坐标"},
            {"name": "script", "args": {"code": "string"}, "desc": "脚本自身不列",
             "scriptable": False},
            {"name": "voxel_snapshot", "args": {}, "desc": "体素数据不列",
             "scriptable": False},
        ]
        text = adapter.prompt_guide()
        assert "- goto(x:number, range:number?) → {position:{x,y,z}} 寻路到坐标" in text
        assert "\n- script(" not in text
        assert "\n- voxel_snapshot(" not in text

    def test_guide_has_a_script_section_with_runnable_examples(self):
        """示例是模型照抄的模板，必须覆盖入口、循环与返回值三种用法。"""
        text = make_adapter().prompt_guide()
        section = text.split("[脚本规范]")[-1]
        assert "await bot.<op名>" in section
        assert "for (" in section
        assert "return" in section
        assert section.count("```js") >= 3


class TestRhythm:
    def test_event_pending_uses_wake(self):
        adapter = make_adapter()
        assert adapter.next_delay({"event_pending": True}) == SETTINGS["wake_s"]

    def test_running_task_uses_poll(self):
        adapter = make_adapter()
        assert adapter.next_delay({"task": {"state": "running"}}) == SETTINGS["task_poll_s"]

    def test_idle_uses_base_interval(self):
        adapter = make_adapter()
        assert adapter.next_delay({}) == SETTINGS["idle_s"]

    def test_event_pending_wins_over_running_task(self):
        adapter = make_adapter()
        delay = adapter.next_delay({"event_pending": True,
                                    "task": {"state": "running"}})
        assert delay == SETTINGS["wake_s"]

    def test_quota_comes_from_game_settings(self):
        adapter = make_adapter()
        assert adapter.min_turn_gap_ms() == SETTINGS["min_turn_gap_ms"]
        assert adapter.inbox_cap() == SETTINGS["inbox_cap"]
        quota = adapter.context_quota()
        assert quota["entries"] == SETTINGS["context_entries"]
        assert quota["tokens"] == SETTINGS["context_tokens"]

    def test_urgent_window_only_covers_high_frequency_events(self):
        adapter = make_adapter()
        assert adapter.urgent_gap_ms("hurt") > 0
        assert adapter.urgent_gap_ms("targeted") > 0
        assert adapter.urgent_gap_ms("death") == 0
        assert adapter.urgent_gap_ms("chat") == 0
        assert adapter.urgent_gap_ms("task_done") == 0

    def test_rhythm_reads_bridge_cache(self):
        client = FakeClient()
        adapter = make_adapter(client)
        adapter.rhythm()
        assert client.calls == ["state"]


class TestSelfStartWishes:
    """自驱心愿：背包接近满时提议整理。"""

    @staticmethod
    def inventory(slots):
        return [{"name": f"item_{index}", "count": 1} for index in range(slots)]

    def keys(self, slots):
        return [item["key"] for item in
                make_adapter().self_start_wishes({"inventory": self.inventory(slots)})]

    def test_stash_wish_appears_when_nearly_full(self):
        assert "stash" in self.keys(32)

    def test_stash_wish_absent_below_threshold(self):
        assert "stash" not in self.keys(31)

    def test_stash_ranks_before_wander(self):
        keys = self.keys(32)
        assert keys.index("stash") < keys.index("wander")

    def test_stash_done_after_slots_freed(self):
        adapter = make_adapter()
        wish = SimpleNamespace(key="stash")
        assert adapter.wish_done(wish, {"inventory": self.inventory(28)}) is True
        assert adapter.wish_done(wish, {"inventory": self.inventory(29)}) is False

    @staticmethod
    def heal_wish(rhythm):
        wishes = make_adapter().self_start_wishes(rhythm)
        return next(item for item in wishes if item["key"] == "heal")

    def test_heal_points_at_the_close_hostile(self):
        wish = self.heal_wish({"health": 6,
                               "danger": {"hostiles": [{"name": "zombie", "distance": 3}]}})
        assert wish["text_key"] == "heal_near"
        assert wish["params"] == {"hostile": "zombie"}

    def test_heal_falls_back_to_cover_when_quiet(self):
        wish = self.heal_wish({"health": 6, "danger": {"hostiles": []}})
        assert wish["text_key"] == "heal_quiet"

    def test_unknown_text_key_renders_empty(self):
        from pet.playtogether.minecraft.prompt_guide import wish_text

        assert wish_text("no_such_key") == ""
        assert wish_text("heal_near", {}) == ""


class TestTools:
    """会话工具随会话出现与消失，start 与 stop 常驻。"""

    @staticmethod
    def tool():
        from pet.playtogether.minecraft import TOOL_NAME, register
        from pet.tools.registry import TOOL_REGISTRY

        register()
        return TOOL_REGISTRY.get_tool(TOOL_NAME)

    def test_registration_is_meta_and_serial(self):
        tool = self.tool()
        assert tool.meta is True
        assert tool.serial is True
        assert {"start", "stop"} <= set(tool.methods)

    def test_attach_adds_session_entries(self):
        tool = self.tool()
        adapter = make_adapter()
        adapter.attach_tools(FakeClient())
        try:
            assert {"script", "script_result", "cancel", "view"} <= set(tool.methods)
            assert "state" not in tool.methods
        finally:
            adapter.detach_tools()

    def test_detach_keeps_start_and_stop(self):
        tool = self.tool()
        adapter = make_adapter()
        adapter.attach_tools(FakeClient())
        adapter.detach_tools()
        assert {"start", "stop"} <= set(tool.methods)
        assert not {"script", "script_result", "cancel", "view"} & set(tool.methods)

    def test_script_declares_code_and_timeout(self):
        tool = self.tool()
        adapter = make_adapter()
        adapter.attach_tools(FakeClient())
        try:
            args = tool.methods["script"].args
            assert args["code"]["required"] is True
            assert args["timeout"]["required"] is False
            assert tool.methods["script"].timeout >= 20.0
        finally:
            adapter.detach_tools()

    def test_cancel_handler_returns_bridge_fields(self):
        tool = self.tool()
        client = FakeClient({"headline": "已取消", "body": "", "data": {"x": 0}})
        adapter = make_adapter(client)
        adapter.attach_tools(client)
        try:
            out = tool.methods["cancel"].handler()
            assert out["headline"] == "已取消"
            assert client.calls == ["cancel"]
        finally:
            adapter.detach_tools()

    def test_script_handler_passes_code(self):
        tool = self.tool()
        client = FakeClient({"headline": "script 已受理", "data": {}})
        adapter = make_adapter(client)
        adapter.attach_tools(client)
        try:
            out = tool.methods["script"].handler(code="return 1", timeout=30)
            assert isinstance(out["headline"], str) and out["headline"]
            assert client.calls == ["script"]
        finally:
            adapter.detach_tools()

    def test_sync_handler_reports_bridge_error(self):
        from pet.playtogether.bridge import BridgeError

        tool = self.tool()
        client = FakeClient(raises=BridgeError("timeout"))
        adapter = make_adapter(client)
        adapter.attach_tools(client)
        try:
            result = tool.methods["cancel"].handler()
            assert result["code"] == "timeout"
            assert result["error"] == "timeout"
            assert result["hint"]
        finally:
            adapter.detach_tools()

    def test_async_handler_reports_refusal(self):
        from pet.playtogether.bridge import BridgeError

        tool = self.tool()
        client = FakeClient(raises=BridgeError("timeout"))
        adapter = make_adapter(client)
        adapter.attach_tools(client)
        try:
            out = tool.methods["script"].handler(code="return 1")
            assert out["data"]["code"] == "timeout"
        finally:
            adapter.detach_tools()


class TestTerminal:
    def test_bridge_gone_ends_session(self):
        assert make_adapter().terminal({"bridge_gone": True}) == "控制面消失"

    def test_reconnect_exhausted_ends_session(self):
        assert make_adapter().terminal({"reconnect_exhausted": True}) == "与游戏断开"

    def test_consecutive_observe_failures_end_session(self):
        rhythm = {"observe_failures": OBSERVE_FAIL_LIMIT}
        assert make_adapter().terminal(rhythm) == "状态不可读"

    def test_below_threshold_keeps_running(self):
        rhythm = {"observe_failures": OBSERVE_FAIL_LIMIT - 1}
        assert make_adapter().terminal(rhythm) is None

    def test_healthy_session_does_not_end(self):
        assert make_adapter().terminal({}) is None
