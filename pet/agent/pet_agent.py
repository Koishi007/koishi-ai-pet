"""PetAgent — 编排 Brain，通过 Signal 驱动 UI。"""

import logging
import threading
import time
import traceback
from datetime import datetime
from PySide6.QtCore import QObject, QThread, QThreadPool, QTimer, Qt, Signal, Slot

from pet.brain.behavior import Behavior
from pet.brain.output import BehaviorOutput, CancelledError
from pet.agent.scheduler import Scheduler
from pet.agent.scheduled_tasks import ScheduledTasks
from pet.agent.state import StateMachine, PetState
from pet.agent.screen_reader import ScreenReader
from pet.brain.memory import get_memory_store
from pet.brain.conversation_store import ConversationStore
from pet.action.registry import default_duration, has_duration
from pet.tools.registry import TOOL_REGISTRY
from pet.game.gamebase import GAME
from pet.playtogether import get_playtogether_session
from pet.playtogether.session_window import recover_on_startup
from pet.playtogether.desktop_yield import session_active as playtogether_active
from pet.pulse.vitals import Vitals
from pet.pulse.mood import Mood

from pet.config import config

logger = logging.getLogger(__name__)

class BrainWorker(QObject):

    finished = Signal(object)
    error    = Signal(str)

    def __init__(self, fn, *args):
        super().__init__()
        self._fn = fn
        self._args = args
        self._name = getattr(fn, "__name__", repr(fn))
        self.call_token = None      # 派发时写入：本次调用的令牌
        self.result_handler = None  # 派发时写入：结果与错误的落地处理器
        self.error_handler = None

    def run(self):
        ts = datetime.now().strftime("%H:%M:%S")
        logger.debug(f"[{ts}] [BrainWorker] run: {self._name}({self._args})")
        try:
            result = self._fn(*self._args)
            logger.debug(f"[{ts}] [BrainWorker] done: {self._name} → {type(result).__name__}")
            self.finished.emit(result)
        except CancelledError:
            logger.info(f"[{ts}] [BrainWorker] cancelled: {self._name}")
        except Exception as e:
            logger.error(f"[{ts}] [BrainWorker] ERROR: {self._name}: {type(e).__name__}: {e}\n"
                         f"{traceback.format_exc()}")
            self.error.emit(str(e))


