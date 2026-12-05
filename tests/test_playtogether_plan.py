"""计划表与 `plan` 工具：入参校验、注入文本、状态不变式。"""

import pytest

from pet.playtogether import init_playtogether_session, reset_playtogether_session
from pet.playtogether.plan import PLAN_MAX_ITEMS, PLAN_STATUSES, PlanBoard, _STATUS_LABELS
from pet.playtogether.session import PlaytogetherSession
from pet.tools.registry import PLAYTOGETHER_TOOL_GROUP, TOOL_REGISTRY


def items(*rows):
    """按顺序造一份合法入参：每行是 (text, status)。"""
    return [{"id": str(index), "text": text, "status": status}
            for index, (text, status) in enumerate(rows, 1)]


def plan_set(**kwargs):
    """经注册表调 `plan__set`。"""
    return TOOL_REGISTRY.get_handler("plan__set")(**kwargs)


class TestPlanBoard:
    def test_set_replaces_whole_plan(self):
        board = PlanBoard()
        assert board.set(items(("砍木头", "in_progress"), ("做工作台", "pending"))) == ""
        assert board.snapshot() == [
            {"id": "1", "text": "砍木头", "status": "in_progress"},
            {"id": "2", "text": "做工作台", "status": "pending"},
        ]
        assert board.set(items(("睡觉", "pending"))) == ""
        assert [item["text"] for item in board.snapshot()] == ["睡觉"]

    def test_empty_list_clears_plan(self):
        board = PlanBoard()
        board.set(items(("砍木头", "pending")))
        assert board.set([]) == ""
        assert board.snapshot() == []
        assert board.text() == ""

    @pytest.mark.parametrize("bad", [
        "不是数组",
        [{"id": "1", "text": "砍木头"}],
        [{"id": "", "text": "砍木头", "status": "pending"}],
        [{"id": "1", "text": "", "status": "pending"}],
        [{"id": "1", "text": "砍木头", "status": "doing"}],
        [{"id": "1", "text": "砍木头", "status": "pending"},
         {"id": "1", "text": "挖矿", "status": "pending"}],
        [{"id": "1", "text": "砍木头", "status": "in_progress"},
         {"id": "2", "text": "挖矿", "status": "in_progress"}],
    ])
    def test_invalid_input_keeps_plan(self, bad):
        board = PlanBoard()
        board.set(items(("砍木头", "pending")))
        assert board.set(bad) != ""
        assert [item["text"] for item in board.snapshot()] == ["砍木头"]

    def test_too_many_items_rejected(self):
        board = PlanBoard()
        rows = [(f"第{n}步", "pending") for n in range(PLAN_MAX_ITEMS + 1)]
        assert board.set(items(*rows)) != ""
        assert board.snapshot() == []

    def test_text_lists_status_labels(self):
        board = PlanBoard()
        rows = items(("砍木头", "in_progress"), ("做工作台", "pending"),
                     ("找石头", "completed"))
        board.set(rows)
        text = board.text()
        for row in rows:
            assert f"{row['id']}. {_STATUS_LABELS[row['status']]}" in text
        assert all(status in PLAN_STATUSES for status in _STATUS_LABELS)

    def test_notice_is_taken_once(self):
        board = PlanBoard()
        board.note_wish_closed(["附近有树，去砍几棵"])
        assert "附近有树，去砍几棵" in board.take_notice()
        assert board.take_notice() == ""

    def test_blank_notice_is_dropped(self):
        board = PlanBoard()
        board.note_wish_closed([""])
        assert board.take_notice() == ""

    def test_clear_drops_plan_and_notice(self):
        board = PlanBoard()
        board.set(items(("砍木头", "pending")))
        board.note_wish_closed(["砍树"])
        board.clear()
        assert board.snapshot() == []
        assert board.take_notice() == ""


