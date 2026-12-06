"""计划表与 `plan` 工具：建计划、逐节点推进、注入文本与状态不变式。"""

import pytest

from pet.playtogether import init_playtogether_session, reset_playtogether_session
from pet.playtogether.plan import PLAN_MAX_ITEMS, PLAN_STATUSES, PlanBoard, _STATUS_LABELS
from pet.playtogether.session import PlaytogetherSession
from pet.tools.registry import PLAYTOGETHER_TOOL_GROUP, TOOL_REGISTRY


def plan_create(**kwargs):
    """经注册表调 `plan__create`。"""
    return TOOL_REGISTRY.get_handler("plan__create")(**kwargs)


def plan_update(**kwargs):
    """经注册表调 `plan__update`。"""
    return TOOL_REGISTRY.get_handler("plan__update")(**kwargs)


def statuses(board):
    return [node["status"] for node in board.snapshot()["nodes"]]


def texts(board):
    return [node["text"] for node in board.snapshot()["nodes"]]


class TestPlanBoardCreate:
    def test_first_step_starts_running(self):
        board = PlanBoard()
        assert board.create(["砍木头", "做工作台"], "做套工具") == ""
        plan = board.snapshot()
        assert plan["goal"] == "做套工具"
        assert [node["text"] for node in plan["nodes"]] == ["砍木头", "做工作台"]
        assert [node["status"] for node in plan["nodes"]] == ["in_progress", "pending"]
        assert [node["id"] for node in plan["nodes"]] == ["1", "2"]

    def test_create_replaces_old_plan(self):
        board = PlanBoard()
        board.create(["砍木头"])
        board.create(["睡觉"])
        assert texts(board) == ["睡觉"]

    def test_nodes_carry_created_and_updated(self):
        board = PlanBoard()
        board.create(["砍木头"])
        node = board.snapshot()["nodes"][0]
        assert node["created"] > 0
        assert node["updated"] >= node["created"]

    @pytest.mark.parametrize("bad", ["不是数组", [], ["", "砍木头"]])
    def test_invalid_input_keeps_plan(self, bad):
        board = PlanBoard()
        board.create(["砍木头"])
        assert board.create(bad) != ""
        assert texts(board) == ["砍木头"]

    def test_too_many_steps_rejected(self):
        board = PlanBoard()
        assert board.create([f"第{n}步" for n in range(PLAN_MAX_ITEMS + 1)]) != ""
        assert board.snapshot()["nodes"] == []

    def test_accepts_object_steps(self):
        board = PlanBoard()
        assert board.create([{"text": "砍木头"}]) == ""
        assert texts(board) == ["砍木头"]


class TestPlanBoardUpdate:
    def test_complete_then_advance(self):
        board = PlanBoard()
        board.create(["砍木头", "做工作台"])
        assert board.update(seq=1, status="completed") == ""
        assert board.update(seq=2, status="in_progress") == ""
        assert statuses(board) == ["completed", "in_progress"]

    def test_update_moves_timestamp(self):
        board = PlanBoard()
        board.create(["砍木头"])
        before = board.snapshot()["nodes"][0]["updated"]
        assert board.update(seq=1, status="completed") == ""
        assert board.snapshot()["nodes"][0]["updated"] >= before

    def test_rewrite_text(self):
        board = PlanBoard()
        board.create(["砍木头"])
        assert board.update(seq=1, text="砍 8 块原木") == ""
        assert texts(board) == ["砍 8 块原木"]

    def test_append_step(self):
        board = PlanBoard()
        board.create(["砍木头"])
        assert board.update(add="做工作台") == ""
        assert texts(board) == ["砍木头", "做工作台"]
        assert statuses(board) == ["in_progress", "pending"]

    def test_append_respects_limit(self):
        board = PlanBoard()
        board.create([f"第{n}步" for n in range(PLAN_MAX_ITEMS)])
        assert board.update(add="多一步") != ""
        assert len(board.snapshot()["nodes"]) == PLAN_MAX_ITEMS

    def test_second_running_rejected(self):
        board = PlanBoard()
        board.create(["砍木头", "做工作台"])
        error = board.update(seq=2, status="in_progress")
        assert error != ""
        assert statuses(board) == ["in_progress", "pending"]

    def test_unknown_seq_rejected(self):
        board = PlanBoard()
        board.create(["砍木头"])
        error = board.update(seq=9, status="completed")
        assert "9" in error
        assert statuses(board) == ["in_progress"]

    @pytest.mark.parametrize("kwargs", [
        {}, {"seq": 1}, {"seq": 1, "status": "doing"}, {"seq": 1, "text": "  "},
        {"seq": "abc", "status": "completed"}, {"add": "  "},
    ])
    def test_invalid_update_keeps_plan(self, kwargs):
        board = PlanBoard()
        board.create(["砍木头"])
        assert board.update(**kwargs) != ""
        assert texts(board) == ["砍木头"]


