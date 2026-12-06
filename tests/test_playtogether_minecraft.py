"""Minecraft 适配器：观察字段、实时场面、节奏与收场判定。"""

from types import SimpleNamespace

from pet.playtogether.minecraft.core import (
    OBSERVE_FAIL_LIMIT, PLAYTOGETHER_NAME, SNAPSHOT_UNAVAILABLE, MinecraftAdapter,
)

SNAPSHOT = {
    "meta": {"completeness": "complete", "mode": "standard"},
    "agent": {"position": {"x": 1, "y": 64, "z": 2}, "health": 20, "food": 18,
              "oxygenLevel": 300, "movement_state": "walking",
              "ground_distance": 0, "experience": {"level": 2},
              "yaw": 90, "pitch": 0, "isInLava": False, "isInWater": False},
    "world": {"dimension": "overworld", "time": {"isDay": False},
              "weather": {"rain": True, "thunder": False},
              "gameMode": "survival", "difficulty": "normal"},
    "entities": [{"name": "zombie", "distance": 3.5, "threat_level": "medium"}],
    "blocks": {
        "local": {"cells": [{"offset": [0, 0], "surface": "grass_block",
                             "walkable": True},
                            {"offset": [1, 0], "walkable": False}]},
        "nearby": {"resources": {"logs": [{"name": "oak_log", "distance": 4.0}],
                                 "ores": []},
                   "interactables": [{"name": "chest"}]},
    },
    "inventory": {"held_item": {"name": "iron_pickaxe"}, "armor": {},
                  "total_empty_slots": 30, "has_pickaxe": True, "has_food": True},
    "interaction": {"looking_at": {"type": "block", "name": "chest",
                                   "distance": 2.4},
                    "can_dig": False, "current_window": None},
    "navigation": {"status": "idle", "path": {"remaining_nodes": 0},
                   "can_move_forward": True},
    "hazards": {"hazards": [{"type": "hostile_nearby", "severity": "medium",
                             "source": "zombie", "distance": 3.5}],
                "safe_to_move": True},
    "extras": {"effects": [], "boss_bars": [], "chat": [], "farm": {}, "wide": {}},
}

SETTINGS = {
    "min_turn_gap_ms": 1500,
    "inbox_cap": 120,
    "context_entries": 150,
    "context_tokens": 16384,
    "wake_s": 2.0,
    "idle_s": 20.0,
}


class FakeClient:
    def __init__(self, data=None, raises=None):
        self.data = SNAPSHOT if data is None else data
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
        assert isinstance(out["headline"], str) and out["headline"]

    def test_reads_env_snapshot_op(self):
        client = FakeClient()
        make_adapter(client).observe()
        assert client.calls == ["env_snapshot"]

    def test_body_carries_key_numbers(self):
        body = make_adapter().observe()["body"]
        assert "1, 64, 2" in body and "20" in body and "18" in body

    def test_failure_propagates_for_caller_to_count(self):
        import pytest

        adapter = make_adapter(FakeClient(raises=RuntimeError("bridge down")))
        with pytest.raises(RuntimeError):
            adapter.observe()


class TestSceneText:
    def test_prefers_env_snapshot(self):
        adapter = make_adapter()
        text = adapter.scene_text(adapter.observe())
        assert isinstance(text, str) and text
        assert "zombie" in text
        assert "20/20" in text
        assert "1, 64, 2" in text

    def test_snapshot_numbers(self):
        adapter = make_adapter()
        text = adapter.scene_text(adapter.observe())
        assert "1, 64, 2" in text
        assert "20/20" in text

    def test_entities_and_resources_listed(self):
        adapter = make_adapter()
        text = adapter.scene_text(adapter.observe())
        assert "zombie" in text
        assert "oak_log" in text

    def test_missing_snapshot_is_reported(self):
        adapter = make_adapter(FakeClient({}))
        text = adapter.scene_text(adapter.observe())
        assert SNAPSHOT_UNAVAILABLE in text


