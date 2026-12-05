"""会话结束：摘要写回桌面会话、不阻塞主线程、失败不影响收场。"""

from pet.brain.events import EventStore, HISTORY_SUMMARY_PREFIX
from pet.brain.llm_types import Completion
from pet.playtogether.session_window import (
    ACTIVE_KEY, PARENT_KEY, SKIP_UNDER_S, SessionFinisher, enter_session,
    recover_on_startup, session_transcript, summary_messages,
)
from pet.playtogether.session import PlaytogetherSession


class FakeGateway:
    def __init__(self, content="陪主人挖了一会儿矿，砍掉一片树。", raises=None):
        self.content = content
        self.raises = raises
        self.calls: list = []

    def complete(self, messages, max_tokens=4000, **kwargs):
        self.calls.append(messages)
        if self.raises:
            raise self.raises
        return Completion(content=self.content)


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def setup(tmp_path, content=None, raises=None, skip_under_s=SKIP_UNDER_S):
    store = EventStore(str(tmp_path / "pet.db"))
    desktop_id = store.current_session_id()
    gateway = FakeGateway(content or "摘要正文", raises)
    clock = Clock()
    background: list = []

    finisher = SessionFinisher(
        store=store, gateway=gateway,
        run_in_background=lambda fn: background.append(fn),
        clock=clock, skip_under_s=skip_under_s)

    from pet.playtogether.session_window import enter_session

    playtogether_id = enter_session(store)
    finisher.mark_started(playtogether_id)
    return store, desktop_id, playtogether_id, gateway, clock, background, finisher


class TestSummaryWriteback:
    def test_long_session_writes_summary_to_desktop(self, tmp_path):
        store, desktop_id, playtogether_id, gateway, clock, background, finisher = setup(tmp_path)
        store.append("user_msg", {"text": "去挖点矿"})
        store.append("assistant_turn", {"v": 1, "summary": "去挖矿"})
        clock.now += SKIP_UNDER_S + 1
        finisher.finish("user")
        assert background, "摘要应派到后台"
        background[0]()
        summaries = [e for e in store.load(session_id=desktop_id) if e.type == "summary"]
        assert len(summaries) == 1
        assert summaries[0].payload["text"] == HISTORY_SUMMARY_PREFIX + "摘要正文"

    def test_short_session_skips_summary(self, tmp_path):
        store, _desktop, _game, _gateway, clock, background, finisher = setup(tmp_path)
        store.append("user_msg", {"text": "刚进来"})
        clock.now += SKIP_UNDER_S - 1
        finisher.finish("user")
        assert background == []

    def test_finish_returns_immediately(self, tmp_path):
        store, _desktop, _game, gateway, clock, background, finisher = setup(tmp_path)
        store.append("user_msg", {"text": "去挖矿"})
        clock.now += SKIP_UNDER_S + 1
        finisher.finish("user")
        assert gateway.calls == []
        background[0]()
        assert len(gateway.calls) == 1

    def test_gateway_failure_does_not_raise(self, tmp_path):
        store, desktop_id, _game, _gateway, clock, background, finisher = setup(
            tmp_path, raises=RuntimeError("端点不可用"))
        store.append("user_msg", {"text": "去挖矿"})
        clock.now += SKIP_UNDER_S + 1
        finisher.finish("user")
        background[0]()
        assert [e for e in store.load(session_id=desktop_id) if e.type == "summary"] == []

    def test_empty_summary_not_written(self, tmp_path):
        store, desktop_id, _game, _gateway, clock, background, finisher = setup(
            tmp_path, content="  ")
        store.append("user_msg", {"text": "去挖矿"})
        clock.now += SKIP_UNDER_S + 1
        finisher.finish("user")
        background[0]()
        assert [e for e in store.load(session_id=desktop_id) if e.type == "summary"] == []


def test_summary_only_covers_this_round(tmp_path):
    """持久化游戏会话后，上一局的记录不混进本局摘要。"""
    store = EventStore(str(tmp_path / "pet.db"))
    store.current_session_id()
    game_id = enter_session(store)
    store.append("summary", {"text": "上一局的摘要"}, session_id=game_id)
    store.append("user_msg", {"text": "上一局的对话"}, session_id=game_id)

    gateway = FakeGateway(content="本局摘要")
    clock = Clock()
    finisher = SessionFinisher(store=store, gateway=gateway,
                               run_in_background=lambda fn: fn(), clock=clock)
    finisher.mark_started(game_id)
    store.append("user_msg", {"text": "这一局的对话"}, session_id=game_id)
    clock.now += SKIP_UNDER_S + 1

    finisher.finish("user")

    transcript = gateway.calls[0][1]["content"]
    assert "这一局的对话" in transcript
    assert "上一局" not in transcript


