"""Qt 边界：注入的定时器把 pump 派发到主线程，shutdown 收干净。"""

import ast
import threading
from pathlib import Path

from pet.playtogether.qt_host import PlaytogetherSessionHost
from pet.playtogether.session import PlaytogetherSession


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
    """假 Qt 门面：`QTimer` 可调用，带静态 `singleShot`。"""

    def __init__(self):
        self.single_shots: list = []
        self.timers: list[_FakeTimer] = []
        self.QTimer = _TimerFactory(self)


def make_host():
    qt = RecordingQt()
    host = PlaytogetherSessionHost(qt=qt, session_factory=PlaytogetherSession)
    return host, qt


class TestThreadAffinity:
    """定时器只能在主线程创建：工作线程调用要排到主线程，否则永远不触发。"""

    def test_start_from_worker_thread_defers_ticker(self):
        host, qt = make_host()
        thread = threading.Thread(target=host.session.start)
        thread.start()
        thread.join()
        assert len([t for t in qt.timers if t.started]) == 1   # 只有排空定时器
        host._drain_pending()
        assert len([t for t in qt.timers if t.started]) == 2

    def test_schedule_from_worker_thread_defers(self):
        host, qt = make_host()
        thread = threading.Thread(target=lambda: host.schedule(0.0, lambda: None))
        thread.start()
        thread.join()
        assert len(qt.timers) == 1
        host._drain_pending()
        assert len(qt.timers) == 2


class TestDispatch:
    def test_dispatch_runs_on_drain(self):
        host, qt = make_host()
        called = []
        host.dispatch(lambda: called.append(True))
        assert called == []
        host._drain_pending()
        assert called == [True]

    def test_dispatch_from_other_thread_is_not_lost(self):
        host, qt = make_host()
        called = []
        thread = threading.Thread(target=lambda: host.dispatch(lambda: called.append(True)))
        thread.start()
        thread.join()
        assert called == []
        host._drain_pending()
        assert called == [True]

    def test_drain_keeps_going_after_a_failure(self):
        host, qt = make_host()
        called = []

        def boom():
            raise RuntimeError("boom")

        host.dispatch(boom)
        host.dispatch(lambda: called.append(True))
        host._drain_pending()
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
    def test_ticker_follows_session_lifecycle(self):
        host, qt = make_host()
        assert host._ticker is None
        host.session.start()
        ticker = qt.timers[-1]
        assert ticker.started is True
        host.session.end(reason="user")
        assert ticker.stopped is True
        assert host._ticker is None

    def test_tick_pumps(self):
        host, qt = make_host()
        pumped = []
        host.session.pump = lambda: pumped.append(True)
        host.session._adapter = None
        host.session.start()
        qt.timers[-1].fire()
        assert pumped == [True]

    def test_tick_ends_session_when_bridge_died(self):
        host, qt = make_host()
        host.session._process = type("P", (), {"is_alive": lambda self: False})()
        host.session.start()
        ended = []
        host.session.end = lambda reason="": ended.append(reason)
        qt.timers[-1].fire()
        assert ended == ["bridge_gone"]

    def test_shutdown_stops_ticker_and_timers(self):
        host, qt = make_host()
        host.session.start()
        ticker = qt.timers[-1]
        host.schedule(2.0, lambda: None)
        pending = qt.timers[-1]
        host.shutdown()
        assert ticker.stopped and pending.stopped
        assert host.session.has_active_session() is False


class TestQtBoundary:
    def test_host_does_not_import_qt_at_module_level(self):
        source = Path(__file__).resolve().parent.parent / "pet" / "playtogether" / "qt_host.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        names = []
        for node in tree.body:
            if isinstance(node, ast.Import):
                names.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                names.append(node.module or "")
        assert not any(name.startswith("PySide6") for name in names)
