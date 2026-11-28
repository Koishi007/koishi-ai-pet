"""输入队列：熟度与取件看同一段队列，超限如实记账。"""

from pet.playtogether.inbox import Inbox, longest_wait_s
from pet.playtogether.types import lookup


def fresh(cap: int = 200) -> Inbox:
    return Inbox(cap=cap)


class TestRipeness:
    def test_urgent_entry_ripens_immediately(self):
        inbox = fresh()
        inbox.push("query", "过来", ts=0.0)
        assert inbox.ripeness(now=0.0, level=10).ripe

    def test_ambient_only_never_ripens(self):
        inbox = fresh()
        for _ in range(20):
            inbox.push("tick", "到点了", ts=0.0)
        assert not inbox.ripeness(now=10_000.0, level=1).ripe

    def test_waking_entries_reach_threshold(self):
        inbox = fresh()
        inbox.push("task_done", "走到目标点", ts=0.0)
        assert not inbox.ripeness(now=0.0, level=2).ripe
        inbox.push("task_done", "挖完石头", ts=0.0)
        assert inbox.ripeness(now=0.0, level=2).ripe

    def test_oldest_entry_waits_long_enough(self):
        inbox = fresh()
        inbox.push("task_done", "走到目标点", ts=0.0)
        assert not inbox.ripeness(now=longest_wait_s(2) - 1, level=2).ripe
        assert inbox.ripeness(now=longest_wait_s(2) + 1, level=2).ripe

    def test_level_is_clamped_to_1_10(self):
        assert longest_wait_s(0) == longest_wait_s(1)
        assert longest_wait_s(99) == longest_wait_s(10)

    def test_ripeness_is_idempotent(self):
        inbox = fresh()
        inbox.push("task_done", "完成", ts=0.0)
        inbox.push("task_done", "又完成", ts=0.0)
        assert inbox.ripeness(0.0, 2) == inbox.ripeness(0.0, 2)


class TestTakeForCall:
    def test_ripe_always_yields_non_empty_take(self):
        inbox = fresh()
        inbox.push("task_done", "完成", ts=0.0)
        inbox.push("task_done", "又完成", ts=0.0)
        assert inbox.ripeness(0.0, 2).ripe
        assert inbox.take_for_call(answer_due=True)

    def test_ambient_joins_any_call_without_waking(self):
        inbox = fresh()
        inbox.push("tick", "到点了", ts=0.0)
        assert not inbox.ripeness(0.0, 2).ripe
        assert not inbox.wants_answer()
        taken = inbox.take_for_call(answer_due=True)
        assert [entry.type for entry in taken] == ["tick"]

    def test_taken_entries_leave_queue(self):
        inbox = fresh()
        inbox.push("query", "过来", ts=0.0)
        inbox.take_for_call(answer_due=True)
        assert len(inbox) == 0

    def test_wants_answer_only_counts_waking_entries(self):
        inbox = fresh()
        inbox.push("tick", "到点了", ts=0.0)
        inbox.push("task_done", "完成", ts=0.0)
        assert inbox.wants_answer()


class TestWall:
    def test_control_entry_blocks_entries_behind_it(self):
        inbox = fresh()
        inbox.push("end", "", ts=0.0)
        inbox.push("query", "过来", ts=0.0)
        assert not inbox.ripeness(0.0, 1).ripe
        assert not inbox.wants_answer()
        assert inbox.take_for_call(answer_due=True) == []

    def test_entries_before_control_are_handled_first(self):
        inbox = fresh()
        inbox.push("query", "过来", ts=0.0)
        inbox.push("end", "", ts=0.0)
        assert inbox.ripeness(0.0, 1).ripe
        assert [entry.type for entry in inbox.next_controls()] == ["end"]

    def test_control_entry_itself_is_not_taken_for_call(self):
        inbox = fresh()
        inbox.push("task_done", "完成", ts=0.0)
        inbox.push("end", "", ts=0.0)
        taken = inbox.take_for_call(answer_due=True)
        assert [entry.type for entry in taken] == ["task_done"]

    def test_take_controls_leaves_later_entries(self):
        inbox = fresh()
        inbox.push("end", "", ts=0.0)
        inbox.push("query", "过来", ts=0.0)
        assert [entry.type for entry in inbox.next_controls()] == ["end"]
        assert [entry.type for entry in inbox.take_controls()] == ["end"]
        assert inbox.next_controls() == []


class TestCapacity:
    def test_overflow_drops_oldest_ambient_first(self):
        inbox = fresh(cap=3)
        inbox.push("task_done", "一", ts=0.0)
        inbox.push("tick", "旧", ts=0.0)
        inbox.push("query", "过来", ts=0.0)
        inbox.push("task_done", "三", ts=0.0)
        assert len(inbox) == 3
        types = [entry.type for entry in inbox.take_for_call(answer_due=True)]
        assert "tick" not in types

    def test_overflow_records_dropped_note(self):
        inbox = fresh(cap=2)
        for index in range(4):
            inbox.push("tick", f"第{index}次", ts=float(index))
        assert inbox.dropped_count() == 2
        note = inbox.take_dropped_note()
        assert note is not None and "2" in note
        assert inbox.take_dropped_note() is None

    def test_control_entry_survives_dropping(self):
        inbox = fresh(cap=2)
        inbox.push("end", "", ts=0.0)
        inbox.push("query", "过来", ts=0.0)
        inbox.push("task_done", "完成", ts=0.0)
        assert [entry.type for entry in inbox.next_controls()] == ["end"]


class TestClearAndSnapshot:
    def test_clear_types_removes_matching_entries(self):
        inbox = fresh()
        inbox.push("query", "别玩了", ts=0.0)
        inbox.push("task_done", "完成", ts=0.0)
        assert inbox.clear_types("query") == 1
        assert [entry.type for entry in inbox.take_for_call(answer_due=True)] == ["task_done"]

    def test_clear_all_empties_queue(self):
        inbox = fresh()
        inbox.push("query", "过来", ts=0.0)
        inbox.push("tick", "到点了", ts=0.0)
        assert inbox.clear_all() == 2
        assert len(inbox) == 0

    def test_snapshot_reports_size_and_dropped(self):
        inbox = fresh(cap=1)
        inbox.push("query", "一", ts=0.0)
        inbox.push("query", "二", ts=0.0)
        snap = inbox.snapshot()
        assert snap["size"] == 1
        assert snap["dropped"] == 1

    def test_urgent_flag_combines_type_and_sender(self):
        inbox = fresh()
        entry = inbox.push("end", "")
        assert entry.urgent is False
        forwarded = inbox.push("task_done", "失败了", urgent=True)
        assert forwarded.urgent is True
        assert lookup("query").always_urgent is True