class TestPlanTool:
    @pytest.fixture
    def session(self):
        session = PlaytogetherSession()
        init_playtogether_session(session)
        yield session
        reset_playtogether_session()

    def test_registered_under_playtogether_group(self):
        specs = TOOL_REGISTRY.to_tool_specs(groups={PLAYTOGETHER_TOOL_GROUP})
        assert any(spec["name"] == "plan__set" for spec in specs)

    def test_unavailable_without_session(self):
        reset_playtogether_session()
        assert plan_set(items=items(("砍木头", "pending")))["code"] == "plan_unavailable"

    def test_unavailable_when_not_started(self, session):
        assert plan_set(items=items(("砍木头", "pending")))["code"] == "plan_unavailable"

    def test_writes_plan(self, session):
        session.start()
        result = plan_set(items=items(("砍木头", "in_progress"), ("做工作台", "pending")))
        assert result["headline"]
        assert [item["status"] for item in result["items"]] == ["in_progress", "pending"]
        assert [item["text"] for item in session.plan_snapshot()] == ["砍木头", "做工作台"]

    def test_invalid_keeps_plan(self, session):
        session.start()
        plan_set(items=items(("砍木头", "pending")))
        result = plan_set(items=[{"id": "1", "text": "挖矿", "status": "doing"}])
        assert result["code"] == "plan_invalid"
        assert result["hint"]
        assert [item["text"] for item in session.plan_snapshot()] == ["砍木头"]

    def test_empty_items_clear_plan(self, session):
        session.start()
        plan_set(items=items(("砍木头", "pending")))
        assert plan_set(items=[])["items"] == []
        assert session.plan_snapshot() == []

    def test_plan_text_reaches_turn_state(self, session):
        session.start()
        session.set_plan(items(("砍木头", "in_progress")))
        assert f"{_STATUS_LABELS['in_progress']}｜砍木头" in session.plan_text()


class _WishAdapter:
    """够 `_refresh_wishes` 用的最小适配器。"""

    def __init__(self, wishes, done=()):
        self._wishes = wishes
        self._done = set(done)

    def self_start_wishes(self, rhythm):
        return list(self._wishes)

    def wish_text(self, item):
        return str(item.get("text") or "")

    def wish_done(self, wish, rhythm):
        return wish.key in self._done


class TestWishNotice:
    def test_reached_wish_asks_for_plan_review(self):
        session = PlaytogetherSession()
        session.start()
        adapter = _WishAdapter([{"key": "wood", "text": "去砍几棵"}], done={"wood"})
        session._refresh_wishes(adapter, {}, now=0.0)
        assert "去砍几棵" in session.plan_text()
        assert "去砍几棵" not in session.plan_text()

    def test_expired_wish_asks_for_plan_review(self):
        session = PlaytogetherSession()
        session.start()
        session._refresh_wishes(_WishAdapter([{"key": "wood", "text": "去砍几棵"}]), {}, now=0.0)
        session._refresh_wishes(_WishAdapter([]), {}, now=1000.0)
        assert "去砍几棵" in session.plan_text()

    def test_kept_wish_leaves_no_notice(self):
        session = PlaytogetherSession()
        session.start()
        session._refresh_wishes(_WishAdapter([{"key": "wood", "text": "去砍几棵"}]), {}, now=0.0)
        assert session.plan_text() == ""


class TestPlanPersistence:
    def test_plan_survives_new_board(self, tmp_path):
        db = str(tmp_path / "pet.db")
        first = PlanBoard()
        first.load("minecraft", db)
        first.set(items(("砍木头", "in_progress"), ("做工作台", "pending")))

        second = PlanBoard()
        second.load("minecraft", db)

        assert [item["text"] for item in second.snapshot()] == ["砍木头", "做工作台"]
        assert [item["status"] for item in second.snapshot()] == ["in_progress", "pending"]

    def test_plans_are_separated_by_game(self, tmp_path):
        db = str(tmp_path / "pet.db")
        first = PlanBoard()
        first.load("minecraft", db)
        first.set(items(("砍木头", "pending")))
        other = PlanBoard()
        other.load("terraria", db)
        other.set(items(("挖矿", "pending")))

        reloaded = PlanBoard()
        reloaded.load("minecraft", db)

        assert [item["text"] for item in reloaded.snapshot()] == ["砍木头"]

    def test_empty_items_clear_stored_plan(self, tmp_path):
        db = str(tmp_path / "pet.db")
        board = PlanBoard()
        board.load("minecraft", db)
        board.set(items(("砍木头", "pending")))
        board.set([])

        reloaded = PlanBoard()
        reloaded.load("minecraft", db)

        assert reloaded.snapshot() == []

    def test_clear_removes_stored_plan(self, tmp_path):
        db = str(tmp_path / "pet.db")
        board = PlanBoard()
        board.load("minecraft", db)
        board.set(items(("砍木头", "pending")))
        board.clear()

        reloaded = PlanBoard()
        reloaded.load("minecraft", db)

        assert reloaded.snapshot() == []

    def test_unbound_board_writes_nothing(self, tmp_path):
        db = str(tmp_path / "pet.db")
        board = PlanBoard()
        board.set(items(("砍木头", "pending")))

        reloaded = PlanBoard()
        reloaded.load("minecraft", db)

        assert reloaded.snapshot() == []

    def test_start_loads_plan_for_current_game(self):
        session = PlaytogetherSession()
        loaded = []
        session._plan.load = lambda game, db_path=None: loaded.append(game)

        session.attach(playtogether_id="minecraft")

        assert loaded == ["minecraft"]
