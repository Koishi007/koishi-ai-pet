"""会话内核：急件开轮、急件重入间隔、间隔闭环、挂起无输出、回调按 id 丢弃。"""

import logging

import pytest

from pet.playtogether.playtogether_output import PlaytogetherSessionOutput
from pet.playtogether.session import PlaytogetherSession
from pet.playtogether.input_types import Delivery, lookup, register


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


class StateAdapter:
    """够 tick 用的最小适配器：读数与挂起说法都由测试给。"""

    def __init__(self, rhythm: dict, note: str = ""):
        self.rhythm_value = rhythm
        self.note = note

    def inbox_cap(self):
        return 200

    def urgent_gap_ms(self, type_id):
        return 0

    def rhythm(self):
        return self.rhythm_value

    def hold_note(self, rhythm):
        return self.note

    def terminal(self, rhythm):
        return None

    def next_delay(self, rhythm):
        return 20.0

    def self_start_interval(self, rhythm):
        return 0.0

    def sync(self, rhythm, now):
        return []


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
        self.session = PlaytogetherSession(
            dispatch=self.dispatch, schedule=self.schedule, now=self.clock, **kwargs)
        self.session.start()

    def record_turn(self, entries, note, skip=()):
        self.turns.append(list(entries))
        self.skips.append(skip)
        return PlaytogetherSessionOutput(summary="ok")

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
    def test_self_start_needs_no_notice(self):
        class PromptAdapter(StateAdapter):
            def __init__(self):
                super().__init__({"position": [0, 64, 0]})

            def self_start_interval(self, rhythm):
                return 30.0

            def self_start_ready(self, rhythm):
                return True

            def self_start_max_interval(self):
                return 120.0

            def self_start_prompt(self, rhythm):
                return "按计划推进"

        h = harness(adapter=PromptAdapter())
        h.clock.advance(60.0)
        h.session.tick()
        assert [entry.text for entry in h.turns[0]] == ["按计划推进"]

    def test_first_self_start_waits_five_seconds(self):
        """连接成功后首轮只等 5 秒，不走翻倍周期。"""
        class PromptAdapter(StateAdapter):
            def __init__(self):
                super().__init__({"position": [0, 64, 0]})

            def self_start_interval(self, rhythm):
                return 30.0

            def self_start_ready(self, rhythm):
                return True

            def self_start_max_interval(self):
                return 120.0

            def self_start_prompt(self, rhythm):
                return "按计划推进"

        h = harness(adapter=PromptAdapter())
        h.clock.advance(4.0)
        h.session.tick()
        assert h.turns == []
        h.clock.advance(1.0)
        h.session.tick()
        assert [entry.text for entry in h.turns[0]] == ["按计划推进"]

    def test_startup_events_keep_first_drive_due(self):
        """进世界、天亮这类系统事件紧随连接到达，不能把首轮加速冲掉。"""
        h = harness()
        h.session.push("tick", "天亮了")
        assert h.session.next_wake() < 20.0

    def test_player_speech_cancels_first_drive_due(self):
        h = harness()
        h.session.push("normal_chat", "过来帮我")
        assert h.session.next_wake() == 20.0

    def test_urgent_entry_starts_run(self):
        h = harness()
        h.session.push("normal_chat", "过来帮我")
        h.session.pump()
        assert h.session.busy is False
        assert len(h.turns) == 1

    def test_pump_converges_after_single_turn(self):
        h = harness()
        for _ in range(3):
            h.session.push("hurt_probe", "完成")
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
        h.session.push("normal_chat", "过来")
        h.session.pump()
        assert len(h.turns) == 2

    def test_run_holds_off_until_finished(self):
        pending = []
        h = harness()
        h.session._run_in_background = pending.append
        h.session.push("normal_chat", "过来帮我")
        h.session.pump()
        assert h.session.busy is True
        assert len(pending) == 1
        h.session.push("hurt_probe", "完成")
        h.session.pump()
        assert h.session.busy is True
        assert len(pending) == 1

    def test_finished_run_opens_next_for_pending_urgent(self):
        """一轮结束时队里还有要回应的条目，当场开下一轮，不等定时推进。"""
        pending = []
        h = harness()
        h.session._run_in_background = pending.append
        h.session.push("normal_chat", "过来帮我")
        h.session.pump()
        h.session.push("hurt_probe", "完成")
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
        h.session.push("normal_chat", "过来帮我")
        h.session.pump()
        h.session.push("hurt_probe", "完成")
        pending[0]()
        assert len(pending) == 1
        h.clock.advance(3)
        h.fire_scheduled()
        assert len(pending) == 2


