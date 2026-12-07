"""输入队列：熟度与取件看同一段队列，超限如实记账。"""

import pytest

from pet.playtogether.input_queue import InputQueue
from pet.playtogether.input_types import Delivery, lookup, register


@pytest.fixture(autouse=True)
def steady_type():
    """登记样本类型：非恒急的唤醒条目、可升格的险情条目。真实游戏类型由子包登记，测试不依赖装配顺序。"""
    for type_id, delivery, urgent in (("steady_probe", Delivery.STEER, False),
                                      ("danger_probe", Delivery.NOTICE, False),
                                      ("done_probe", Delivery.STEER, True)):
        try:
            register(type_id, delivery, always_urgent=urgent, owner="test")
        except ValueError:
            pass


def fresh(cap: int = 200) -> InputQueue:
    return InputQueue(cap=cap)


class TestUrgent:
    def test_urgent_entry_opens_a_run(self):
        inbox = fresh()
        inbox.push("normal_chat", "过来", ts=0.0)
        assert inbox.urgent_pending()

    def test_ambient_only_never_opens_a_run(self):
        inbox = fresh()
        for _ in range(20):
            inbox.push("tick", "到点了", ts=0.0)
        assert not inbox.urgent_pending()

    def test_non_urgent_waking_entry_never_opens_a_run(self):
        """非急的唤醒条目只在被取件时捎带，不单独开轮。"""
        inbox = fresh()
        for _ in range(20):
            inbox.push("steady_probe", "走到目标点", ts=0.0)
        assert not inbox.urgent_pending()

    def test_urgent_pending_is_idempotent(self):
        inbox = fresh()
        inbox.push("done_probe", "完成", ts=0.0)
        inbox.push("done_probe", "又完成", ts=0.0)
        assert inbox.urgent_pending() is True
        assert inbox.urgent_pending() is True

    def test_ambient_ignores_sender_urgency(self):
        inbox = fresh()
        inbox.push("tick", "到点了", ts=0.0, urgent=True)
        assert not inbox.urgent_pending()

    def test_notice_escalates_when_sender_marks_urgent(self):
        inbox = fresh()
        inbox.push("danger_probe", "脚下踩空", ts=0.0, urgent=True)
        assert inbox.urgent_pending()

    def test_urgent_types_stop_at_the_wall(self):
        inbox = fresh()
        inbox.push("normal_chat", "过来", ts=0.0)
        inbox.push("done_probe", "完成", ts=0.0)
        inbox.push("end", "", ts=0.0)
        inbox.push("normal_chat", "再过来", ts=0.0)
        assert inbox.urgent_types() == frozenset({"normal_chat", "done_probe"})


class TestTakeForCall:
    def test_urgent_take_is_never_empty(self):
        inbox = fresh()
        inbox.push("done_probe", "完成", ts=0.0)
        inbox.push("done_probe", "又完成", ts=0.0)
        assert inbox.urgent_pending()
        assert inbox.take_for_call(answer_due=True)

    def test_ambient_joins_any_call_without_waking(self):
        inbox = fresh()
        inbox.push("tick", "到点了", ts=0.0)
        assert not inbox.urgent_pending()
        assert not inbox.wants_answer()
        taken = inbox.take_for_call(answer_due=True)
        assert [entry.type for entry in taken] == ["tick"]

    def test_taken_entries_leave_queue(self):
        inbox = fresh()
        inbox.push("normal_chat", "过来", ts=0.0)
        inbox.take_for_call(answer_due=True)
        assert len(inbox) == 0

    def test_wants_answer_only_counts_waking_entries(self):
        inbox = fresh()
        inbox.push("tick", "到点了", ts=0.0)
        inbox.push("done_probe", "完成", ts=0.0)
        assert inbox.wants_answer()


class TestWall:
    def test_control_entry_blocks_entries_behind_it(self):
        inbox = fresh()
        inbox.push("end", "", ts=0.0)
        inbox.push("normal_chat", "过来", ts=0.0)
        assert not inbox.urgent_pending()
        assert not inbox.wants_answer()
        assert inbox.take_for_call(answer_due=True) == []

    def test_entries_before_control_are_handled_first(self):
        inbox = fresh()
        inbox.push("normal_chat", "过来", ts=0.0)
        inbox.push("end", "", ts=0.0)
        assert inbox.urgent_pending()
        assert [entry.type for entry in inbox.next_controls()] == ["end"]

    def test_control_entry_itself_is_not_taken_for_call(self):
        inbox = fresh()
        inbox.push("done_probe", "完成", ts=0.0)
        inbox.push("end", "", ts=0.0)
        taken = inbox.take_for_call(answer_due=True)
        assert [entry.type for entry in taken] == ["done_probe"]

    def test_take_controls_leaves_later_entries(self):
        inbox = fresh()
        inbox.push("end", "", ts=0.0)
        inbox.push("normal_chat", "过来", ts=0.0)
        assert [entry.type for entry in inbox.next_controls()] == ["end"]
        assert [entry.type for entry in inbox.take_controls()] == ["end"]
        assert inbox.next_controls() == []


class TestCapacity:
    def test_overflow_drops_oldest_ambient_first(self):
        inbox = fresh(cap=3)
        inbox.push("done_probe", "一", ts=0.0)
        inbox.push("tick", "旧", ts=0.0)
        inbox.push("normal_chat", "过来", ts=0.0)
        inbox.push("done_probe", "三", ts=0.0)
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
        inbox.push("normal_chat", "过来", ts=0.0)
        inbox.push("done_probe", "完成", ts=0.0)
        assert [entry.type for entry in inbox.next_controls()] == ["end"]


class TestClearAndSnapshot:
    def test_clear_types_removes_matching_entries(self):
        inbox = fresh()
        inbox.push("normal_chat", "别玩了", ts=0.0)
        inbox.push("done_probe", "完成", ts=0.0)
        assert inbox.clear_types("normal_chat") == 1
        assert [entry.type for entry in inbox.take_for_call(answer_due=True)] == ["done_probe"]

    def test_clear_all_empties_queue(self):
        inbox = fresh()
        inbox.push("normal_chat", "过来", ts=0.0)
        inbox.push("tick", "到点了", ts=0.0)
        assert inbox.clear_all() == 2
        assert len(inbox) == 0

    def test_snapshot_reports_size_and_dropped(self):
        inbox = fresh(cap=1)
        inbox.push("normal_chat", "一", ts=0.0)
        inbox.push("normal_chat", "二", ts=0.0)
        snap = inbox.snapshot()
        assert snap["size"] == 1
        assert snap["dropped"] == 1

    def test_urgent_flag_combines_type_and_sender(self):
        inbox = fresh()
        entry = inbox.push("end", "")
        assert entry.urgent is False
        forwarded = inbox.push("done_probe", "失败了", urgent=True)
        assert forwarded.urgent is True
        assert lookup("normal_chat").always_urgent is True

    def test_images_ride_along_with_the_entry(self):
        inbox = fresh()
        image = {"mime": "image/jpeg", "base64": "AAAA"}
        entry = inbox.push("image", "看看这个", ts=0.0, images=(image,))
        assert entry.images == (image,)
        assert inbox.push("tick", "提醒", ts=0.0).images == ()
