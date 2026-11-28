"""Qt 边界：注入的定时器把 pump 派发到主线程，shutdown 收干净。"""

import ast
from pathlib import Path

from pet.playtogether.host import GameSessionHost
from pet.playtogether.session import GameSession


class _FakeSignal:
    def __init__(self):
        self._slots = []

    def connect(self, callable_):
        self._slots.append(callable_)

    def emit(self):
        for callable_ in list(self._slots):
            callable_()


class _FakeTimer:
    """记录配置，不真跑事件循环。"""

    def __init__(self, owner):
        self.owner = owner
        self.started = False
        self.stopped = False
        self.deleted = False
        self.interval_ms = 0
        self.single_shot = False
        self._slots = []

    @property
    def timeout(self):
        return self

    def connect(self, callable_):
        self._slots.append(callable_)

    def setSingleShot(self, value):
        self.single_shot = bool(value)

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


class _TimerFactory:
    """`qt.QTimer` 的替身：可调用创建定时器，也带静态 `singleShot`。"""

    def __init__(self, owner):
        self.owner = owner

    def __call__(self):
        timer = _FakeTimer(self.owner)
        self.owner.timers.append(timer)
        return timer

    def singleShot(self, ms, callable_):
        self.owner.single_shots.append((ms, callable_))


class RecordingQt:
    """假 Qt 门面：`QTimer` 可调用、有 `singleShot`，并暴露 `Signal`。"""

    def __init__(self):
        self.single_shots: list = []
        self.timers: list[_FakeTimer] = []
        self.QTimer = _TimerFactory(self)

    def Signal(self):
        return _FakeSignal()


def make_host():
    qt = RecordingQt()
    host = GameSessionHost(qt=qt, session_factory=GameSession)
    return host, qt


class TestDispatch:
    def test_dispatch_queues_through_single_shot(self):
        host, qt = make_host()
        called = []
        host.dispatch(lambda: called.append(True))
        assert called == []
        assert qt.single_shots and qt.single_shots[0][0] == 0
        qt.single_shots[0][1]()
        assert called == [True]


class TestSchedule:
    def test_schedule_starts_single_shot_timer(self):
        host, qt = make_host()
        fired = []
        host.schedule(1.5, lambda: fired.append(True))
        timer = qt.timers[-1]
        assert timer.started and timer.single_shot
        assert timer.interval_ms == 1500
        timer.fire()
        assert fired == [True]

    def test_fired_timer_is_released(self):
        host, qt = make_host()
        host.schedule(1.0, lambda: None)
        timer = qt.timers[-1]
        timer.fire()
        assert timer.deleted is True
        assert host._timers == []


class TestTicking:
    def test_tick_pumps_and_emits(self):
        host, qt = make_host()
        emitted = []
        host.state_changed.connect(lambda: emitted.append(True))
        host.start_ticking(0.05)
        timer = qt.timers[-1]
        assert timer.interval_ms == 50
        timer.fire()
        assert emitted == [True]

    def test_shutdown_stops_ticker_and_timers(self):
        host, qt = make_host()
        host.start_ticking(1.0)
        ticker = qt.timers[-1]
        host.schedule(2.0, lambda: None)
        pending = qt.timers[-1]
        host.shutdown()
        assert ticker.stopped and pending.stopped
        assert host.session.has_active_session() is False


class TestQtBoundary:
    def test_host_does_not_import_qt_at_module_level(self):
        source = Path(__file__).resolve().parent.parent / "pet" / "playtogether" / "host.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        names = []
        for node in tree.body:
            if isinstance(node, ast.Import):
                names.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                names.append(node.module or "")
        assert not any(name.startswith("PySide6") for name in names)
