"""上下文隔离：两个 meta 键配对、配额生效、崩溃后能切回。"""

from pet.brain.events import EventStore
from pet.brain.projection import Profile, elastic_cap, project
from pet.config import config
from pet.playtogether.session_window import (
    ACTIVE_KEY, PARENT_KEY, enter_session, leave_session, recover_on_startup,
)
from pet.playtogether.turn import playtogether_budget


def store(tmp_path) -> EventStore:
    return EventStore(str(tmp_path / "pet.db"))


class TestSessionSwitch:
    def test_enter_writes_both_keys(self, tmp_path):
        s = store(tmp_path)
        desktop_id = s.current_session_id()
        playtogether_id = enter_session(s)
        assert playtogether_id != desktop_id
        assert s.meta_get(PARENT_KEY) == desktop_id
        assert s.meta_get(ACTIVE_KEY) == playtogether_id
        assert s.current_session_id() == playtogether_id

    def test_leave_restores_desktop_session(self, tmp_path):
        s = store(tmp_path)
        desktop_id = s.current_session_id()
        enter_session(s)
        leave_session(s)
        assert s.current_session_id() == desktop_id

    def test_leave_clears_active_key(self, tmp_path):
        s = store(tmp_path)
        enter_session(s)
        leave_session(s)
        assert not s.meta_get(ACTIVE_KEY)

    def test_enter_reuses_persisted_game_session(self, tmp_path):
        """下一局沿用同一条游戏会话，历史不因重开而断开。"""
        s = store(tmp_path)
        first = enter_session(s)
        s.append("system_note", {"text": "第一局事件"})
        leave_session(s)

        second = enter_session(s)

        assert second == first
        assert s.current_session_id() == first
        texts = [event.payload.get("text") for event in s.load(session_id=first)]
        assert "第一局事件" in texts

    def test_events_do_not_leak_between_sessions(self, tmp_path):
        s = store(tmp_path)
        desktop_id = s.current_session_id()
        playtogether_id = enter_session(s)
        s.append("system_note", {"text": "游戏事件"})
        leave_session(s)
        s.append("user_msg", {"text": "桌面事件"})

        game_messages = project(s.load(session_id=playtogether_id), Profile())
        desktop_messages = project(s.load(session_id=desktop_id), Profile())
        game_text = "\n".join(str(m) for m in game_messages)
        desktop_text = "\n".join(str(m) for m in desktop_messages)
        assert "游戏事件" in game_text and "桌面事件" not in game_text
        assert "桌面事件" in desktop_text and "游戏事件" not in desktop_text


class TestBudget:
    def test_playtogether_budget_reads_adapter_quota(self):
        from pet.playtogether.minecraft.core import MinecraftAdapter

        adapter = MinecraftAdapter()
        adapter.connect({"context_entries": 150, "context_tokens": 16384}, None)
        budget = playtogether_budget(adapter)
        assert budget.max_entries == elastic_cap(150)
        assert budget.max_tokens == 16384

    def test_group_quota_derived_from_entries(self):
        from pet.playtogether.minecraft.core import MinecraftAdapter

        adapter = MinecraftAdapter()
        adapter.connect({"context_entries": 200, "context_tokens": 32768}, None)
        budget = playtogether_budget(adapter)
        assert budget.max_groups == -1
        assert budget.max_summaries == -1

    def test_groups_expire_after_half_life(self):
        from pet.playtogether.minecraft.core import MinecraftAdapter

        adapter = MinecraftAdapter()
        adapter.connect({"context_entries": 200, "context_tokens": 32768}, None)
        budget = playtogether_budget(adapter, now=100000.0)
        assert budget.evict_before_ts == 100000.0 - config.CONTEXT_HALF_LIFE_S

    def test_entries_capped_at_configured_limit(self, tmp_path):
        from pet.playtogether.minecraft.core import MinecraftAdapter

        adapter = MinecraftAdapter()
        adapter.connect({"context_entries": 200, "context_tokens": 32768}, None)
        budget = playtogether_budget(adapter)
        s = store(tmp_path)
        enter_session(s)
        for index in range(budget.max_entries + 50):
            s.append("user_msg", {"text": f"第{index}条"})
        messages = project(s.load(), Profile(), budget)
        dialogue = [m for m in messages if str(m).startswith("第")]
        assert len(dialogue) <= budget.max_entries


class TestRecovery:
    def test_startup_recovery_switches_back(self, tmp_path):
        s = store(tmp_path)
        desktop_id = s.current_session_id()
        enter_session(s)
        recovered = recover_on_startup(s)
        assert recovered == desktop_id
        assert s.current_session_id() == desktop_id
        assert not s.meta_get(ACTIVE_KEY)

    def test_recovery_keeps_parent_for_next_time(self, tmp_path):
        s = store(tmp_path)
        enter_session(s)
        recover_on_startup(s)
        assert s.meta_get(PARENT_KEY)

    def test_no_recovery_when_clean(self, tmp_path):
        s = store(tmp_path)
        assert recover_on_startup(s) is None

    def test_recovery_is_idempotent(self, tmp_path):
        s = store(tmp_path)
        enter_session(s)
        recover_on_startup(s)
        assert recover_on_startup(s) is None
