"""Qt 边界：定时器、线程派发与会话持有。`QTimer` 由 `pet/app.py` 注入，顶层不导入 Qt。"""

import logging
import threading

logger = logging.getLogger(__name__)

# 会话存活期间定时推进的基础间隔；实际间隔由会话按该游戏节奏给出
BASE_INTERVAL_S = 20.0

# 跨线程派发的排空间隔：事件在 WS 读线程产生，QTimer 只能在主线程建
DRAIN_INTERVAL_MS = 30


class PlaytogetherSessionHost:
    """持有会话并保证 `pump()` 只在主线程发生。"""

    def __init__(self, qt, session_factory, parent=None):
        self._qt = qt
        self._timers: list = []
        self._ticker = None
        self._pending: list = []
        self._pending_lock = threading.Lock()
        self._parent = parent
        self._session = session_factory(dispatch=self.dispatch, schedule=self.schedule)
        self._session.sync_ticker = self.sync_ticker
        self._drain = self._qt.QTimer()
        self._drain.setInterval(DRAIN_INTERVAL_MS)
        self._drain.timeout.connect(self._drain_pending)
        self._drain.start()

    @property
    def session(self):
        return self._session

    def dispatch(self, callable_) -> None:
        """把回调排到主线程执行，不阻塞调用方线程；可从任意线程调用。"""
        with self._pending_lock:
            self._pending.append(callable_)

    def _drain_pending(self) -> None:
        with self._pending_lock:
            pending, self._pending = self._pending, []
        for callable_ in pending:
            try:
                callable_()
            except Exception as e:
                logger.warning(f"[PlaytogetherHost] dispatched call failed: {e}")

    def _on_main(self) -> bool:
        """当前是否在主线程：`QTimer` 只能在主线程创建，否则永远不触发。"""
        return threading.current_thread() is threading.main_thread()

    def schedule(self, delay_s: float, callable_) -> None:
        """延迟执行一次；持有定时器引用，避免被提前回收。"""
        if not self._on_main():
            self.dispatch(lambda: self.schedule(delay_s, callable_))
            return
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

    def sync_ticker(self) -> None:
        """按会话是否在运行启停推进定时器；会话的开始与结束都经这里。"""
        if not self._on_main():
            self.dispatch(self.sync_ticker)
            return
        if self._session.has_active_session():
            self._start_ticking()
        else:
            self.stop_ticking()

    def _start_ticking(self) -> None:
        if self._ticker is not None:
            return
        timer = self._qt.QTimer()
        timer.setInterval(self._interval_ms())
        timer.timeout.connect(self._tick)
        self._ticker = timer
        timer.start()

    def _interval_ms(self) -> int:
        """首次间隔按会话给出的唤醒时刻算，避免固定从基础间隔起步错过更近的待办。"""
        wake = getattr(self._session, "next_wake", None)
        seconds = BASE_INTERVAL_S
        if callable(wake):
            try:
                seconds = float(wake())
            except Exception as e:
                logger.warning(f"[PlaytogetherHost] next_wake failed: {e}")
        return max(1, int(seconds * 1000))

    def stop_ticking(self) -> None:
        if self._ticker is None:
            return
        self._ticker.stop()
        self._ticker.deleteLater()
        self._ticker = None

    def _tick(self) -> None:
        """定时推进点：先查桥进程是否还在，再让会话按节奏推进并重设间隔。"""
        session = self._session
        process = getattr(session, "process", None)
        if session.has_active_session() and process is not None and not process.is_alive():
            session.end(reason="bridge_gone")
            self.sync_ticker()
            return
        client = getattr(session, "client", None)
        if session.has_active_session() and client is not None and getattr(client, "closed", False):
            # 进程还在但 WebSocket 已断：同样当作桥没了
            session.end(reason="bridge_gone")
            self.sync_ticker()
            return
        delay = session.tick()
        if not session.has_active_session():
            self.sync_ticker()
            return
        if self._ticker is not None:
            self._ticker.setInterval(max(1, int((delay or BASE_INTERVAL_S) * 1000)))

    def shutdown(self) -> None:
        """进程退出：跳过摘要，只清理定时器与会话。"""
        self.stop_ticking()
        self._drain.stop()
        self._drain.deleteLater()
        for timer in list(self._timers):
            timer.stop()
            timer.deleteLater()
        self._timers = []
        self._session.shutdown()