class TestTurnGap:
    def test_gap_blocks_second_run(self):
        h = harness(min_turn_gap_ms=3000)
        h.session.push("normal_chat", "第一次")
        h.session.pump()
        assert len(h.turns) == 1
        h.session.push("normal_chat", "第二次")
        h.session.pump()
        assert len(h.turns) == 1
        assert len(h.scheduled) == 1

    def test_recheck_fires_after_remaining_time(self):
        h = harness(min_turn_gap_ms=3000)
        h.session.push("normal_chat", "第一次")
        h.session.pump()
        h.session.push("normal_chat", "第二次")
        h.session.pump()
        delay, _callable = h.scheduled[-1]
        assert 0.0 < delay <= 3.0
        h.clock.advance(3.0)
        h.fire_scheduled()
        assert len(h.turns) == 2

    def test_gap_timer_is_scheduled_once(self):
        h = harness(min_turn_gap_ms=3000)
        h.session.push("normal_chat", "第一次")
        h.session.pump()
        h.session.push("normal_chat", "第二次")
        for _ in range(3):
            h.session.pump()
        assert len(h.scheduled) == 1


class TestHold:
    def test_game_hold_blocks_run(self):
        h = harness()
        h.session.set_game_hold("倒地不起")
        h.session.push("normal_chat", "过来")
        h.session.pump()
        assert h.turns == []

    def test_model_hold_released_by_urgent_entry(self):
        h = harness()
        h.session.set_model_hold(True)
        h.session.push("normal_chat", "过来")
        assert not h.session.hold
        h.session.pump()
        assert len(h.turns) == 1

    def test_model_hold_not_released_by_ambient(self):
        h = harness()
        h.session.set_model_hold(True)
        h.session.push("tick", "到点了")
        assert h.session.hold

    def test_game_hold_not_released_by_urgent_entry(self):
        h = harness()
        h.session.set_game_hold("倒地不起")
        h.session.push("normal_chat", "过来")
        assert h.session.hold == "倒地不起"

    def test_game_hold_owns_the_sentence(self):
        h = harness()
        h.session.set_game_hold("倒地不起")
        h.session.set_model_hold(True)
        assert h.session.hold == "倒地不起"

    def test_model_hold_released_by_probe(self):
        h = harness()
        h.session.set_model_hold(True)
        for _ in range(2):
            h.session.tick()
            assert h.session.hold
        h.session.tick()
        assert not h.session.hold

    def test_game_hold_follows_observation(self):
        adapter = StateAdapter({"position": [0, 64, 0]}, "倒地不起")
        h = harness(adapter=adapter)
        h.session.push("normal_chat", "过来")
        h.session.tick()
        assert h.turns == []
        adapter.note = ""
        h.session.tick()
        assert len(h.turns) == 1

    def test_paused_pump_writes_no_log(self, caplog):
        h = harness()
        h.session.set_game_hold("倒地不起")
        with caplog.at_level(logging.DEBUG):
            caplog.clear()
            for _ in range(5):
                h.session.pump()
        assert [r for r in caplog.records if "PlaytogetherSession" in r.name] == []


