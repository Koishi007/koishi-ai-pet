"""让位：会话期间桌面机制不参与，输入改道进会话队列。"""

import logging

from pet.playtogether import get_playtogether_session, reset_playtogether_session
from pet.playtogether.desktop_yield import session_active


class FakeStore:
    def __init__(self):
        self.rows = []

    def add(self, role, content):
        self.rows.append((role, content))
        return {"role": role, "content": content}


class TestGameActive:
    def test_false_without_session(self):
        reset_playtogether_session()
        assert session_active() is False

    def test_true_after_start(self):
        reset_playtogether_session()
        session = get_playtogether_session()
        session.start()
        try:
            assert session_active() is True
        finally:
            reset_playtogether_session()

    def test_false_after_end(self):
        reset_playtogether_session()
        session = get_playtogether_session()
        session.start()
        session.end(reason="user")
        try:
            assert session_active() is False
        finally:
            reset_playtogether_session()


class TestScheduledTasksYield:
    def make_tasks(self):
        from pet.agent.scheduled_tasks import ScheduledTasks

        calls: list = []

        class _Mood:
            @staticmethod
            def apply_decay():
                calls.append("decay")

            @staticmethod
            def check_thresholds():
                calls.append("thresholds")

        class _Agent:
            def __init__(self):
                self._pet_window = None
                self.mood = _Mood()

        return ScheduledTasks(_Agent()), calls

    def test_autonomous_skipped_during_session(self, caplog):
        reset_playtogether_session()
        get_playtogether_session().start()
        tasks, _calls = self.make_tasks()
        with caplog.at_level(logging.INFO):
            tasks._autonomous()
        assert any("playtogether session active" in record.message
                   for record in caplog.records)
        reset_playtogether_session()

    def test_mood_decay_skipped_but_thresholds_kept(self):
        reset_playtogether_session()
        get_playtogether_session().start()
        tasks, calls = self.make_tasks()
        tasks._mood_check()
        assert "decay" not in calls
        assert "thresholds" in calls
        reset_playtogether_session()

    def test_mood_decay_runs_without_session(self):
        reset_playtogether_session()
        tasks, calls = self.make_tasks()
        calls.clear()
        tasks._mood_check()
        assert "decay" in calls

    def test_unconsciousness_skipped_during_session(self):
        reset_playtogether_session()
        get_playtogether_session().start()
        tasks, _calls = self.make_tasks()
        tasks._unconsciousness()
        assert tasks._idle_since is None
        reset_playtogether_session()


class TestMaintenanceYield:
    def test_compact_skipped_during_session(self, caplog):
        from pet.brain.base import BrainMixin

        reset_playtogether_session()
        mixin = BrainMixin.__new__(BrainMixin)
        compact_calls = []

        class _Events:
            available = True

            def cleanup_artifacts(self):
                pass

            def compact(self, **kwargs):
                compact_calls.append(kwargs)

        mixin._events = _Events()
        mixin._scan_unclosed_groups = lambda: None

        mixin.maintenance()
        assert len(compact_calls) == 1

        get_playtogether_session().start()
        mixin.maintenance()
        assert len(compact_calls) == 1
        reset_playtogether_session()
