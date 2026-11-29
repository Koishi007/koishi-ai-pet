"""端到端冒烟：装配接线、起会话、桥事件入队、结束释放。"""

import json

import pytest

from pet.playtogether import get_game_host, get_game_session, reset_game_session
from pet.playtogether.session import GameSession


class FakeWiringAgent:
    """顶替 PetAgent 的最小接口：说话通道、事件日志与 LLM 网关。"""

    class _Mood:
        pass

    def __init__(self, store):
        self.spoken: list = []
        self.emotions: list = []
        self.llm_calls: list = []
        self.behavior = self

        class _Events:
            pass

        self.events = store

        class _Gateway:
            def __init__(self, owner):
                self.owner = owner

            def complete(self, messages, max_tokens=4000, tools=None, **kwargs):
                self.owner.llm_calls.append(messages)

                class _Reply:
                    content = "Summary: 先砍树\nSpeech: 我动手了\nEmotion: happy\n"

                return _Reply()

        self.llm = _Gateway(self)

    def apply_speech_and_emotion(self, speech, speech_parts=None,
                                 speech_streamed=False, emotion=""):
        if speech:
            self.spoken.append(speech)
        if emotion:
            self.emotions.append(emotion)


class FakeQt:
    """假 Qt 门面：QTimer 可调用且有 singleShot，Signal 返回可连接对象。"""

    class _Signal:
        def __init__(self):
            self._slots = []

        def connect(self, callable_):
            self._slots.append(callable_)

        def emit(self):
            for callable_ in list(self._slots):
                callable_()

    class _Timer:
        def __init__(self, owner):
            self.owner = owner
            self.started = False
            self.stopped = False
            self.deleted = False
            self.interval_ms = 0
            self._slots = []

        @property
        def timeout(self):
            return self

        def connect(self, callable_):
            self._slots.append(callable_)

        def setSingleShot(self, value):
            pass

        def setInterval(self, value):
            self.interval_ms = int(value)

        def start(self):
            self.started = True

        def stop(self):
            self.stopped = True

        def deleteLater(self):
            self.deleted = True

        def fire(self):
            for callable_ in list(self._slots):
                callable_()

    def __init__(self):
        self.single_shots = []
        self.timers = []
        self.QTimer = self._factory()

    def _factory(self):
        owner = self

        class _Factory:
            def __call__(inner):
                timer = FakeQt._Timer(owner)
                owner.timers.append(timer)
                return timer

            def singleShot(inner, ms, callable_):
                owner.single_shots.append((ms, callable_))

        return _Factory()

    def Signal(self):
        return FakeQt._Signal()


def drain(qt, limit: int = 20) -> None:
    """跑空排队的 dispatch 回调：每执行一个都可能再排下一个。"""
    for _ in range(limit):
        pending, qt.single_shots = list(qt.single_shots), []
        if not pending:
            return
        for _ms, callable_ in pending:
            callable_()


@pytest.fixture
def wired(tmp_path):
    from pet.brain.events import EventStore
    from pet.playtogether.assembly import install
    from pet.playtogether.host import GameSessionHost

    reset_game_session()
    store = EventStore(str(tmp_path / "pet.db"))
    agent = FakeWiringAgent(store)
    qt = FakeQt()
    host = GameSessionHost(qt=qt, session_factory=GameSession)
    install(agent, host)
    yield agent, host, qt, store
    host.shutdown()
    reset_game_session()


class TestAssembly:
    def test_install_registers_host_and_minecraft_tool(self, wired):
        from pet.tools.registry import TOOL_REGISTRY

        _agent, host, _qt, _store = wired
        assert get_game_host() is host
        tool = TOOL_REGISTRY.get_tool("minecraft")
        assert tool is not None and tool.meta is True
        assert set(tool.methods) >= {"start", "stop"}

    def test_session_binds_speak_channel(self, wired):
        agent, host, _qt, _store = wired
        host.session._speak("你好")
        assert agent.spoken == ["你好"]

    def test_session_binds_emotion_channel(self, wired):
        agent, host, _qt, _store = wired
        host.session._show_emotion("happy")
        assert agent.emotions == ["happy"]

    def test_begin_switches_to_game_session(self, wired):
        _agent, host, _qt, store = wired
        desktop_id = store.current_session_id()
        result = host.wiring.begin()
        assert result["headline"] == ""
        assert result["data"]["session_id"] != desktop_id

    def test_begin_twice_is_rejected(self, wired):
        _agent, host, _qt, _store = wired
        host.wiring.begin()
        second = host.wiring.begin()
        assert second["data"]["code"] == "already_active"

    def test_finish_now_restores_desktop_session(self, wired):
        _agent, host, _qt, store = wired
        desktop_id = store.current_session_id()
        host.wiring.begin()
        host.wiring.finish_now("start_failed")
        assert store.current_session_id() == desktop_id


class TestEndToEnd:
    def test_bridge_event_reaches_model_and_speech(self, wired):
        """桥推事件 → 入队 → 推进 → 调模型 → 台词落地。"""
        agent, host, qt, _store = wired
        session = host.session
        host.wiring.begin()
        host.wiring.mark_started()
        session.start()

        session.on_bridge_event("hurt", {"headline": "被僵尸打了一下", "urgent": True})
        drain(qt)

        assert agent.llm_calls, "应当触发一次模型调用"
        assert agent.spoken == ["我动手了"]
        assert agent.emotions == ["happy"]

    def test_turn_written_to_game_session(self, wired):
        agent, host, qt, store = wired
        session = host.session
        begun = host.wiring.begin()
        game_id = begun["data"]["session_id"]
        host.wiring.mark_started()
        session.start()

        session.on_bridge_event("chat", {"headline": "有人在吗", "urgent": True})
        drain(qt)

        turns = [e for e in store.load(session_id=game_id) if e.type == "assistant_turn"]
        assert turns, "本轮输出应写进游戏会话"

    def test_end_releases_session_state(self, wired):
        _agent, host, _qt, _store = wired
        session = host.session
        host.wiring.begin()
        host.wiring.mark_started()
        session.start()

        session.push("end", "")
        session.pump()

        assert session.has_active_session() is False
        assert session.client is None
        assert session.process is None

    def test_late_speech_after_end_is_dropped(self, wired):
        agent, host, _qt, _store = wired
        session = host.session
        host.wiring.begin()
        session.start()
        session.end(reason="user")
        session.apply_output(
            type("Out", (), {"speech": "结束了才说话", "emotion": None})())
        assert agent.spoken == []


class TestHostTicking:
    def test_tick_ends_session_when_bridge_dies(self, wired):
        _agent, host, qt, _store = wired
        session = host.session
        host.wiring.begin()
        session.start()

        class _DeadProcess:
            @staticmethod
            def is_alive():
                return False

        session._process = _DeadProcess()
        host.start_ticking(0.05)
        qt.timers[-1].fire()
        assert session.has_active_session() is False

    def test_shutdown_releases_timers(self, wired):
        _agent, host, qt, _store = wired
        host.start_ticking(1.0)
        ticker = qt.timers[-1]
        host.shutdown()
        assert ticker.stopped is True
