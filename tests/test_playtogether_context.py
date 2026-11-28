"""上下文隔离：两个 meta 键配对、配额生效、崩溃后能切回。"""

from pet.brain.events import EventStore
from pet.brain.projection import Profile, project
from pet.playtogether.context import (
    ACTIVE_KEY, PARENT_KEY, enter_session, game_budget, leave_session, recover_on_startup,
)


def store(tmp_path) -> EventStore:
    return EventStore(str(tmp_path / "pet.db"))


class TestSessionSwitch:
    def test_enter_writes_both_keys(self, tmp_path):
        s = store(tmp_path)
        desktop_id = s.current_session_id()
        game_id = enter_session(s)
        assert game_id != desktop_id
        assert s.meta_get(PARENT_KEY) == desktop_id
        assert s.meta_get(ACTIVE_KEY) == game_id
        assert s.current_session_id() == game_id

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

    def test_events_do_not_leak_between_sessions(self, tmp_path):
        s = store(tmp_path)
        desktop_id = s.current_session_id()
        game_id = enter_session(s)
        s.append("system_note", {"text": "游戏事件"})
        leave_session(s)
        s.append("user_msg", {"text": "桌面事件"})

        game_messages = project(s.load(session_id=game_id), Profile())
        desktop_messages = project(s.load(session_id=desktop_id), Profile())
        game_text = "\n".join(str(m) for m in game_messages)
        desktop_text = "\n".join(str(m) for m in desktop_messages)
        assert "游戏事件" in game_text and "桌面事件" not in game_text
        assert "桌面事件" in desktop_text and "游戏事件" not in desktop_text


class TestBudget:
    def test_game_budget_reads_play_keys(self):
        from pet.config import config

        budget = game_budget()
        assert budget.max_entries == config.PLAY_CONTEXT_ENTRIES
        assert budget.max_tokens == config.PLAY_CONTEXT_TOKENS
        assert budget.max_groups == config.PLAY_CONTEXT_GROUPS

    def test_max_groups_not_derived(self):
        from pet.config import config

        budget = game_budget()
        assert budget.max_groups != int(budget.max_entries * 0.4)
        assert budget.max_groups == config.PLAY_CONTEXT_GROUPS

    def test_entries_capped_at_configured_limit(self, tmp_path):
        from pet.config import config

        s = store(tmp_path)
        enter_session(s)
        for index in range(config.PLAY_CONTEXT_ENTRIES + 50):
            s.append("user_msg", {"text": f"第{index}条"})
        messages = project(s.load(), Profile(), game_budget())
        dialogue = [m for m in messages if str(m).startswith("第")]
        assert len(dialogue) <= config.PLAY_CONTEXT_ENTRIES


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
