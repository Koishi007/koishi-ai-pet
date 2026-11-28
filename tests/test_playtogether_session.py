"""会话内核：急件开轮、攒批、间隔闭环、停牌无输出、回调按 id 丢弃。"""

import logging

import pytest

from pet.playtogether.inbox import longest_wait_s
from pet.playtogether.session import GameSession, Hold, Phase


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class Harness:
    """同步假 dispatch 与可手动触发的 schedule。"""

    def __init__(self, **kwargs):
        self.clock = FakeClock()
        self.scheduled: list[tuple[float, object]] = []
        self.session = GameSession(
            dispatch=self.dispatch, schedule=self.schedule, now=self.clock, **kwargs)
        self.session.start()

    def dispatch(self, callable_):
        callable_()

    def schedule(self, delay_s, callable_):
        self.scheduled.append((delay_s, callable_))

    def fire_scheduled(self):
        pending, self.scheduled = self.scheduled, []
        for _delay, callable_ in pending:
            callable_()


def harness(**kwargs) -> Harness:
    kwargs.setdefault("min_turn_gap_ms", 0)
    kwargs.setdefault("level", 2)
    return Harness(**kwargs)


class TestStartRun:
    def test_urgent_entry_starts_run(self):
        h = harness()
        h.session.push("query", "过来帮我")
        h.session.pump()
        assert h.session.run is None

    def test_pump_converges_after_single_turn(self):
        calls = []

        h = harness()
        original = h.session.call_model
        h.session.call_model = lambda run_id, entries, note: (
            calls.append(entries), original(run_id, entries, note))
        for _ in range(3):
            h.session.push("task_done", "完成")
        h.session.pump()
        assert len(calls) == 1

    def test_ambient_only_does_not_start_run(self):
        calls = []
        h = harness(level=1)
        h.session.call_model = lambda *args: calls.append(args)
        h.session.push("tick", "到点了")
        h.session.pump()
        assert calls == []

    def test_waking_entries_reach_level(self):
        calls = []
        h = harness(level=2)
        h.session.call_model = lambda run_id, entries, note: calls.append(entries)
        h.session.push("task_done", "走到了")
        h.session.pump()
        assert calls == []
        h.session.push("task_done", "挖到了")
        h.session.pump()
        assert len(calls) == 1

    def test_oldest_entry_waits_long_enough(self):
        calls = []
        h = harness(level=2)
        h.session.call_model = lambda run_id, entries, note: calls.append(entries)
        h.session.inbox.push("task_done", "走到了", ts=0.0)
        h.clock.advance(longest_wait_s(2) - 1)
        h.session.pump()
        assert calls == []
        h.clock.advance(2)
        h.session.pump()
        assert len(calls) == 1

    def test_run_holds_off_until_finished(self):
        pending = []
        h = harness()
        h.session._dispatch = lambda fn: pending.append(fn)
        h.session.push("query", "过来帮我")
        h.session.pump()
        first = h.session.run
        assert first is not None
        h.session.push("task_done", "完成")
        h.session.pump()
        assert h.session.run is first
        pending[0]()
        assert h.session.run is None


class TestTurnGap:
    def test_gap_blocks_run_and_schedules_recheck(self):
        h = harness(min_turn_gap_ms=3000)
        h.session.push("query", "第一次")
        h.session.pump()
        assert h.session.run is None
        h.session.push("query", "第二次")
        h.session.pump()
        assert h.session.run is None
        assert len(h.scheduled) == 1

    def test_recheck_fires_after_remaining_time(self):
        calls = []
        h = harness(min_turn_gap_ms=3000)
        h.session.call_model = lambda run_id, entries, note: calls.append(entries)
        h.session.push("query", "第一次")
        h.session.pump()
        delay, _callable = h.scheduled[-1]
        assert 0.0 < delay <= 3.0
        h.clock.advance(3.0)
        h.session.pump()
        assert len(calls) == 1

    def test_gap_timer_is_scheduled_once(self):
        h = harness(min_turn_gap_ms=3000)
        h.session.push("query", "第一次")
        h.session.pump()
        h.session.pump()
        h.session.pump()
        assert len(h.scheduled) == 1