class TestPromptGuide:
    def test_guide_teaches_script_ops(self):
        text = make_adapter().prompt_guide()
        assert "bot.<op名>" in text
        assert "script" in text

    def test_guide_lists_bridge_catalog(self):
        adapter = make_adapter()
        adapter.client.catalog = [
            {"name": "goto", "args": {"x": "number", "range": "number?"},
             "signature": "x num?:range", "ret": "position",
             "brief": "走到坐标旁", "returns": "{position:{x,y,z}}"},
            {"name": "script", "args": {"code": "string"},
             "scriptable": False},
            {"name": "voxel_snapshot", "args": {},
             "scriptable": False},
        ]
        text = adapter.prompt_guide()
        # 清单给签名、回执字段与一句用途，完整说明在 guidance 里
        assert "goto(x num?:range) -> position" in text
        assert "走到坐标旁" in text
        assert "- script(" not in text
        assert "voxel_snapshot" not in text

    def test_script_section_points_at_the_handbook(self):
        """脚本规范只留骨架，可照抄的示例在 guidance 的 script 主题里。"""
        from pet.playtogether.minecraft import guidance

        text = make_adapter().prompt_guide()
        section = text.split("[脚本规范]")[-1]
        assert "guidance" in section
        assert "await bot.<op名>" in section
        assert guidance.text("script").count("```js") >= 3


class TestRhythm:
    def test_event_pending_uses_wake(self):
        adapter = make_adapter()
        assert adapter.next_delay({"event_pending": True}) == SETTINGS["wake_s"]

    def test_idle_uses_base_interval(self):
        adapter = make_adapter()
        assert adapter.next_delay({}) == SETTINGS["idle_s"]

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
        assert adapter.urgent_gap_ms("minecraft_chat") == 0
        assert adapter.urgent_gap_ms("normal_chat") == 0

    def test_rhythm_reads_bridge_cache(self):
        client = FakeClient()
        adapter = make_adapter(client)
        rhythm = adapter.rhythm()
        assert client.calls == ["env_snapshot"]
        assert rhythm["position"] == {"x": 1, "y": 64, "z": 2}
        assert rhythm["health"] == 20
        assert rhythm["danger"]["inLava"] is False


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
            assert {"script", "cancel", "view", "guidance"} <= set(tool.methods)
            assert "state" not in tool.methods
        finally:
            adapter.detach_tools()

    def test_detach_keeps_start_and_stop(self):
        tool = self.tool()
        adapter = make_adapter()
        adapter.attach_tools(FakeClient())
        adapter.detach_tools()
        assert {"start", "stop"} <= set(tool.methods)
        assert not {"script", "cancel", "view"} & set(tool.methods)

    def test_guidance_description_lists_every_topic(self):
        """工具描述里的 topic 必须与 guidance_docs 目录里的真实名字一致。"""
        from pet.playtogether.minecraft import guidance

        tool = self.tool()
        adapter = make_adapter()
        adapter.attach_tools(FakeClient())
        try:
            desc = tool.methods["guidance"].description
            for topic in guidance.topics():
                assert topic in desc, topic
            assert "（" not in desc
        finally:
            adapter.detach_tools()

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
        client = FakeClient({"headline": "挖了 10 个石头", "result": "ok", "logs": []})
        adapter = make_adapter(client)
        adapter.attach_tools(client)
        try:
            out = tool.methods["script"].handler(code="return 1", timeout=30)
            assert out["headline"]
            assert out["data"]["result"] == "ok"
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

    def test_script_failure_uses_error_channel(self):
        """脚本失败走错误通道：原因与出错行都在 reason 里，不再有单独的查询入口。"""
        from pet.playtogether.bridge import BridgeError

        tool = self.tool()
        client = FakeClient(raises=BridgeError("failed", "第 3 行：bot.gotoo 不存在"))
        adapter = make_adapter(client)
        adapter.attach_tools(client)
        try:
            out = tool.methods["script"].handler(code="return 1")
            assert out["code"] == "failed"
            assert "bot.gotoo" in out["error"]
            assert out["hint"]
            assert "script_result" not in tool.methods
        finally:
            adapter.detach_tools()


