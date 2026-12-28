"""工具上下文 — 暴露宠物能力供工具主动调用。"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from typing import Callable

logger = logging.getLogger(__name__)
_ABANDONED_ASYNC_TTL_S = 3600.0
_ABANDONED_ASYNC_LIMIT = 1024


def _rect_dict(rect) -> dict:
    """QRect 转 {x, y, width, height} 数值字典，工具契约不暴露 Qt 对象。"""
    return {"x": rect.x(), "y": rect.y(),
            "width": rect.width(), "height": rect.height()}


class ToolContext:
    """工具可调用的宠物能力接口（全局单例，启动时 bind）。"""

    def __init__(self):
        self._agent = None
        self._pending_callbacks: list[Callable] = []
        self._model_aside_pending = 0
        self._speech_lock = threading.Lock()
        self._confirm_sink: Callable | None = None
        self._providers: dict[str, Callable] = {}
        self._local = threading.local()
        self._async_lock = threading.Lock()
        self._async_pending: dict[str, dict] = {}
        self._abandoned_async: OrderedDict[str, float] = OrderedDict()

    @property
    def current_call_id(self) -> str:
        """当前工具调用的协议 id；不在工具执行线程内时为空串。"""
        return getattr(self._local, "call_id", "")

    def set_call_id(self, call_id: str) -> None:
        self._local.call_id = call_id

    def set_cancel_check(self, cancel_check: Callable | None) -> None:
        """登记当前工具调用线程的取消判断函数。"""
        self._local.cancel_check = cancel_check

    def set_call_deadline(self, deadline: float | None) -> None:
        """登记当前工具调用线程的方法截止时间。"""
        self._local.deadline = deadline

    def cancelled(self) -> bool:
        """当前工具调用是否已被取消。"""
        check = getattr(self._local, "cancel_check", None)
        if check is None:
            return False
        try:
            return bool(check())
        except Exception:
            return False

    def call_valid(self) -> bool:
        """当前工具调用未取消且未超过方法截止时间。"""
        if self.cancelled():
            return False
        deadline = getattr(self._local, "deadline", None)
        return deadline is None or time.monotonic() < deadline

    def begin_async(self, tool_call_id: str) -> None:
        """登记一次等待最终回执的异步调用。"""
        if not tool_call_id:
            return
        with self._async_lock:
            self._prune_abandoned_locked()
            self._abandoned_async.pop(tool_call_id, None)
            self._async_pending[tool_call_id] = {
                "event": threading.Event(),
                "receipt": None,
            }

    def has_pending_async(self, tool_call_id: str) -> bool:
        """该调用是否仍在等待异步回执。"""
        if not tool_call_id:
            return False
        with self._async_lock:
            return tool_call_id in self._async_pending

    def abandon_async(self, tool_call_id: str) -> None:
        """作废未等待的异步槽，迟到回执只被丢弃。"""
        if not tool_call_id:
            return
        with self._async_lock:
            if self._async_pending.pop(tool_call_id, None) is not None:
                self._remember_abandoned_locked(tool_call_id)

    def _remember_abandoned_locked(self, tool_call_id: str) -> None:
        self._abandoned_async.pop(tool_call_id, None)
        self._abandoned_async[tool_call_id] = (
            time.monotonic() + _ABANDONED_ASYNC_TTL_S)
        self._prune_abandoned_locked()

    def _prune_abandoned_locked(self) -> None:
        now = time.monotonic()
        while self._abandoned_async:
            _, expires = next(iter(self._abandoned_async.items()))
            if expires > now and len(self._abandoned_async) <= _ABANDONED_ASYNC_LIMIT:
                break
            self._abandoned_async.popitem(last=False)

    def _abandon_slot_locked(self, tool_call_id: str, slot: dict) -> None:
        if self._async_pending.get(tool_call_id) is slot:
            self._async_pending.pop(tool_call_id, None)
            self._remember_abandoned_locked(tool_call_id)

    def wait_async(self, tool_call_id: str, timeout: float | None = None,
                   cancel_check: Callable | None = None) -> dict | None:
        """等待异步调用的最终回执；超时或被取消返回 None，迟到回执不再写事件。"""
        with self._async_lock:
            slot = self._async_pending.get(tool_call_id)
        if slot is None:
            return None
        deadline = None if timeout is None else time.monotonic() + max(0.0, float(timeout))

        def invalid() -> bool:
            if cancel_check is not None:
                try:
                    if cancel_check():
                        return True
                except Exception:
                    pass
            return deadline is not None and time.monotonic() >= deadline

        try:
            while True:
                if invalid():
                    with self._async_lock:
                        self._abandon_slot_locked(tool_call_id, slot)
                    return None
                if slot["event"].is_set():
                    if invalid():
                        with self._async_lock:
                            self._abandon_slot_locked(tool_call_id, slot)
                        return None
                    with self._async_lock:
                        if self._async_pending.get(tool_call_id) is slot:
                            self._async_pending.pop(tool_call_id, None)
                        return slot["receipt"]
                wait = 0.05
                if deadline is not None:
                    wait = min(wait, max(0.0, deadline - time.monotonic()))
                slot["event"].wait(wait)
        except BaseException:
            with self._async_lock:
                self._abandon_slot_locked(tool_call_id, slot)
            raise

    def complete_async(self, tool_call_id: str, brief: str, ok: bool = True,
                       *, output: dict | None = None):
        """异步工具完成回执：有等待者时交出最终输出；已放弃的迟到回执只丢弃，否则落成 `tool_result` 事件。"""
        with self._async_lock:
            self._prune_abandoned_locked()
            if tool_call_id in self._abandoned_async:
                self._abandoned_async.pop(tool_call_id, None)
                return None
            slot = self._async_pending.get(tool_call_id)
            if slot is not None:
                if slot["receipt"] is None:
                    slot["receipt"] = {"ok": bool(ok), "brief": brief, "output": output}
                    slot["event"].set()
                return None
        if not self._check_agent():
            return None
        if not tool_call_id:
            logger.warning("[ToolContext] 完成回执缺少 tool_call_id，未落库")
            return None
        store = getattr(self._agent.behavior, "events", None)
        if store is None or not store.available:
            logger.warning("[ToolContext] 事件日志不可用，完成回执未落库")
            return None
        try:
            return store.append(
                "tool_result",
                {"ok": bool(ok), "brief": brief, "final": True},
                refs={"tool_call_id": tool_call_id})
        except Exception:
            logger.exception("[ToolContext] complete_async failed")
            return None

    def bind(self, agent):
        self._agent = agent
        logger.info("[ToolContext] Bound to agent")
        for cb in self._pending_callbacks:
            try:
                cb()
            except Exception:
                logger.exception("[ToolContext] post-bind callback error")
        self._pending_callbacks.clear()

    def register_provider(self, name: str, getter: Callable):
        """登记按名字取值的外部能力，同名后登记的生效；工具 handler 按名字取用。"""
        self._providers[name] = getter

    def provider(self, name: str):
        """取一个已登记的能力；未登记或取值失败返回 None。"""
        getter = self._providers.get(name)
        if getter is None:
            return None
        try:
            return getter()
        except Exception:
            logger.exception(f"[ToolContext] provider {name} failed")
            return None

    def _check_agent(self):
        if not self._agent:
            logger.warning("[ToolContext] No agent bound, skipped")
            return False
        return True

    def speech(self, text: str, duration: int = 5000):
        """工具播出台词，可从任意线程调用；工具线程没有调用令牌，可能播出旧台词。"""
        if not self._check_agent():
            return
        self._agent.speak_requested.emit(text, duration)
        # 写入对话历史（含 tool_call 自带 aside），失败不影响播出
        store = getattr(self._agent, "conversation_store", None)
        if store is not None:
            try:
                store.add("pet", text)
            except Exception:
                pass

    def speech_random(self, texts: list[str], duration: int = 3000):
        """随机选择一条台词发射；模型已在 tool_call 里带 aside 时跳过。"""
        if self.is_model_aside_pending():
            return
        import random
        self.speech(random.choice(texts), duration)

    def push_model_aside_pending(self):
        """计数 +1：标记当前工具调用已播出模型 aside，供兜底台词抑制。"""
        with self._speech_lock:
            self._model_aside_pending += 1

    def pop_model_aside_pending(self):
        """计数 -1：与 push 配对，工具执行结束后调用。"""
        with self._speech_lock:
            if self._model_aside_pending > 0:
                self._model_aside_pending -= 1

    def is_model_aside_pending(self) -> bool:
        return self._model_aside_pending > 0

    def action(self, name: str, args: tuple = (), kwargs: dict = None):
        if self._check_agent():
            self._agent.action_requested.emit(name, args, kwargs or {})

    def play_action_frame(self, action_name: str, index: int = 0):
        """切到动作的第 index 帧。"""
        if not action_name or not self._check_agent():
            return
        try:
            index = int(index)
        except (TypeError, ValueError):
            logger.warning(f"[ToolContext] 帧序不是整数: {action_name} {index!r}")
            return
        self._agent.tool_frame_requested.emit(action_name, index)

    def add_context(self, text: str):
        if self._check_agent():
            self._agent.behavior.add_context(role="system", content=text)

    def has_vision(self) -> bool:
        """当前模型是否具备视觉能力；未绑定或视觉关闭时为 False。"""
        if not self._agent:
            return False
        return bool(self._agent.behavior.has_vision)

    def is_idle(self) -> bool:
        """桌宠是否空闲；未绑定时按忙碌处理。"""
        if not self._check_agent():
            return False
        state = getattr(self._agent.state_machine, "state", None)
        return getattr(state, "name", "") == "IDLE"

    def pet_status(self) -> dict:
        """恋恋状态快照；未绑定或采集失败时返回空字典。"""
        if not self._check_agent():
            return {}
        try:
            return self._agent.status_snapshot()
        except Exception:
            logger.exception("[ToolContext] status snapshot failed")
            return {}

    def note_event(self, kind: str, text: str = ""):
        """工具侧上报事件，进入桌宠的「最近发生了什么」；同类型只保留最近一次。"""
        if self._check_agent():
            self._agent.note_event(kind, text)

    def request_interact(self, hint: str, delay_ms: int = 100,
                         cooldown_ms: int = 15000,
                         thinking: bool | None = None,
                         enable_tools: bool | None = None):
        """请求一次即时交互，经信号转回主线程执行；thinking 与 enable_tools 为 None 时沿用默认。"""
        if self._check_agent():
            self._agent.tool_interact_requested.emit({
                "hint": hint,
                "delay_ms": delay_ms,
                "cooldown_ms": cooldown_ms,
                "thinking": thinking,
                "enable_tools": enable_tools,
            })

    def notify(self, title: str, message: str, duration: int = 5000):
        if self._check_agent():
            self._agent.notify_requested.emit(title, message, duration)

    def game_board(self, game_name: str, payload: dict):
        """通知 UI 渲染游戏棋盘（Qt 队列连接，跨线程安全）。"""
        if self._check_agent():
            self._agent.game_board_requested.emit(game_name, payload)

    def hide_game_board(self, game_name: str):
        """通知 UI 隐藏游戏棋盘面板。"""
        if self._check_agent():
            self._agent.game_board_requested.emit(game_name, {"action": "close"})

    def pet_geometry(self) -> dict:
        """返回桌宠窗口几何 {visible, rect, available}，未绑定或采集失败时返回空字典。"""
        if not self._check_agent():
            return {}
        try:
            window = self._agent.pet_window
            if window is None:
                return {}
            screen = window.screen()
            available = screen.availableGeometry() if screen is not None else None
            return {"visible": window.isVisible(),
                    "rect": _rect_dict(window.geometry()),
                    "available": _rect_dict(available) if available is not None else None}
        except Exception:
            logger.exception("[ToolContext] pet geometry failed")
            return {}

    def register_tick(self, name: str, callback: Callable[[], None]):
        if self._check_agent():
            self._agent.scheduler.register(name, callback)

    def register_alarm(self, timestamp_ms: int, callback: Callable[[], None],
                       key: str | None = None) -> str | None:
        if self._check_agent():
            return self._agent.scheduler.schedule_at(timestamp_ms, callback, key=key)
        return None

    def unregister_alarm(self, key: str):
        """取消一个已注册的一次性闹钟（幂等）。"""
        if self._check_agent():
            self._agent.scheduler.cancel_alarm_by_key(key)

    def on_bind(self, callback: Callable[[], None]):
        if self._agent is not None:
            callback()
        else:
            self._pending_callbacks.append(callback)

    def set_confirm_sink(self, sink: Callable | None):
        """注册确认接收者；传 None 注销。"""
        self._confirm_sink = sink

    def confirm(self, request: "ConfirmRequest", *,
                valid_check: Callable[[], bool] | None = None,
                deadline: float | None = None) -> bool:
        """转发确认请求并等结果；排队不计入卡片倒计时，超时或失效就把请求撤回来。"""
        sink = self._confirm_sink
        if sink is None:
            logger.warning("[ToolContext] 确认接收者未注册，按拒绝处理")
            return False
        countdown = max(0.0, float(request.timeout_s))
        grace = max(0.0, float(request.queue_grace_s))
        start = time.monotonic()
        shown_deadline = start + countdown + grace
        if deadline is not None:
            shown_deadline = min(shown_deadline, deadline)

        def valid() -> bool:
            if deadline is not None and time.monotonic() >= deadline:
                return False
            if valid_check is None:
                return True
            try:
                return bool(valid_check())
            except Exception:
                return False

        if not valid():
            return False
        self.play_action_frame("waiting", 0)
        try:
            sink(request)
            while not request.shown.wait(0.05):
                if not valid() or time.monotonic() >= shown_deadline:
                    self._withdraw(request)
                    return False
            if not valid():
                self._withdraw(request)
                return False
            result_deadline = time.monotonic() + countdown
            if deadline is not None:
                result_deadline = min(result_deadline, deadline)
            while not request.event.wait(0.05):
                if not valid() or time.monotonic() >= result_deadline:
                    self._withdraw(request)
                    return False
            if not valid():
                return False
            return bool(request.result)
        except Exception:
            logger.exception("[ToolContext] 确认调用异常，按拒绝处理")
            self._withdraw(request)
            return False

    @staticmethod
    def _withdraw(request) -> None:
        """请求已经没人等：通知队列丢掉它。"""
        withdraw = getattr(request, "withdraw", None)
        if withdraw is None:
            return
        try:
            withdraw()
        except Exception:
            logger.warning("[ToolContext] 撤销确认请求失败", exc_info=True)

    def db_path(self) -> str:
        """返回数据库路径，供工具使用。"""
        from pet.db import get_db_path
        return get_db_path()


TOOL_CTX = ToolContext()