def test_interrupted_round_merges_into_next_game(tmp_path):
    """上一局没正常收场时，下一局沿用它的起点，两局并进同一条摘要。"""
    from pet.playtogether.session_window import ROUND_KEY

    store = EventStore(str(tmp_path / "pet.db"))
    desktop_id = store.current_session_id()
    game_id = enter_session(store)
    first = SessionFinisher(store=store, gateway=FakeGateway(content="中断局"),
                            run_in_background=lambda fn: fn(), clock=Clock())
    first.mark_started(game_id)
    store.append("user_msg", {"text": "中断局的对话"}, session_id=game_id)

    # 进程崩溃：不调用 finish，下次启动只把当前会话切回桌面
    recover_on_startup(store)
    enter_session(store)
    clock = Clock()
    gateway = FakeGateway(content="合并摘要")
    second = SessionFinisher(store=store, gateway=gateway,
                             run_in_background=lambda fn: fn(), clock=clock)
    second.mark_started(game_id)
    store.append("user_msg", {"text": "下一局的对话"}, session_id=game_id)
    clock.now += SKIP_UNDER_S + 1
    second.finish("user")

    transcript = gateway.calls[0][1]["content"]
    assert "中断局的对话" in transcript
    assert "下一局的对话" in transcript
    assert not store.meta_get(ROUND_KEY)
    summaries = [e for e in store.load(session_id=desktop_id) if e.type == "summary"]
    assert len(summaries) == 1


class TestFinishSequence:
    def test_finish_switches_back_to_desktop(self, tmp_path):
        store, desktop_id, _game, _gateway, clock, _background, finisher = setup(tmp_path)
        clock.now += SKIP_UNDER_S + 1
        finisher.finish("user")
        assert store.current_session_id() == desktop_id
        assert not store.meta_get(ACTIVE_KEY)

    def test_parent_key_kept_for_next_time(self, tmp_path):
        store, desktop_id, _game, _gateway, clock, _background, finisher = setup(tmp_path)
        clock.now += SKIP_UNDER_S + 1
        finisher.finish("user")
        assert store.meta_get(PARENT_KEY) == desktop_id

    def test_second_finish_is_noop(self, tmp_path):
        store, _desktop, _game, _gateway, clock, background, finisher = setup(tmp_path)
        store.append("user_msg", {"text": "去挖矿"})
        clock.now += SKIP_UNDER_S + 1
        finisher.finish("user")
        finisher.finish("user")
        assert len(background) == 1


class TestSessionTranscript:
    def test_transcript_covers_all_event_kinds(self, tmp_path):
        store = EventStore(str(tmp_path / "pet.db"))
        store.append("user_msg", {"text": "去挖矿"})
        store.append("assistant_turn", {"v": 1, "summary": "出发了"})
        store.append("system_note", {"text": "捡到木头", "kind": "inventory"})
        store.append("tool_call", {"name": "minecraft__goto", "tool_call_id": "c1"}, group_id="g1")
        store.append("tool_result", {"brief": "到了", "tool_call_id": "c1"}, group_id="g1")
        text = session_transcript(store.load())
        assert "[user] 去挖矿" in text
        assert "[assistant] 出发了" in text
        assert "[tool] minecraft__goto → 到了" in text

    def test_tool_result_truncated(self, tmp_path):
        store = EventStore(str(tmp_path / "pet.db"))
        store.append("tool_result", {"brief": "x" * 5000}, group_id="g1")
        text = session_transcript(store.load())
        assert len(text) < 3000

    def test_summary_messages_have_system_and_user(self):
        messages = summary_messages("记录正文")
        assert messages[0]["role"] == "system"
        assert messages[1]["role"] == "user"
        assert messages[1]["content"] == "记录正文"


class TestSessionEndIntegration:
    def test_end_invokes_finisher_once(self, tmp_path):
        reasons = []
        session = PlaytogetherSession(finish=lambda reason: reasons.append(reason))
        session.start()
        session.push("end", "")
        session.pump()
        assert session.has_active_session() is False
        assert reasons == ["user"]

