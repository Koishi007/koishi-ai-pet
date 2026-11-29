"""会话内核：急件开轮、急件重入间隔、间隔闭环、停牌无输出、回调按 id 丢弃。"""

import logging

import pytest

from pet.playtogether.output import GameSessionOutput
from pet.playtogether.session import GameSession, Hold
from pet.playtogether.input_types import Delivery, register


@pytest.fixture(autouse=True)
def steady_type():
    """登记待测类型：一条非恒急的唤醒类型、一条恒急类型；真实游戏类型由子包登记。"""
    for type_id, always_urgent in (("steady_probe", False), ("hurt_probe", True)):
        try:
            register(type_id, Delivery.STEER, always_urgent=always_urgent, owner="test")
        except ValueError:
            pass


class FakeAdapter:
    """只提供会话要问的配额与急件窗口。"""

    def __init__(self, gaps=None):
        self.gaps = gaps or {}

    def inbox_cap(self):
        return 200

    def urgent_gap_ms(self, type_id):
        return self.gaps.get(type_id, 0)


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class Harness:
    """同步假 dispatch、同步执行的计算与可手动触发的 schedule。"""

    def __init__(self, **kwargs):
        self.clock = FakeClock()
        self.scheduled: list[tuple[float, object]] = []
        self.turns: list = []
        self.skips: list = []
        kwargs.setdefault("turn", self.record_turn)
        self.session = GameSession(
            dispatch=self.dispatch, schedule=self.schedule, now=self.clock, **kwargs)
        self.session.start()

    def record_turn(self, entries, note, skip=()):
        self.turns.append(list(entries))
        self.skips.append(skip)
        return GameSessionOutput(summary="ok")

    def dispatch(self, callable_):
        callable_()

    def schedule(self, delay_s, callable_):
        self.scheduled.append((delay_s, callable_))

    def fire_scheduled(self):
        pending, self.scheduled = list(self.scheduled), []
        for _delay, callable_ in pending:
            callable_()


def harness(**kwargs) -> Harness:
    kwargs.setdefault("min_turn_gap_ms", 0)
    return Harness(**kwargs)


class TestStartRun:
    def test_urgent_entry_starts_run(self):
        h = harness()
        h.session.push("query", "过来帮我")
        h.session.pump()
        assert h.session.busy is False
        assert len(h.turns) == 1

    def test_pump_converges_after_single_turn(self):
        h = harness()
        for _ in range(3):
            h.session.push("task_done", "完成")
        h.session.pump()
        assert len(h.turns) == 1

    def test_ambient_only_does_not_start_run(self):
        h = harness()
        h.session.push("tick", "到点了")
        h.session.pump()
        assert h.turns == []

    def test_non_urgent_entry_waits_for_someone_else(self):
        h = harness()
        h.session.push("steady_probe", "走到了")
        h.session.pump()
        assert h.turns == []

    def test_same_type_waits_out_its_window(self):
        h = harness(adapter=FakeAdapter({"hurt_probe": 5000}))
        h.session.push("hurt_probe", "被打了一下")
        h.session.pump()
        assert len(h.turns) == 1

        h.session.push("hurt_probe", "又被打了一下")
        h.session.pump()
        assert len(h.turns) == 1

        h.clock.advance(5)
        h.fire_scheduled()
        assert len(h.turns) == 2

    def test_other_urgent_type_is_not_gated(self):
        h = harness(adapter=FakeAdapter({"hurt_probe": 5000}))
        h.session.push("hurt_probe", "被打了一下")
        h.session.pump()
        h.session.push("query", "过来")
        h.session.pump()
        assert len(h.turns) == 2

    def test_run_holds_off_until_finished(self):
        pending = []
        h = harness()
        h.session._run_in_background = pending.append
        h.session.push("query", "过来帮我")
        h.session.pump()
        assert h.session.busy is True
        assert len(pending) == 1
        h.session.push("task_done", "完成")
        h.session.pump()
        assert h.session.busy is True
        assert len(pending) == 1

    def test_finished_run_opens_next_for_pending_urgent(self):
        """一轮结束时队里还有要回应的条目，当场开下一轮，不等定时推进。"""
        pending = []
        h = harness()
        h.session._run_in_background = pending.append
        h.session.push("query", "过来帮我")
        h.session.pump()
        h.session.push("task_done", "完成")
        h.session.pump()
        pending[0]()
        assert len(h.turns) == 1
        assert len(pending) == 2
        pending[1]()
        assert len(h.turns) == 2

    def test_finished_run_waits_out_the_turn_gap(self):
        pending = []
        h = harness(min_turn_gap_ms=3000)
        h.session._run_in_background = pending.append
        h.session.push("query", "过来帮我")
        h.session.pump()
        h.session.push("task_done", "完成")
        pending[0]()
        assert len(pending) == 1
        h.clock.advance(3)
        h.fire_scheduled()
        assert len(pending) == 2