class TestMemorize:
    """记忆写入元工具：只在会话期取用，桌面模式的 default 组看不到。"""

    def test_playtogether_face_includes_memorize(self):
        from pet.tools.registry import PLAYTOGETHER_TOOL_GROUP, TOOL_REGISTRY

        names = [spec["name"]
                 for spec in TOOL_REGISTRY.to_tool_specs(groups={PLAYTOGETHER_TOOL_GROUP})]
        assert "memorize__write" in names
        assert {"recall__search", "recall__browse"} <= set(names)

    def test_desktop_discovery_hides_session_group(self):
        """桌面工具发现与搜索看不到仅会话分组，也搜不到 memorize。"""
        from pet.playtogether.wiring import PLAYTOGETHER_GROUPS
        from pet.tools.registry import TOOL_REGISTRY

        body = TOOL_REGISTRY._tool_search_list_groups()["body"]
        for group in PLAYTOGETHER_GROUPS:
            assert group not in body
        found = TOOL_REGISTRY._tool_search_search("memorize")
        assert "memorize" not in (found.get("body") or "")

    def test_desktop_face_hides_memorize(self):
        from pet.tools.registry import TOOL_REGISTRY

        names = [spec["name"] for spec in TOOL_REGISTRY.to_tool_specs(groups={"default"})]
        assert not [name for name in names if name.startswith("memorize__")]

    def _write(self, monkeypatch, **kwargs):
        from pet.brain import memory as memory_module
        from pet.tools.registry import TOOL_REGISTRY

        saved = []

        class _Store:
            def save(self, category, content, keywords, importance=3, level="L2"):
                saved.append({"category": category, "content": content,
                              "keywords": keywords, "importance": importance, "level": level})

        monkeypatch.setattr(memory_module, "get_memory_store", lambda: _Store())
        method = TOOL_REGISTRY.get_method("memorize__write")
        return method.handler(**kwargs), saved

    def test_writes_through_the_store(self, monkeypatch):
        out, saved = self._write(monkeypatch, content="用户在 895,-1227 附近有个据点",
                                 category="event", keywords="家,据点",
                                 importance=4, level="L1")
        assert out["headline"]
        assert saved == [{"category": "event", "content": "用户在 895,-1227 附近有个据点",
                          "keywords": ["家", "据点"], "importance": 4, "level": "L1"}]

    def test_rejects_bad_arguments(self, monkeypatch):
        out, saved = self._write(monkeypatch, content=" ", category="event")
        assert out.get("error")
        out, saved = self._write(monkeypatch, content="随便", category="nope")
        assert out.get("error")
        out, saved = self._write(monkeypatch, content="随便", importance=9)
        assert out.get("error")
        out, saved = self._write(monkeypatch, content="随便", level="L9")
        assert out.get("error")
        assert saved == []


class TestGuidance:
    def test_topics_cover_the_handbook(self):
        from pet.playtogether.minecraft import guidance

        assert {"script", "build", "mine", "farm", "store", "craft", "fight",
                "travel", "night", "inventory", "state", "limits"} <= set(guidance.topics())

    def test_every_topic_renders_markdown(self):
        from pet.playtogether.minecraft import guidance

        for topic in guidance.topics():
            body = guidance.text(topic)
            assert body.startswith("# "), topic
            assert len(body) > 100, topic

    def test_topic_tolerates_brackets_and_display_name(self):
        from pet.playtogether.minecraft import guidance

        canonical = guidance.text("build")
        assert guidance.text("build（建造）") == canonical
        assert guidance.text("BUILD") == canonical
        assert guidance.text("建造") == canonical

    def test_unknown_topic_lists_available_ones(self):
        from pet.playtogether.minecraft import guidance

        body = guidance.text("nope")
        for topic in guidance.topics():
            assert topic in body

    def test_system_prompt_indexes_every_topic(self):
        from pet.playtogether.minecraft import guidance, prompt_guide

        text = prompt_guide.guide_text([])
        for topic in guidance.topics():
            assert topic in text


class TestTurnSteps:
    def test_dialog_when_player_speaks(self):
        from pet.playtogether.minecraft.prompt_guide import turn_steps

        for kind in ("minecraft_chat", "minecraft_whisper", "normal_chat"):
            assert turn_steps((kind,)) == turn_steps(("minecraft_chat",)), kind

    def test_self_drive_without_player_talk(self):
        from pet.playtogether.minecraft.prompt_guide import turn_steps

        assert turn_steps(("self_start",)) != turn_steps(("minecraft_chat",))
        assert turn_steps(()) == turn_steps(("self_start",))

    def test_other_events_stay_on_self_drive(self):
        from pet.playtogether.minecraft.prompt_guide import turn_steps

        assert turn_steps(("hurt", "targeted")) == turn_steps(())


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