class TestPlanText:
    def test_text_lists_status_labels(self):
        board = PlanBoard()
        board.create(["砍木头", "做工作台", "找石头"])
        board.update(seq=1, status="completed")
        board.update(seq=2, status="in_progress")
        text = board.text()
        for status in PLAN_STATUSES:
            assert _STATUS_LABELS[status] in text or status == "pending"
        assert "1. 已完成｜砍木头" in text
        assert "2. 进行中｜做工作台" in text

    def test_text_shows_goal_and_progress(self):
        board = PlanBoard()
        board.create(["砍木头"], "弄点木头")
        text = board.text()
        assert "弄点木头" in text
        assert "0/1 完成" in text

    def test_finished_plan_says_so(self):
        board = PlanBoard()
        board.create(["砍木头"])
        board.update(seq=1, status="completed")
        assert "已全部完成" in board.text()

    def test_overall_status_while_running(self):
        board = PlanBoard()
        board.create(["砍木头", "做工作台"])
        assert board.snapshot()["status"] == "进行中"
        assert "当前计划（进行中" in board.text()

    def test_overall_status_all_done(self):
        board = PlanBoard()
        board.create(["砍木头"])
        board.update(seq=1, status="completed")
        assert board.snapshot()["status"] == "已完成"
        assert "当前计划（已完成" in board.text()

    def test_overall_status_not_started(self):
        board = PlanBoard()
        board.create(["砍木头"])
        board.update(seq=1, status="pending")
        assert board.snapshot()["status"] == "未开始"
        assert "当前计划（未开始" in board.text()

    def test_empty_plan_has_no_text(self):
        assert PlanBoard().text() == ""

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
        board.create(["砍木头"])
        board.note_wish_closed(["砍树"])
        board.clear()
        assert board.snapshot()["nodes"] == []
        assert board.take_notice() == ""


class TestPlanTool:
    @pytest.fixture
    def session(self):
        session = PlaytogetherSession()
        init_playtogether_session(session)
        yield session
        reset_playtogether_session()

    def test_both_methods_registered(self):
        specs = TOOL_REGISTRY.to_tool_specs(groups={PLAYTOGETHER_TOOL_GROUP})
        names = {spec["name"] for spec in specs}
        assert {"plan__create", "plan__update"} <= names

    def test_unavailable_without_session(self):
        reset_playtogether_session()
        assert plan_create(steps=["砍木头"])["code"] == "plan_unavailable"

    def test_unavailable_when_not_started(self, session):
        assert plan_create(steps=["砍木头"])["code"] == "plan_unavailable"

    def test_create_writes_plan(self, session):
        session.start()
        result = plan_create(steps=["砍木头", "做工作台"], goal="做套工具")
        assert result["headline"]
        assert [node["id"] for node in result["plan"]["nodes"]] == ["1", "2"]
        assert [node["status"] for node in result["plan"]["nodes"]] == ["in_progress", "pending"]

    def test_update_moves_node(self, session):
        session.start()
        plan_create(steps=["砍木头", "做工作台"])
        result = plan_update(id="1", status="completed")
        assert result["plan"]["nodes"][0]["status"] == "completed"

    def test_invalid_keeps_plan(self, session):
        session.start()
        plan_create(steps=["砍木头"])
        result = plan_update(id="1", status="doing")
        assert result["code"] == "plan_invalid"
        assert result["hint"]
        assert [node["text"] for node in session.plan_snapshot()["nodes"]] == ["砍木头"]

    def test_plan_text_reaches_turn_state(self, session):
        session.start()
        session.create_plan(["砍木头"])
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
        first.create(["砍木头", "做工作台"], "做套工具")

        second = PlanBoard()
        second.load("minecraft", db)

        plan = second.snapshot()
        assert plan["goal"] == "做套工具"
        assert [node["text"] for node in plan["nodes"]] == ["砍木头", "做工作台"]
        assert [node["status"] for node in plan["nodes"]] == ["in_progress", "pending"]

    def test_node_timestamps_survive_reload(self, tmp_path):
        db = str(tmp_path / "pet.db")
        first = PlanBoard()
        first.load("minecraft", db)
        first.create(["砍木头"])
        first.update(seq=1, status="completed")
        saved = first.snapshot()["nodes"][0]

        second = PlanBoard()
        second.load("minecraft", db)
        assert second.snapshot()["nodes"][0]["updated"] == saved["updated"]

    def test_plans_are_separated_by_game(self, tmp_path):
        db = str(tmp_path / "pet.db")
        first = PlanBoard()
        first.load("minecraft", db)
        first.create(["砍木头"])
        other = PlanBoard()
        other.load("terraria", db)
        other.create(["挖矿"])

        reloaded = PlanBoard()
        reloaded.load("minecraft", db)

        assert [node["text"] for node in reloaded.snapshot()["nodes"]] == ["砍木头"]

    def test_clear_removes_stored_plan(self, tmp_path):
        db = str(tmp_path / "pet.db")
        board = PlanBoard()
        board.load("minecraft", db)
        board.create(["砍木头"])
        board.clear()

        reloaded = PlanBoard()
        reloaded.load("minecraft", db)

        assert reloaded.snapshot()["nodes"] == []

    def test_unbound_board_writes_nothing(self, tmp_path):
        db = str(tmp_path / "pet.db")
        board = PlanBoard()
        board.create(["砍木头"])

        reloaded = PlanBoard()
        reloaded.load("minecraft", db)

        assert reloaded.snapshot()["nodes"] == []

    def test_start_loads_plan_for_current_game(self):
        session = PlaytogetherSession()
        loaded = []
        session._plan.load = lambda game, db_path=None: loaded.append(game)

        session.attach(playtogether_id="minecraft")

        assert loaded == ["minecraft"]