class TestTurnGap:
    def test_gap_blocks_second_run(self):
        h = harness(min_turn_gap_ms=3000)
        h.session.push("query", "第一次")
        h.session.pump()
        assert len(h.turns) == 1
        h.session.push("query", "第二次")
        h.session.pump()
        assert len(h.turns) == 1
        assert len(h.scheduled) == 1

    def test_recheck_fires_after_remaining_time(self):
        h = harness(min_turn_gap_ms=3000)
        h.session.push("query", "第一次")
        h.session.pump()
        h.session.push("query", "第二次")
        h.session.pump()
        delay, _callable = h.scheduled[-1]
        assert 0.0 < delay <= 3.0
        h.clock.advance(3.0)
        h.fire_scheduled()
        assert len(h.turns) == 2

    def test_gap_timer_is_scheduled_once(self):
        h = harness(min_turn_gap_ms=3000)
        h.session.push("query", "第一次")
        h.session.pump()
        h.session.push("query", "第二次")
        for _ in range(3):
            h.session.pump()
        assert len(h.scheduled) == 1


class TestHold:
    def test_immobile_hold_blocks_run(self):
        h = harness()
        h.session.set_hold(Hold.DEAD, "角色死亡")
        h.session.push("query", "过来")
        h.session.pump()
        assert h.turns == []

    def test_blocked_hold_released_by_urgent_entry(self):
        h = harness()
        h.session.set_hold(Hold.BLOCKED, "模型端点不可用")
        h.session.push("query", "过来")
        assert h.session.hold is None
        h.session.pump()
        assert len(h.turns) == 1

    def test_blocked_hold_not_released_by_ambient(self):
        h = harness()
        h.session.set_hold(Hold.BLOCKED, "模型端点不可用")
        h.session.push("tick", "到点了")
        assert h.session.hold is Hold.BLOCKED

    def test_mobility_hold_not_overridden_by_blocked(self):
        h = harness()
        h.session.set_hold(Hold.DEAD, "角色死亡")
        h.session.set_hold(Hold.BLOCKED, "模型端点不可用")
        assert h.session.hold is Hold.DEAD

    def test_blocked_hold_released_by_probe(self):
        h = harness()
        h.session.set_hold(Hold.BLOCKED, "模型端点不可用")
        for _ in range(2):
            h.session.tick()
            assert h.session.hold is Hold.BLOCKED
        h.session.tick()
        assert h.session.hold is None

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
        h = harness()
        h.session.push("query", "过来")
        h.session.push("end", "")
        h.session.pump()
        assert h.session.has_active_session() is False


class TestFailureAndStaleCallbacks:
    def test_first_failure_retries_then_blocks(self):
        h = harness()
        h.session._run_in_background = lambda fn: None
        h.session.push("query", "过来")
        h.session.pump()
        run_id = h.session._run_id
        h.session._run_episode = lambda entries, note: None
        h.session._finish_turn(run_id, None)
        assert h.session.busy is True
        assert h.session.hold is None
        h.session._finish_turn(run_id, None)
        assert h.session.busy is False
        assert h.session.hold is Hold.BLOCKED

    def test_stale_run_id_is_dropped(self):
        h = harness()
        h.session.push("query", "过来")
        h.session.pump()
        spoken = []
        h.session._speak = spoken.append
        h.session._finish_turn(9999, GameSessionOutput(speech="迟到的台词"))
        assert spoken == []

    def test_failed_callback_for_stale_run_ignored(self):
        h = harness()
        h.session.on_call_failed(12345)
        assert h.session.hold is None
        assert h.session.busy is False


class TestSnapshot:
    def test_snapshot_reports_state(self):
        h = harness()
        h.session.push("tick", "到点了")
        snap = h.session.snapshot()
        assert snap["active"] is True
        assert snap["hold"] == ""
        assert snap["inbox"]["size"] == 1

    def test_busy_reported_while_turn_pending(self):
        h = harness()
        h.session._run_in_background = lambda fn: None
        h.session.push("query", "过来")
        h.session.pump()
        assert h.session.snapshot()["busy"] is True


class TestCurrentPosition:
    def test_reads_state_through_client(self):
        h = harness()

        class Client:
            def call(self, op, args=None, timeout_s=None):
                assert op == "state"
                return {"position": {"x": 1, "y": 64, "z": 2}}

        class Adapter:
            client = Client()

        h.session._adapter = Adapter()
        assert h.session.current_position() == {"x": 1, "y": 64, "z": 2}

    def test_without_client_returns_none(self):
        h = harness()
        assert h.session.current_position() is None


class TestPersistence:
    def test_pushed_entries_are_recorded_by_type(self):
        recorded = []
        h = harness(record_note=lambda type_id, text: recorded.append((type_id, text)))
        h.session.push("query", "过来帮我")
        h.session.push("end", "")
        assert recorded == [("user_msg", "过来帮我")]