class PetAgent(QObject):

    action_requested = Signal(str, object, object)
    action_batch_started = Signal()  # 一轮动作即将入队（供「每轮只做一次」的判定重置状态）
    speak_requested  = Signal(str, int)
    emotion_requested = Signal(str, int)
    state_changed    = Signal(str)
    speak_stream_start = Signal(object)
    speak_stream_chunk = Signal(object, str)
    speak_stream_end   = Signal(object, int)
    reasoning_logged   = Signal(str, str, bool)  # (tag, 思考增量, 是否本轮结束)，只给调试面板
    speak_stream_discard = Signal()  # 修复轮前作废已流出的半截台词
    speech_finish_requested = Signal()  # 抢占时收尾：已收到的台词继续播完
    llm_loading        = Signal(bool)  # True=开始等待, False=结束
    notify_requested   = Signal(str, str, int)  # title, message, duration_ms
    game_board_requested = Signal(str, object)  # (game_name, board_payload)
    tool_interact_requested = Signal(dict)  # 工具线程请求的即时交互（kwargs），转回主线程执行
    tool_frame_requested = Signal(str, int)  # 工具线程请求切动作帧（动作名, 帧序），转回主线程执行
    confirm_requested = Signal(object)  # 需要展示的确认请求（ConfirmRequest），同一时刻只有一条
    confirm_cleared   = Signal(object)  # 队列清空或请求被撤销，参数是卡片上那条（可能为 None）

    def __init__(self, parent=None):
        super().__init__(parent)
        self._recent_events: list[tuple[str, float, str]] = []  # 供上下文注入的最近事件（wall-clock 时间戳）
        self._once_events: list[tuple[str, float, str]] = []  # 只注入一轮的事件（如钓鱼收获），被消费后即消失
        self._brain_busy_since: float | None = None  # 进入脑线程占用状态（autonomous/interacting）的时刻（monotonic）
        self._llm_loading: bool = False  # LLM 交互进行中（与 llm_loading 信号同源，供内部查询）
        self._brain_progress_ts: float | None = None  # 最近一次管线进展的时刻（monotonic）
        self.memory_store = get_memory_store()
        self.conversation_store = ConversationStore()
        self.screen_reader = ScreenReader()
        self.screen_reader.enable()
        self.vitals = Vitals(parent=self)
        self.mood = Mood(parent=self)
        self._dock_side = ""
        self._food_tool_was_enabled = False
        self.behavior = Behavior(memory_store=self.memory_store, screen_reader=self.screen_reader, vitals=self.vitals, mood=self.mood, recent_events_fn=self.recent_events, once_events_fn=self.take_once_events, progress_fn=self.note_brain_progress, dock_side_fn=lambda: self._dock_side, repair_fn=self._discard_stream_for_repair, reasoning_fn=self._emit_reasoning)
        self.scheduler = Scheduler(self)
        self.state_machine = StateMachine(parent=self)
        self.state_machine.state_changed.connect(self.state_changed)
        self._pet_window = None
        self.voice_session = None  # pet/app.py 装配时注入

        self._tasks = ScheduledTasks(self)
        self._tasks.register_all(self.scheduler)

        self._thread: QThread | None = None
        self._worker: BrainWorker | None = None
        self._retired: list[tuple[QThread, BrainWorker]] = []  # 被抢占且仍在运行的旧脑线程
        self._call_token: object | None = None  # 当前调用的令牌；派发时新建，中断或被顶替即失效
        self._last_interact_ms: dict[str, int] = {}
        self._confirm_queue: list = []  # 待展示的确认请求，按到达顺序排队
        self._confirm_current = None  # 已经交给卡片、正在展示的请求
        self._confirm_lock = threading.Lock()  # 工具线程入队与主线程推进共用一把锁
        self.state_machine.state_changed.connect(self._on_state_changed)
        self.tool_interact_requested.connect(self._trigger_tool_interact)
        self.tool_frame_requested.connect(self._on_tool_frame)

    _RECENT_EVENT_MAX = 16
    _ONCE_EVENT_MAX = 16  # 一次性事件积压上限（正常会在下一轮被消费掉，纯防御）

    def note_event(self, kind: str, text: str = ""):
        """记录一次事件，供上下文「最近发生了什么」注入。

        kind: 事件类型，展示层按它去重（同类型只留最近一次）；
        text: 展示文案，留空则由 ContextBuilder 查内置文案表。
        """
        self._recent_events.append((kind, time.time(), text))
        if len(self._recent_events) > self._RECENT_EVENT_MAX:
            del self._recent_events[: len(self._recent_events) - self._RECENT_EVENT_MAX]

    def recent_events(self) -> list[tuple[str, float, str]]:
        """返回最近事件快照（脑线程构造上下文时读取）。"""
        return list(self._recent_events)

    def note_once_event(self, kind: str, text: str = ""):
        """记录一个只注入一轮的事件，被上下文消费一次后即消失。

        text 留空则由 ContextBuilder 查内置文案表。
        """
        self._once_events.append((kind, time.time(), text))
        if len(self._once_events) > self._ONCE_EVENT_MAX:
            del self._once_events[: len(self._once_events) - self._ONCE_EVENT_MAX]

    def take_once_events(self) -> list[tuple[str, float, str]]:
        """取走全部待注入的一次性事件并清空（每轮构造上下文时调用一次）。"""
        events, self._once_events = self._once_events, []
        return events

    def note_head_pat(self):
        """记录一次用户摸头（单击宠物），供上下文注入。"""
        self.note_event("head_pat")

    def set_pet_window(self, window):
        self._pet_window = window
        self._dock_side = window.dock_side
        window.dock_changed.connect(self._on_dock_changed)
        self._sync_food_tool()

    @property
    def pet_window(self):
        """桌宠窗口，装配前为 None。"""
        return self._pet_window

    @property
    def dock_side(self) -> str:
        return self._dock_side

    def status_snapshot(self) -> dict:
        """恋恋状态快照：状态机、当前动作、贴边、生理、心理与记忆条数。

        只读，可从工具线程调用；窗口尚未装配或读取失败时动作按空处理。
        """
        state = self.state_machine.state
        action = ""
        window = self._pet_window
        if window is not None:
            try:
                action = window.action_queue.current_action_name() or ""
            except Exception:
                action = ""
        return {
            "state": state.value,
            "state_seconds": max(0, int(time.monotonic() - self.state_machine.state_since)),
            "action": action,
            "dock": self._dock_side,
            "vitals": self.vitals.numeric_summary(),
            "mood": self.mood.numeric_summary(),
            "memories": self._memory_total(),
        }

    def _memory_total(self) -> int:
        """长期记忆条数；查询失败按 0 处理。"""
        try:
            return int(self.memory_store.list_memories(page_size=1)[1])
        except Exception:
            logger.exception("[PetAgent] memory count failed")
            return 0

    def _on_dock_changed(self, side):
        """贴边状态变化：同步提示词状态、禁用觅食工具，并中断在途调用"""
        side = side or ""
        if side == self._dock_side:
            return
        self._dock_side = side
        if playtogether_active():
            self._sync_food_tool()
            return
        self._sync_food_tool()
        self.note_event("dock" if side else "undock")
        if self.can_interrupt():
            self.interrupt_current_call(reason="dock state change")

    def _sync_food_tool(self):
        if TOOL_REGISTRY.get_tool("food") is None:
            return
        if self._dock_side:
            if TOOL_REGISTRY.is_enabled("food"):
                self._food_tool_was_enabled = True
                TOOL_REGISTRY.set_enabled("food", False)
        elif self._food_tool_was_enabled:
            TOOL_REGISTRY.set_enabled("food", True)
            self._food_tool_was_enabled = False

    def start(self):
        self._recover_playtogether_session()
        self.scheduler.init(
            auto_fast=config.SCHEDULER_AUTO_START_FAST,
            auto_mid=config.SCHEDULER_AUTO_START_MID,
            auto_slow=config.SCHEDULER_AUTO_START_SLOW,
        )
        if config.SCHEDULER_AUTO_START_MID:
            self.trigger_once(5000)

    def _recover_playtogether_session(self):
        """上次未正常收场时切回桌面会话，避免从游戏会话重建上下文。"""
        store = self.behavior.events
        if store is None or not store.available:
            return
        try:
            recover_on_startup(store)
        except Exception as e:
            logger.warning(f"[PetAgent] playtogether session recover failed: {e}")

    def trigger_once(self, delay_ms: int = 2000, stream: bool = True,
                      screenshot: bool = True):
        logger.info(f"[PetAgent] trigger_once in {delay_ms}ms (stream={stream}, screenshot={screenshot})")

        def _execute():
            if playtogether_active():
                logger.info("[PetAgent] trigger_once skipped (playtogether session active)")
                return
            if not self.state_machine.try_transition(PetState.AUTONOMOUS):
                logger.info(f"[PetAgent] trigger_once skipped (state={self.state_machine.state.value})")
                return

            pet_x, pet_y = (self._pet_window.x(), self._pet_window.y()) if self._pet_window else (0, 0)
            snap = self.window_snapshot()

            if stream:
                self._async_brain(self._autonomous_pipeline, pet_x, pet_y, snap)
            else:
                def _non_stream(token, px, py, snap):
                    wctx = self._window_context(px, py, snap)
                    return self.behavior.autonomous_decide(wctx or "", screenshot=screenshot)
                self._async_brain(_non_stream, pet_x, pet_y, snap)

        QTimer.singleShot(delay_ms, _execute)

    def stop(self):
        self.scheduler.stop()
        self.screen_reader.disable()
        # 进程退出不等摘要：只作废在飞调用与停用会话
        try:
            get_playtogether_session().shutdown()
        except Exception as e:
            logger.warning(f"[PetAgent] playtogether shutdown failed: {e}")
        # 唤醒等待中的游戏会话，避免脑线程卡在等待用户落子导致退出挂起
        try:
            GAME.cancel_all()
        except Exception as e:
            logger.warning(f"[PetAgent] game cancel failed: {e}")
        try:
            if self._thread and self._thread.isRunning():
                self._call_token = None  # 令牌失效，令管线在下一个轮询点退出
                self._thread.quit()
                self._thread.wait(3000)
                if self._thread.isRunning():
                    # 不强等（阻塞期由各超时上界决定），退役持有引用，退出守卫兜底
                    logger.warning("[PetAgent] brain thread still running after cancel, retiring it")
                    self._retire(self._thread, self._worker)
                    self._thread = None
                    self._worker = None
        except RuntimeError:
            pass
        if hasattr(self, 'memory_store'):
            self.memory_store.close()
        if hasattr(self, 'vitals'):
            self.vitals.close()
        if hasattr(self, 'mood'):
            self.mood.close()
        if hasattr(self, 'conversation_store'):
            self.conversation_store.close()
        if hasattr(self, 'behavior'):
            try:
                self.behavior.close_events()
            except Exception:
                logger.warning("[PetAgent] close event store failed")
            try:
                self.behavior.close_llm()
            except Exception:
                logger.warning("[PetAgent] close llm client failed")
        logger.info("[PetAgent] stopped")

    def trigger(self, intent: str, **kwargs):
        handlers = {
            "chat":     self._trigger_chat,
            "analyze":  self._trigger_analyze,
            "interact": self._trigger_interact,
        }
        handler = handlers.get(intent)
        if handler:
            handler(**kwargs)

    def _emit_action(self, name: str, args, kwargs):
        kw = dict(kwargs) if kwargs else {}
        arg_list = list(args or ())
        if has_duration(name):
            if arg_list and isinstance(arg_list[0], int):
                kw["duration"] = arg_list.pop(0)
            else:
                kw["duration"] = default_duration(name)
            logger.debug(f"[PetAgent] duration for '{name}': {kw['duration']}s")
        self.action_requested.emit(name, tuple(arg_list), kw)

    def window_snapshot(self) -> tuple[int, float, int]:
        """在 GUI 线程取桌宠窗口快照：(句柄, 所在屏 DPR, 屏可用高度)。

        QWidget 只能在 GUI 线程访问，脑线程要用的是纯数值。
        """
        if not self._pet_window:
            return 0, 1.0, 1080
        hwnd = int(self._pet_window.winId())
        screen = self._pet_window.screen()
        if screen is None:
            return hwnd, 1.0, 1080
        return hwnd, screen.devicePixelRatio(), screen.availableGeometry().height()

    def _window_context(self, pet_x: int, pet_y: int, snap=None) -> str:
        """用主线程取好的快照生成窗口上下文。"""
        hwnd, dpr, screen_h = snap or (0, 1.0, 1080)
        return self.behavior.ctx.build_window_context(pet_x, pet_y, hwnd, dpr, screen_h)

    def _discard_stream_for_repair(self):
        """修复轮会整段重写，已流出的半截台词先作废，免得重复播出。"""
        self.speak_stream_discard.emit()

    def _autonomous_pipeline(self, token, pet_x=0, pet_y=0, snap=None):
        self.behavior.note_autonomous_round()
        window_context = self._window_context(pet_x, pet_y, snap)
        context = window_context if window_context else ""

        stream_started = False

        def _is_stale() -> bool:
            return not self.is_current_call(token)

        def on_chunk(delta: str):
            nonlocal stream_started
            if not self.is_current_call(token):
                return
            if not stream_started:
                self.speak_stream_start.emit(token)
                stream_started = True
            self.speak_stream_chunk.emit(token, delta)

        def on_stream_end():
            nonlocal stream_started
            if not self.is_current_call(token):
                return
            if stream_started:
                self.speak_stream_end.emit(token, 5000)
                stream_started = False

        result = self.behavior.autonomous_decide_stream(context, screenshot=True, on_chunk=on_chunk, on_stream_end=on_stream_end, cancel_check=_is_stale)

        if stream_started:
            self.speak_stream_end.emit(token, 5000)
        return result

    def _play_loading(self, is_play_loading: bool = True):
        """is_play_loading 为 True 时清空动作队列并直接播放 thinking 动画。"""
        if not is_play_loading or not self._pet_window:
            return
        self._pet_window.action_queue.clear()
        anim_fn = getattr(self._pet_window.pet_actions, "thinking", None)
        if callable(anim_fn):
            anim_fn()

    def _trigger_tool_interact(self, kwargs: dict):
        """工具线程经信号转来的即时交互请求：回主线程执行（QTimer 依赖主线程事件循环）。"""
        self.trigger("interact", **kwargs)

    def _on_tool_frame(self, name: str, index: int):
        """清空行为队列后切到该帧。"""
        if not name or not self._pet_window:
            return
        self._pet_window.action_queue.clear()
        if not self._pet_window.pet_actions.play_frame(name, index):
            logger.debug(f"[PetAgent] 动作帧未播放: {name}[{index}]")

    def _route_interact_to_session(self, hint: str):
        """一起玩期间交互事件的去向。

        `request_interact` 是工具侧的主动提醒，转成 `tick` 捎带；
        `grabbed` / `released` / `window_lost` 描述桌面窗口状态，游戏期间忽略。
        """
        if hint == "request_interact":
            session = get_playtogether_session()
            session.push("tick", "到点了，可以做点什么")
            session.pump()
            return
        logger.info(f"[PetAgent] interact ignored during playtogether: {hint}")

    def _trigger_interact(self, hint: str = "", delay_ms: int = 100,
                          cooldown_ms: int = 15000, record_context: bool = False,
                          context_hint: str = "", is_play_loading: bool = True,
                          thinking: bool | None = None,
                          enable_tools: bool | None = None,
                          attachment_text: str | None = None,
                          attachment_image=None):
        """cooldown_ms 为 0 表示不做冷却，同一 hint 也各触发一次（文件动作走这条）。"""
        if not hint:
            return
        if playtogether_active():
            self._route_interact_to_session(hint)
            return
        from PySide6.QtCore import QDateTime
        now = QDateTime.currentMSecsSinceEpoch()
        last = self._last_interact_ms.get(hint, 0)
        if cooldown_ms > 0 and now - last < cooldown_ms:
            logger.info(f"[PetAgent] interact skipped (cooldown, {cooldown_ms - (now - last)}ms remaining)")
            return
        self._last_interact_ms[hint] = now  # 提前占位防同 hint 重复入队，_execute 去重失败时回滚

        def _execute():
            if self.state_machine.state == PetState.INTERACTING:
                self._last_interact_ms[hint] = last
                logger.info("[PetAgent] interact ignored (INTERACTING)")
                return

            self.behavior.reset_user_interaction()

            # 抢占：只停止接收新内容，已输出的台词继续播完
            self.speech_finish_requested.emit()

            self.state_machine.transition(PetState.INTERACTING)

            self._play_loading(is_play_loading)

            self._async_brain(self._interact_pipeline, hint, record_context, context_hint,
                              thinking, enable_tools, attachment_text, attachment_image)

        QTimer.singleShot(delay_ms, _execute)

    def _interact_pipeline(self, token, hint: str, record_context: bool = False,
                           context_hint: str = "", thinking: bool | None = None,
                           enable_tools: bool | None = None,
                           attachment_text: str | None = None,
                           attachment_image=None):
        if record_context:
            store_hint = context_hint if context_hint else hint
            self.behavior.add_context(role="user", content=store_hint)
        stream_started = False

        def _is_stale() -> bool:
            return not self.is_current_call(token)

        def on_chunk(delta: str):
            nonlocal stream_started
            if not self.is_current_call(token):
                return
            if not stream_started:
                self.speak_stream_start.emit(token)
                stream_started = True
            self.speak_stream_chunk.emit(token, delta)

        def on_stream_end():
            nonlocal stream_started
            if not self.is_current_call(token):
                return
            if stream_started:
                self.speak_stream_end.emit(token, 4000)
                stream_started = False

        result = self.behavior.interact_decide_stream(
            hint, on_chunk=on_chunk, on_stream_end=on_stream_end,
            thinking=thinking, enable_tools=enable_tools,
            cancel_check=_is_stale,
            attachment_text=attachment_text, attachment_image=attachment_image,
        )

        if stream_started:
            self.speak_stream_end.emit(token, 4000)
        return result

    def _trigger_chat(self, **kwargs):
        """用户对话。一起玩期间改道进会话队列，对话历史由会话统一写。"""
        if playtogether_active():
            message = kwargs.get("message") or ""
            session = get_playtogether_session()
            if message:
                session.push("normal_chat", message)
                session.pump()
            return
        self._trigger_dialogue("chat", **kwargs)

    def _trigger_analyze(self, **kwargs):
        """分析用户交付的文件或图片（看一看）。"""
        if playtogether_active():
            logger.info("[PetAgent] analyze rejected (playtogether session active)")
            self.speak_requested.emit("一起玩的时候看不了文件，等这局结束我再看", 5000)
            return
        self._trigger_dialogue("analyze", **kwargs)

    def _trigger_dialogue(self, kind: str, message: str = "", is_play_loading: bool = True,
                          thinking: bool | None = None,
                          enable_tools: bool | None = None,
                          attachment_text: str | None = None,
                          attachment_image=None,
                          log_message: str | None = None):
        """对话与分析共用入口：log_message 是进历史与上下文池的那一份，缺省用 message。"""
        if self.state_machine.state == PetState.INTERACTING:
            logger.info(f"[PetAgent] {kind} request ignored (INTERACTING)")
            return

        self.behavior.reset_user_interaction()

        # 同 _trigger_interact：已输出的台词播完，不再接收新内容
        self.speech_finish_requested.emit()

        self.state_machine.transition(PetState.INTERACTING)

        pet_x, pet_y = 0, 0
        if self._pet_window:
            pet_x = self._pet_window.x()
            pet_y = self._pet_window.y()
        snap = self.window_snapshot()

        self._play_loading(is_play_loading)

        self._async_brain(self._dialogue_pipeline, kind, message, pet_x, pet_y, snap, thinking,
                          enable_tools, attachment_text, attachment_image, log_message)
        logger.info(f"[PetAgent] user {kind}:{message}")
        try:
            self.conversation_store.add("user", log_message if log_message is not None else message)
        except Exception:
            pass

    def _dialogue_pipeline(self, token, kind: str, message: str, pet_x: int, pet_y: int, snap=None,
                           thinking: bool | None = None,
                           enable_tools: bool | None = None,
                           attachment_text: str | None = None,
                           attachment_image=None,
                           log_message: str | None = None):
        self.behavior.add_context(role="user", content=log_message if log_message is not None else message)

        window_context = self._window_context(pet_x, pet_y, snap)
        context = window_context if window_context else "当前无窗口信息"

        stream_started = False

        def _is_stale() -> bool:
            return not self.is_current_call(token)

        def on_chunk(delta: str):
            nonlocal stream_started
            if not self.is_current_call(token):
                return
            if not stream_started:
                self.speak_stream_start.emit(token)
                stream_started = True
            self.speak_stream_chunk.emit(token, delta)

        def on_stream_end():
            nonlocal stream_started
            if not self.is_current_call(token):
                return
            if stream_started:
                self.speak_stream_end.emit(token, 4000)
                stream_started = False

        decide = (self.behavior.analyze_decide_stream if kind == "analyze"
                  else self.behavior.chat_decide_stream)
        # 分析只看交付物，不附当前屏幕
        result = decide(
            message, context, screenshot=kind != "analyze",
            on_chunk=on_chunk, on_stream_end=on_stream_end,
            thinking=thinking, enable_tools=enable_tools,
            cancel_check=_is_stale,
            attachment_text=attachment_text, attachment_image=attachment_image,
        )

        if stream_started:
            self.speak_stream_end.emit(token, 4000)
        return result

    def _on_state_changed(self, state: str):
        """记录进入脑线程占用状态（autonomous/interacting）的时刻，供看门狗检测挂死。"""
        if state in (PetState.AUTONOMOUS.value, PetState.INTERACTING.value):
            now = time.monotonic()
            self._brain_busy_since = now
            self._brain_progress_ts = now
        else:
            self._brain_busy_since = None
            self._brain_progress_ts = None

    def note_brain_progress(self):
        """管线产生实质进展（chunk / 工具轮次 / LLM 返回）时由 Behavior 回调。"""
        if self._brain_busy_since is not None:
            self._brain_progress_ts = time.monotonic()

    def _emit_reasoning(self, text: str, tag: str, final: bool = False) -> None:
        """思考增量转给调试面板；跨线程由 Qt 排队。"""
        self.reasoning_logged.emit(tag, text, final)

    def brain_idle_seconds(self) -> float | None:
        """脑线程占用状态下「无进展」的秒数；空闲/休眠返回 None"""
        if self._brain_busy_since is None:
            return None
        base = self._brain_progress_ts or self._brain_busy_since
        return time.monotonic() - base

    def is_game_active(self) -> bool:
        """是否存在进行中的游戏对局（脑线程可能正阻塞等待玩家落子）。"""
        try:
            return GAME.has_active_session()
        except Exception:
            return False

    def recover_stuck_brain(self):
        """脑线程管线疑似挂死：取消并回收脑线程，强制回 IDLE，复位加载态。"""
        ts = datetime.now().strftime("%H:%M:%S")
        self._cancel_running_thread(ts)
        self.state_machine.force(PetState.IDLE)
        self.set_llm_loading(False)
        self.behavior.reset_active_tool_groups()
        self.notify_requested.emit("状态恢复", "LLM调用疑似挂死，已强制恢复", 5000)

    def can_interrupt(self) -> bool:
        """桌面脑线程在跑，或一起玩会话有一轮在计算。"""
        if self._thread is not None and self._thread.isRunning():
            return True
        try:
            return bool(playtogether_active() and get_playtogether_session().busy)
        except Exception:
            return False

    def is_current_call(self, token) -> bool:
        """token 是否仍属于当前调用；被中断或被新调用顶替即为 False。"""
        return self._call_token is token

    def interrupt_current_call(self, reason: str = "user") -> bool:
        """取消脑线程或作废一起玩在途那一轮，回到 IDLE；没有可中断的调用返回 False。"""
        if not self.can_interrupt():
            return False
        ts = datetime.now().strftime("%H:%M:%S")
        if self._thread is not None and self._thread.isRunning():
            thread, worker = self._thread, self._worker
            self._request_cancel()  # 不等待：令牌失效 + 请求线程退出，线程交给 _retire 回收
            self.reject_pending_confirms(reason)
            self._retire(thread, worker)
            self._thread = None
            self._worker = None
        try:
            if playtogether_active():
                get_playtogether_session().abort_current("手动中断")
        except Exception as e:
            logger.warning(f"[PetAgent] playtogether abort failed: {e}")
        self.state_machine.force(PetState.IDLE)
        self.set_llm_loading(False)
        self.behavior.reset_active_tool_groups()
        logger.info(f"[{ts}] [PetAgent] current call interrupted by {reason}")
        return True

    def request_confirm(self, request) -> None:
        """确认请求入队；没有展示中的卡片时通知界面。"""
        if request is None:
            return
        # 等待方超时后靠它把自己的请求撤下来，队列不必知道等待方是谁
        request.withdraw = lambda: self.withdraw_confirm(request)
        with self._confirm_lock:
            self._confirm_queue.append(request)
            self._renumber_confirms()
            emit = self._confirm_current is None
        if emit:
            self._emit_next_confirm()

    def next_confirm(self, request=None) -> None:
        """当前卡片已结束：省略 request 时移除正在展示的那条，给了就按对象身份移除。"""
        with self._confirm_lock:
            target = self._confirm_current if request is None else request
            index = self._queue_index(target)
            if 0 <= index < len(self._confirm_queue):
                self._confirm_queue.pop(index)
                self._renumber_confirms()
        self._emit_next_confirm()

    def withdraw_confirm(self, request) -> bool:
        """撤销一条还没有结论的请求：按拒绝落地并移出队列，返回它是否在队列里。"""
        with self._confirm_lock:
            index = self._queue_index(request)
            if index < 0:
                return False
            self._confirm_queue.pop(index)
            self._renumber_confirms()
        # 置为拒绝：迟到的展示信号会因此跳过它，等待方也不会再等
        request.result = False
        request.event.set()
        self._emit_next_confirm()
        return True

    def reject_pending_confirms(self, reason: str = "") -> int:
        """拒绝队列中的全部请求并清空队列，返回受影响的条数。"""
        with self._confirm_lock:
            pending = list(self._confirm_queue)
            current = self._confirm_current
            self._confirm_queue.clear()
            self._confirm_current = None
        # 队列只有这一份：卡片展示中的请求也在队列头，统一在这里置为拒绝
        for request in pending:
            request.result = False
            request.event.set()
            request.shown.set()  # 没轮到展示就被拒绝，等待方不必再等排队宽限
        if pending:
            logger.info(f"[PetAgent] 拒绝 {len(pending)} 条未决确认：{reason}")
            self.confirm_cleared.emit(current)
        return len(pending)

    def _queue_index(self, request) -> int:
        """按对象身份找下标：dataclass 的字段相等不参与队列判定。"""
        for index, item in enumerate(self._confirm_queue):
            if item is request:
                return index
        return -1

    def _renumber_confirms(self) -> None:
        total = len(self._confirm_queue)
        for index, item in enumerate(self._confirm_queue, start=1):
            item.sequence = index
            item.total = total

    def _emit_next_confirm(self) -> None:
        """把队首交给界面；已经在展示同一条时不重复发信号。"""
        with self._confirm_lock:
            request = self._confirm_queue[0] if self._confirm_queue else None
            previous = self._confirm_current
            self._confirm_current = request
        if request is None:
            if previous is not None:
                self.confirm_cleared.emit(previous)
            return
        if request is previous:
            return
        request.shown_at = time.monotonic()
        request.shown.set()
        self.confirm_requested.emit(request)

    def _cancel_running_thread(self, ts: str = ""):
        """协作式取消当前脑线程：请求取消并短窗口等待退出"""
        old_thread = self._request_cancel()
        if old_thread is None:
            return
        # 给旧线程一个短等待窗口（最多 1s），超时不强杀，让其自然退出
        for _ in range(20):
            if not old_thread.isRunning():
                break
            QThread.msleep(50)
        if old_thread.isRunning():
            logger.warning(f"[{ts}] [PetAgent] old brain thread still running after cancel, continue anyway")

    def _request_cancel(self):
        """作废当前调用令牌、终结游戏会话并请求线程退出；返回被取消的线程（无则 None）。"""
        old_thread = self._thread
        if old_thread is None or not old_thread.isRunning():
            return None
        self._call_token = None
        # 终结旧线程持有的游戏会话
        try:
            GAME.cancel_all()
        except Exception:
            pass
        old_thread.quit()
        return old_thread

    def _async_brain(self, fn, *args, on_result=None, on_error=None):
        fn_name = getattr(fn, "__name__", repr(fn))
        ts = datetime.now().strftime("%H:%M:%S")
        logger.info(f"[{ts}] [PetAgent] _async_brain: {fn_name}")
        old_thread = self._thread
        old_worker = self._worker
        self._cancel_running_thread(ts)
        self._retire(old_thread, old_worker)
        # 旧调用的未决确认跟着作废：允许了也只会执行一条模型永远看不到结果的命令
        self.reject_pending_confirms("superseded")
        token = object()
        self._call_token = token  # 令牌在派发时固定，管线与回调都以它判定是否仍属当前调用
        self.set_llm_loading(True)  # 开始 LLM 加载粒子
        self._worker = BrainWorker(fn, token, *args)
        self._worker.call_token = token
        self._worker.result_handler = on_result or self._on_brain_result
        self._worker.error_handler = on_error or self._on_brain_error
        self._thread = QThread()
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        # worker 在脑线程里发信号：绑到本对象的槽并走队列连接，结果与错误才回到 PetAgent 所在线程；
        # 已进入事件队列的旧信号不会被 _retire 的 disconnect 撤销，按令牌丢弃
        self._worker.finished.connect(self._dispatch_result, Qt.QueuedConnection)
        self._worker.error.connect(self._dispatch_error, Qt.QueuedConnection)
        self._worker.finished.connect(self._thread.quit)
        self._thread.finished.connect(self._cleanup_thread)
        self._thread.start()

    @Slot(object)
    def _dispatch_result(self, result):
        worker = self.sender()
        if worker is None:
            return
        if self.is_current_call(worker.call_token):
            worker.result_handler(result)

    @Slot(str)
    def _dispatch_error(self, msg):
        worker = self.sender()
        if worker is None:
            return
        if self.is_current_call(worker.call_token):
            worker.error_handler(msg)

    def set_llm_loading(self, loading: bool):
        """更新 LLM 交互状态，同时广播给 UI。一起玩会话的在途调用也走这里。"""
        self._llm_loading = loading
        self.llm_loading.emit(loading)

    @property
    def is_llm_loading(self) -> bool:
        """脑线程与一起玩会话的 LLM 调用是否进行中。"""
        return self._llm_loading

    def _stop_loading(self):
        """停止 LLM 加载粒子（流式开始或调用结束时调用）。"""
        self.set_llm_loading(False)

    def _cleanup_thread(self):
        sender = self.sender()
        if self._thread is None or self._thread is not sender:  # 旧线程延迟信号：当前线程与 worker 都不动
            return
        self._thread.deleteLater()
        self._thread = None
        if self._worker is not None:
            self._worker.deleteLater()
            self._worker = None

    def _retire(self, thread, worker):
        """回收旧脑线程：已结束则立即延迟删除；仍在运行则等自然结束后再回收。

        绝不析构运行中的 QThread（~QThread 会触发 qFatal abort），
        必须持有 Python 引用直至线程结束，避免 GC 触发同样的析构。
        """
        if thread is None:
            return
        try:
            thread.finished.disconnect()
        except (RuntimeError, TypeError):
            pass
        if worker is not None:
            try:
                worker.finished.disconnect()
                worker.error.disconnect()
            except (RuntimeError, TypeError):
                pass

        if not thread.isRunning():
            thread.deleteLater()
            if worker is not None:
                worker.deleteLater()
            return

        logger.info("[PetAgent] old brain thread still running, defer deletion until finished")
        self._retired.append((thread, worker))
        if worker is not None:
            # 保持退出链路：worker 结束后让线程事件循环退出
            worker.finished.connect(thread.quit)
            worker.error.connect(thread.quit)
            # finished 在线程内直连触发 deleteLater，延迟删除随线程退出处理
            thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._on_retired_finished)

    def _on_retired_finished(self):
        """退役线程自然结束后，释放持有的 Python 引用。"""
        thread = self.sender()
        self._retired = [pair for pair in self._retired if pair[0] is not thread]

    def has_running_threads(self) -> bool:
        """是否存在仍在运行的脑线程（含退役列表）。"""
        if self._thread is not None and self._thread.isRunning():
            return True
        return any(thread is not None and thread.isRunning()
                   for thread, _worker in self._retired)

    def apply_speech_and_emotion(self, speech, speech_parts=None,
                                 speech_streamed: bool = False, emotion: str = "") -> None:
        """播放台词并发射表情，同时记一笔对话历史。

        只接收输出内容本身，不读状态机与线程状态，因此桌面路径与游戏会话可以共用。
        """
        if speech:
            if not speech_streamed:
                parts = speech_parts if speech_parts else [speech]
                for part in parts:
                    self.speak_requested.emit(part, 5000)
            try:
                self.conversation_store.add("pet", speech)
            except Exception:
                pass
        if emotion:
            self.emotion_requested.emit(emotion, 3000)

    def _on_brain_result(self, result):
        self._stop_loading()
        ts = datetime.now().strftime("%H:%M:%S")
        if self.state_machine.state in (PetState.INTERACTING, PetState.AUTONOMOUS):
            self.state_machine.transition(PetState.IDLE)

        if isinstance(result, BehaviorOutput):
            logger.info(f"[{ts}] [PetAgent] ← {result}")
            if not result.actions and not result.speech:
                logger.warning(f"[{ts}] [PetAgent] empty response from LLM (no actions, no speech)")
            # 只有模型响应进历史：结构化字段供投影，原文留审计
            if result.raw:
                self.behavior.add_assistant_turn(result.assistant_fields(), result.raw)
            self.apply_speech_and_emotion(
                result.speech, result.speech_parts, result.speech_streamed)
            if result.actions:
                self.action_batch_started.emit()
            for step in result.actions:
                self._emit_action(step.name, step.args, step.kwargs)
            if result.emotion:
                self.emotion_requested.emit(result.emotion, 3000)
        elif isinstance(result, str):
            logger.info(f"[{ts}] [PetAgent] ← \"{result[:60]}\"")
            self.apply_speech_and_emotion(result)

        if hasattr(result, 'memory_line') and result.memory_line:
            # 保存含 embedding 网络调用，放后台线程避免阻塞主线程 UI
            threading.Thread(
                target=self._save_memory_line,
                args=(result.memory_line,),
                daemon=True,
            ).start()
        if hasattr(result, 'mood_deltas') and result.mood_deltas:
            try:
                for key, delta in result.mood_deltas.items():
                    method = getattr(self.mood, f"modify_{key}", None)
                    if method:
                        method(delta)
            except Exception as e:
                logger.warning(f"[PetAgent] mood update failed: {e}")
        if hasattr(result, 'vitals_deltas') and result.vitals_deltas:
            try:
                for key, delta in result.vitals_deltas.items():
                    method = getattr(self.vitals, f"modify_{key}", None)
                    if method:
                        method(delta)
            except Exception as e:
                logger.warning(f"[PetAgent] vitals_deltas update failed: {e}")
        logger.info(f"[{ts}] [PetAgent] === call complete ===")
        self.behavior.reset_active_tool_groups()
        threading.Thread(target=self.behavior.flush_summaries, daemon=True).start()

    def _save_memory_line(self, line: str):
        """后台线程保存记忆（含 embedding 网络调用）。"""
        try:
            self.memory_store.save_from_line(line)
        except Exception as e:
            logger.warning(f"[PetAgent] memory save failed: {e}")

    def _on_brain_error(self, msg: str):
        self._stop_loading()
        if self.state_machine.state in (PetState.INTERACTING, PetState.AUTONOMOUS):
            self.state_machine.transition(PetState.IDLE)
        logger.error(f"[PetAgent] ERROR: {msg}")
        self.behavior.reset_active_tool_groups()


