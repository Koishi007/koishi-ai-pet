"""Qt 边界：定时器、线程派发与会话持有。

本模块顶层不导入 Qt：`ARCH005` 的放行名单只有 `pet/ui/`、`pet/app.py` 与 `<game>/panel.py`。
`QObject` / `QTimer` / `Signal` 由 `pet/app.py` 装配时经 `qt` 参数注入。

`pump()` 只在主线程执行这一约束由本模块保证：异步回调经 `dispatch` 排队回主线程，
定时推进经 QTimer。
"""

import logging

logger = logging.getLogger(__name__)


class GameSessionHost:
    """持有会话并保证它的推进只在主线程发生。

    `qt` 需提供 `QObject`、`QTimer` 与 `Signal` 三个名字，由装配入口传入。
    """

    def __init__(self, qt, session_factory, parent=None):
        self._qt = qt
        self._timers: list = []
        self._ticker = None
        self._parent = parent
        self._signal = qt.Signal()
        self._session = session_factory(dispatch=self.dispatch, schedule=self.schedule)

    @property
    def session(self):
        return self._session

    @property
    def state_changed(self):
        """状态变化信号；面板据此刷新。"""
        return self._signal

    def dispatch(self, callable_) -> None:
        """把回调排到主线程执行，不阻塞调用方线程。"""
        self._qt.QTimer.singleShot(0, callable_)

    def schedule(self, delay_s: float, callable_) -> None:
        """延迟执行一次；持有定时器引用，避免被提前回收。"""
        timer = self._qt.QTimer()
        timer.setSingleShot(True)
        timer.setInterval(max(0, int(delay_s * 1000)))
        timer.timeout.connect(callable_)
        timer.timeout.connect(lambda: self._release(timer))
        self._timers.append(timer)
        timer.start()

    def _release(self, timer) -> None:
        self._timers = [item for item in self._timers if item is not timer]
        timer.deleteLater()

    def start_ticking(self, interval_s: float) -> None:
        """按节奏刷新推进点；只调 `pump()`，不往队列推条目。"""
        self.stop_ticking()
        timer = self._qt.QTimer()
        timer.setInterval(max(1, int(interval_s * 1000)))
        timer.timeout.connect(self._tick)
        self._ticker = timer
        timer.start()

    def stop_ticking(self) -> None:
        if self._ticker is None:
            return
        self._ticker.stop()
        self._ticker.deleteLater()
        self._ticker = None

    def _tick(self) -> None:
        """定时推进点：先查桥是否还活着，再推进。"""
        session = self._session
        process = getattr(session, "process", None)
        if session.has_active_session() and process is not None and not process.is_alive():
            session.end(reason="bridge_gone")
        else:
            session.pump()
        self._signal.emit()

    def shutdown(self) -> None:
        """进程退出：跳过摘要，只清理定时器与会话。"""
        self.stop_ticking()
        for timer in list(self._timers):
            timer.stop()
            timer.deleteLater()
        self._timers = []
        self._session.shutdown()