class TestPumpReentry:
    def test_reentrant_pump_marks_again_without_recursing(self):
        h = harness()
        seen = []

        def reenter():
            seen.append(h.session._pumping)
            h.session.pump()

        h.session.push("normal_chat", "过来")
        h.session._dispatch = lambda fn: (reenter(), fn())
        h.session.pump()
        assert seen and all(flag is True for flag in seen)

    def test_end_control_ends_session(self):
        h = harness()
        h.session.push("end", "")
        h.session.pump()
        assert h.session.has_active_session() is False

    def test_control_behind_waking_entry_runs_after_take(self):
        h = harness()
        h.session.push("normal_chat", "过来")
        h.session.push("end", "")
        h.session.pump()
        assert h.session.has_active_session() is False


class TestFailureAndStaleCallbacks:
    def test_first_failure_retries_then_blocks(self):
        h = harness()
        h.session._run_in_background = lambda fn: None
        h.session.push("normal_chat", "过来")
        h.session.pump()
        run_id = h.session._run_id
        h.session._run_episode = lambda entries, note: None
        h.session._finish_turn(run_id, None)
        assert h.session.busy is True
        assert not h.session.hold
        h.session._finish_turn(run_id, None)
        assert h.session.busy is False
        assert h.session.hold

    def test_stale_run_id_is_dropped(self):
        h = harness()
        h.session.push("normal_chat", "过来")
        h.session.pump()
        spoken = []
        h.session._speak = spoken.append
        h.session._finish_turn(9999, PlaytogetherSessionOutput(speech="迟到的台词"))
        assert spoken == []

    def test_failed_callback_for_stale_run_ignored(self):
        h = harness()
        h.session.on_call_failed(12345)
        assert not h.session.hold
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
        h.session.push("normal_chat", "过来")
        h.session.pump()
        assert h.session.snapshot()["busy"] is True


class TestSteering:
    def test_urgent_entry_waits_in_steering_box_while_busy(self):
        h = harness()
        h.session._set_busy(True)
        h.session.push("normal_chat", "别挖了")
        h.session.pump()

        assert h.turns == []
        assert [entry.text for entry in h.session.take_steering()] == ["别挖了"]
        assert h.session.take_steering() == []

    def test_unused_steering_returns_to_inbox(self):
        h = harness()
        h.session._set_busy(True)
        h.session.push("normal_chat", "别挖了")
        h.session.pump()
        h.session._set_busy(False)
        h.session.pump()

        assert h.session.take_steering() == []
        assert [entry.text for entry in h.turns[0]] == ["别挖了"]


class TestPersistence:
    def test_pushed_entries_are_recorded_by_type(self):
        recorded = []
        chats = []
        h = harness(record_entry=lambda type_id, text: recorded.append((type_id, text)),
                    record_chat=chats.append)
        h.session.push("normal_chat", "过来帮我")
        h.session.push("end", "")
        assert recorded == [("user_msg", "过来帮我")]
        assert chats == ["过来帮我"]

    def test_owner_speech_reaches_chat_history(self):
        """游戏内公屏与私聊也算玩家话语，聊天历史窗口要看到，不能只有事件日志。"""
        import pet.playtogether.minecraft as minecraft

        minecraft._register_types()
        chats = []
        h = harness(record_chat=chats.append)
        h.session.push("minecraft_chat", "有人在吗")
        h.session.push("minecraft_whisper", "过来一下")
        h.session.push("hurt", "被僵尸打了一下")
        assert chats == ["有人在吗", "过来一下"]

    def test_completion_type_goes_through_completion_writer(self):
        """声明为完成回执的类型走配对写入，不当普通事件落库。"""
        try:
            register("completion_probe", Delivery.STEER, always_urgent=True,
                     owner="test", completion=True, label="动作回执", hint="接着做")
        except ValueError:
            pass
        assert lookup("completion_probe").event_type == "tool_result"

        completions = []
        h = harness(record_completion=lambda call_id, text, ok=True:
                    completions.append((call_id, text, ok)))
        h.session.push("completion_probe", "挖了 10 个石头",
                       tool_call_id="c1", ok=True)
        assert completions == [("c1", "挖了 10 个石头", True)]