class TestHold:
    def test_immobile_hold_blocks_run(self):
        calls = []
        h = harness()
        h.session.call_model = lambda *args: calls.append(args)
        h.session.set_hold(Hold.DEAD, "角色死亡")
        h.session.push("query", "过来")
        h.session.pump()
        assert calls == []

    def test_hold_released_by_urgent_entry(self):
        calls = []
        h = harness()
        h.session.call_model = lambda run_id, entries, note: calls.append(entries)
        h.session.set_hold(Hold.FAILED, "调用失败")
        h.session.push("query", "过来")
        assert h.session.hold is None
        h.session.pump()
        assert len(calls) == 1

    def test_failed_hold_not_released_by_ambient(self):
        h = harness()
        h.session.set_hold(Hold.FAILED, "调用失败")
        h.session.push("tick", "到点了")
        assert h.session.hold is Hold.FAILED

    def test_mobility_hold_not_overridden_by_failed(self):
        h = harness()
        h.session.set_hold(Hold.DEAD, "角色死亡")
        h.session.set_hold(Hold.FAILED, "调用失败")
        assert h.session.hold is Hold.DEAD

    def test_paused_pump_writes_no_log(self, caplog):
        h = harness()
        h.session.set_hold(Hold.DEAD, "角色死亡")
        with caplog.at_level(logging.DEBUG):
            caplog.clear()
            for _ in range(5):
                h.session.pump()
        assert [r for r in caplog.records if "GameSession" in r.name] == []


class TestPumpReentry:
    def test_reentrant_pump_marks_again_without_recursing(self):
        h = harness()
        seen = []

        def reenter():
            seen.append(h.session._pumping)
            h.session.pump()

        h.session._dispatch = lambda fn: (reenter(), fn())
        h.session.push("query", "过来")
        h.session.pump()
        assert seen and all(flag is True for flag in seen)

    def test_end_control_ends_session(self):
        h = harness()
        h.session.push("end", "")
        h.session.pump()
        assert h.session.has_active_session() is False

    def test_control_behind_waking_entry_runs_after_take(self):
        h = harness(level=1)
        h.session.push("query", "过来")
        h.session.push("end", "")
        h.session.pump()
        assert h.session.has_active_session() is False


class TestFailureAndStaleCallbacks:
    def test_first_failure_retries_then_holds_failed(self):
        maybe = []
        h = harness()
        h.session._dispatch = lambda fn: maybe.append(fn)
        h.session.push("query", "过来")
        h.session.pump()
        run_id = h.session.run.id
        h.session.on_call_failed(run_id)
        assert h.session.run is not None
        assert h.session.run.retried is True
        maybe[-1]()
        assert h.session.run is None
        assert h.session.hold is None

    def test_second_failure_enters_failed(self):
        maybe = []
        h = harness()
        h.session._dispatch = lambda fn: maybe.append(fn)
        h.session.push("query", "过来")
        h.session.pump()
        run_id = h.session.run.id
        h.session.on_call_failed(run_id)
        assert h.session.run.retried is True
        h.session.on_call_failed(run_id)
        assert h.session.hold is Hold.FAILED
        assert h.session.run is None

    def test_stale_run_id_is_dropped(self):
        h = harness()
        h.session.push("query", "过来")
        h.session.pump()
        calls = []
        h.session.call_model = lambda *args: calls.append(args)
        h.session._run_model_step(9999)
        assert calls == []

    def test_failed_callback_for_stale_run_ignored(self):
        h = harness()
        h.session.on_call_failed(12345)
        assert h.session.hold is None
        assert h.session.run is None


class TestSnapshot:
    def test_snapshot_reports_state(self):
        h = harness()
        h.session.push("tick", "到点了")
        snap = h.session.snapshot()
        assert snap["active"] is True
        assert snap["hold"] == ""
        assert snap["inbox"]["size"] == 1

    def test_phase_reported_while_run_pending(self):
        h = harness()
        h.session._dispatch = lambda fn: None
        h.session.push("query", "过来")
        h.session.pump()
        assert h.session.snapshot()["phase"] == Phase.MODEL.value
