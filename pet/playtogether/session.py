"""会话内核：单推进点 `pump()`。内核不含 Qt，也不做 I/O，线程约束由宿主保证。"""

import inspect
import logging
import threading
import time

from pet.playtogether.input_queue import InputQueue
from pet.playtogether.activity import (
    KIND_CONNECT, KIND_EVENT, KIND_MODEL, ActivityLog)
from pet.playtogether.playtogether_output import PlaytogetherSessionOutput
from pet.playtogether.input_types import (
    PRIORITY_EVENT, PRIORITY_SELF, interrupt_types, lookup)
from pet.playtogether.plan import PlanBoard

logger = logging.getLogger(__name__)


def _accepts_token(turn) -> bool:
    """回合实现是否接受协作式取消令牌；替身可能只实现三个位置参数。"""
    if turn is None:
        return False
    try:
        params = inspect.signature(turn).parameters
    except (TypeError, ValueError):
        return False
    if "token" in params:
        return True
    return any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


# 活动流水里单条正文的字符上限
_ACTIVITY_CLIP = 120


def _clip(text: str, limit: int = _ACTIVITY_CLIP) -> str:
    """压成一行并截断；活动流水不换行。"""
    body = " ".join((text or "").split())
    return body if len(body) <= limit else body[: limit - 1] + "…"


# 挂起只有能动与不能动：谁报的就给一句话，会话不解释这句话
_MODEL_HOLD = "端点不可用，等恢复"

# 收场事件来自桥自己的控制面，不是游戏包上报的状态
_BRIDGE_FATAL = ("bridge_give_up", "bridge_gone")

# 端点挂起每隔几个推进周期放行一次，端点恢复后会话自己接上
_PROBE_TICKS = 3

# 挂起期间的推进秒数：什么时候能动没人通知，只能多问几次
_HOLD_POLL_S = 2.0

# 连接成功后的首次自驱延迟：先让模型看一眼局面，再按周期走
_FIRST_DRIVE_S = 5.0

# 没有更近的待办时的推进间隔上限；有首轮到期待办时按它提前唤醒
BASE_WAKE_S = 20.0


class PlaytogetherSession:
    """一起玩会话，与会话同生命周期；存活由 `has_active_session()` 回答。"""

    def __init__(self, dispatch=None, schedule=None, inbox=None,
                 min_turn_gap_ms=None, now=None, speak=None, show_emotion=None,
                 finish=None, adapter=None, turn=None, record_turn=None,
                 record_entry=None, record_completion=None, run_in_background=None,
                 busy=None, record_chat=None):
        self._dispatch = dispatch or (lambda fn: fn())
        self._schedule = schedule or (lambda delay, fn: None)
        self._run_in_background = run_in_background
        self._now = now or time.monotonic
        self._speak = speak or (lambda text: None)
        self._show_emotion = show_emotion or (lambda name: None)
        self._finish = finish or (lambda reason: None)
        self._turn = turn
        self._turn_takes_token = _accepts_token(turn)
        self._record_turn = record_turn or (lambda output: None)
        self._record_entry = record_entry or (lambda type_id, text: None)
        self._record_completion = record_completion or (lambda call_id, text, ok=True: None)
        self._record_chat = record_chat or (lambda text: None)
        self._on_busy = busy or (lambda busy: None)
        self.sync_ticker = lambda: None
        self._adapter = adapter
        cap = adapter.inbox_cap() if adapter is not None else 200
        self._inbox = inbox if inbox is not None else InputQueue(cap=cap)
        if min_turn_gap_ms is None:
            min_turn_gap_ms = adapter.min_turn_gap_ms() if adapter is not None else 3000
        self._min_turn_gap_ms = min_turn_gap_ms

        self._busy = False
        self._steering: list = []
        self._steered_seqs: list = []
        self._steering_lock = threading.Lock()
        self._game_hold = ""
        self._model_hold = ""
        self._pumping = False
        self._again = False
        self._run_id = 0
        self._next_run_id = 1
        self._run_token: object | None = None
        self._retried = False
        self._entries: list = []
        self._skip: tuple = ()
        self._note: str | None = None
        self._event_seqs: dict[int, int] = {}
        self._last_turn_at: float | None = None
        # 各类型急件上次开轮的时刻，用于同类型重入间隔
        self._urgent_at: dict[str, float] = {}
        self._active = False
        self._gap_pending = False
        self._urgent_pending = False
        self._probe_ticks = 0
        self._interrupt_blocked = False
        self._interrupt_busy = False
        self._playtogether_id = ""
        self._tool_name = ""
        self._process = None
        self._client = None
        # 自驱：首轮到期时刻、上一次开轮时刻、连续自驱次数、跑事件轮期间到点的记账
        self._last_drive_at: float | None = None
        self._drive_level = 0
        self._drive_first_due: float | None = None
        self._drive_deferred = False
        self._plan = PlanBoard()
        self._self_run = False
        # 正在执行的回合令牌；工具在线程池里跑，读不到工作线程的线程局部量
        self._turn_token: object | None = None
        self.activity = ActivityLog()

    def current_turn_token(self):
        """正在执行的回合令牌；不在回合内返回 None。"""
        return self._turn_token

    def note(self, kind: str, text: str, token: object | None = None) -> None:
        """记一条活动流水；"""
        self._dispatch(lambda: self._note_now(kind, text, token))

    def _note_now(self, kind: str, text: str, token: object | None) -> None:
        if token is not None and not self.token_current(token):
            return
        self.activity.add(kind, text)

    def clear_activity(self) -> None:
        """清空活动流水；开始新会话时调用，不留上一局的记录。"""
        self._dispatch(self.activity.clear)

    @property
    def hold(self) -> str:
        """动不了的原因；空串即能动。游戏那边的说法优先。"""
        return self._game_hold or self._model_hold

    @property
    def busy(self) -> bool:
        """是否有一次调用正在计算；`False` 即闲。"""
        return self._busy

    @property
    def inbox(self) -> InputQueue:
        return self._inbox

    def has_active_session(self) -> bool:
        """会话是否在运行；生命周期由持有者开关。"""
        return self._active

    def next_wake(self) -> float:
        """下一次推进该在几秒后：首轮待办离得比基础间隔近时按它算。"""
        if self._drive_first_due is None:
            return BASE_WAKE_S
        return max(0.0, min(BASE_WAKE_S, self._drive_first_due - self._now()))

    def start(self) -> None:
        """建立会话：此后队列可推进。"""
        self._active = True
        self._game_hold = ""
        self._model_hold = ""
        self._probe_ticks = 0
        self._urgent_at.clear()
        self._urgent_pending = False
        # 连接成功后先等一小段再自驱：首轮从 _FIRST_DRIVE_S 起算，之后按周期
        self._last_drive_at = None
        self._drive_first_due = self._now() + _FIRST_DRIVE_S
        self._drive_level = 0
        self._drive_deferred = False
        self._plan.load(self._playtogether_id)
        self.sync_ticker()

    def attach(self, playtogether_id: str, process=None, client=None) -> None:
        """接上桥与游戏：记下持有物，注册事件回调后开始推进；启动失败时回收已建立的连接。"""
        self._playtogether_id = playtogether_id
        self._process = process
        self._client = client
        if self._adapter is not None:
            self._tool_name = self._adapter.tool_group or playtogether_id
            self._adapter.connect(self._adapter.settings, client)
        else:
            self._tool_name = playtogether_id
        if client is not None:
            client.on_event = self.on_bridge_event
            client.reply_waker = self._dispatch
        try:
            self.start()
        except Exception:
            self._release_bridge()
            raise

    @property
    def client(self):
        return self._client

    @property
    def process(self):
        return self._process

    def bind(self, speak=None, show_emotion=None, finish=None, turn=None,
             record_turn=None, record_entry=None, record_completion=None, adapter=None,
             run_in_background=None, busy=None, record_chat=None) -> None:
        """注入外部依赖；未传的项保持原值。装配入口调用一次。"""
        if adapter is not None:
            self.use_adapter(adapter)
        if speak is not None:
            self._speak = speak
        if show_emotion is not None:
            self._show_emotion = show_emotion
        if finish is not None:
            self._finish = finish
            self._run_token = object()
        if turn is not None:
            self._turn = turn
            self._turn_takes_token = _accepts_token(turn)
        if record_turn is not None:
            self._record_turn = record_turn
        if record_entry is not None:
            self._record_entry = record_entry
        if record_completion is not None:
            self._record_completion = record_completion
        if record_chat is not None:
            self._record_chat = record_chat
        if run_in_background is not None:
            self._run_in_background = run_in_background
        if busy is not None:
            self._on_busy = busy

    def _set_busy(self, busy: bool) -> None:
        """切换在途调用状态；只有变化才告知宿主，宿主失败不影响推进。"""
        if self._busy == busy:
            return
        self._busy = busy
        if not busy:
            self._restore_steering()
        try:
            self._on_busy(busy)
        except Exception as e:
            logger.warning(f"[PlaytogetherSession] busy hook failed: {e}")

    def use_adapter(self, adapter) -> None:
        """换成该游戏的适配器；配额与节奏随之重取。"""
        self._adapter = adapter
        self._min_turn_gap_ms = adapter.min_turn_gap_ms()
        self._inbox = InputQueue(cap=adapter.inbox_cap())
        # 新队列从 1 起编号，旧映射若留着会把新条目指到旧事件
        self._event_seqs.clear()
        with self._steering_lock:
            self._steering = []
            self._steered_seqs = []

    def set_game_hold(self, reason: str) -> None:
        """记下适配器的判断：它说动不了就挂起，空串即解除。"""
        before = self.hold
        self._game_hold = reason or ""
        self._refresh_hold(before)

    def set_model_hold(self, down: bool) -> None:
        """端点不通就挂起；用户说话与定期放行能解除。"""
        before = self.hold
        self._model_hold = _MODEL_HOLD if down else ""
        self._refresh_hold(before)

    def _refresh_hold(self, before: str) -> None:
        """挂起说法变化时落一行；置挂起同时作废在途的那一轮。"""
        after = self.hold
        if after == before:
            return
        if not after:
            self._interrupt_blocked = False
            logger.debug("[PlaytogetherSession] hold cleared")
            self.note(KIND_CONNECT, "恢复行动")
            return
        logger.debug(f"[PlaytogetherSession] hold={after}")
        self.note(KIND_CONNECT, f"暂停行动：{after}")
        # 挂起即作废在途那一轮：它要在下一次轮次边界看到令牌失效才收手
        if not self.abort_current("挂起"):
            self._clear_call()

    def push(self, type: str, text: str, urgent: bool = False,
             tool_call_id: str = "", ok: bool = True, images: tuple = ()):
        """入队一条输入并落库；事件到达即让位，丢弃攒着的自驱条目。"""
        entry = self._inbox.push(type, text, urgent=urgent, images=images)
        self._persist(entry, tool_call_id, ok)
        spec = lookup(type)
        if spec.log_name:
            self.note(KIND_EVENT, f"{spec.log_name}：{_clip(text)}")
        if type != "self_start":
            self._drive_level = 0
            self._last_drive_at = self._now()
            # 只有玩家开口才算打断首轮加速；进世界这类系统事件紧随连接到达，不能冲掉它
            if spec.from_owner:
                self._drive_first_due = None
            self._inbox.clear_types("self_start")
        if entry.urgent and self._model_hold:
            self.set_model_hold(False)
        for dropped in self._inbox.take_evicted():
            self._event_seqs.pop(dropped, None)
        return entry

    def _persist(self, entry, tool_call_id: str = "", ok: bool = True) -> None:
        """按类型声明把条目写进事件日志与对话历史，并记下对应的事件序号。"""
        spec = lookup(entry.type)
        if not spec.event_type:
            return
        if spec.completion:
            event = self._record_completion(tool_call_id, entry.text, ok)
        else:
            event = self._record_entry(spec.event_type, entry.text)
        if spec.from_owner:
            self._record_chat(entry.text)
        seq = getattr(event, "seq", None)
        if isinstance(seq, int):
            self._event_seqs[entry.seq] = seq

    def pump(self) -> None:
        """唯一推进点：不递归，停摆时不留日志。"""
        if self._pumping:
            self._again = True
            return
        self._pumping = True
        try:
            while True:
                self._again = False
                if not (self._step() or self._again):
                    break
        except Exception as e:
            # 推进点由界面定时器直接调用，异常不能漏到外面
            logger.warning(f"[PlaytogetherSession] pump failed: {e}")
        finally:
            self._pumping = False

    def _step(self) -> bool:
        """走一步；返回 True 表示这一圈还有进展，值得再看一眼。"""
        if not self._active:
            return False
        # 控制条目先于事件轮次：结束与中断不该等当前这一轮跑完
        if self._run_controls():
            return True
        if self._busy:
            self._steer_urgent()
            return False
        if not self.hold and self._can_start_run():
            self._start_run()
            return True
        return False

    def _can_start_run(self) -> bool:
        if not self._wants_run():
            return False
        if not self._turn_gap_elapsed():
            self._schedule_gap_recheck()
            return False
        wait = self._urgent_wait()
        if wait > 0:
            self._schedule_urgent_recheck(wait)
            return False
        self._gap_pending = False
        return True

    def _wants_run(self) -> bool:
        """事件急件优先；只有没有事件急件时，自驱条目才算数。"""
        if self._inbox.urgent_pending(PRIORITY_EVENT):
            return True
        return self._inbox.urgent_pending(PRIORITY_SELF)

    def _turn_gap_elapsed(self) -> bool:
        if self._last_turn_at is None:
            return True
        return (self._now() - self._last_turn_at) * 1000.0 >= self._min_turn_gap_ms

    def _schedule_gap_recheck(self) -> None:
        """间隔未到：排一次性定时器到期再推进，只排一条。"""
        if self._gap_pending:
            return
        remaining = self._min_turn_gap_ms / 1000.0 - (self._now() - self._last_turn_at)
        self._gap_pending = True
        self._schedule(max(0.0, remaining), self._on_gap_elapsed)

    def _on_gap_elapsed(self) -> None:
        self._gap_pending = False
        self.pump()

    def _urgent_wait(self) -> float:
        """队列里的急件全在重入窗口内时，返回还要等多少秒；有一类不受限就是 0。"""
        if self._adapter is None:
            return 0.0
        now = self._now()
        waits = []
        for type_id in self._inbox.urgent_types():
            gap_ms = self._adapter.urgent_gap_ms(type_id)
            last = self._urgent_at.get(type_id)
            if gap_ms <= 0 or last is None:
                return 0.0
            remaining = gap_ms / 1000.0 - (now - last)
            if remaining <= 0:
                return 0.0
            waits.append(remaining)
        return min(waits) if waits else 0.0

    def _schedule_urgent_recheck(self, wait_s: float) -> None:
        """重入窗口没走完：到期再推进，只排一条。"""
        if self._urgent_pending:
            return
        self._urgent_pending = True
        self._schedule(max(0.0, wait_s), self._on_urgent_elapsed)

    def _on_urgent_elapsed(self) -> None:
        self._urgent_pending = False
        self.pump()

    def _record_urgent(self) -> None:
        """记下这一轮因哪些类型开轮；只有配了窗口的类型才记。"""
        if self._adapter is None:
            return
        now = self._now()
        for entry in self._entries:
            if entry.urgent and self._adapter.urgent_gap_ms(entry.type) > 0:
                self._urgent_at[entry.type] = now

    def _start_run(self) -> None:
        """开一轮：记下时间供间隔闭环，主线程取件后再把计算交出去。"""
        self._last_turn_at = self._now()
        self._set_busy(True)
        self._retried = False
        self._run_id = self._next_run_id
        self._next_run_id += 1
        self._run_token = object()
        # 取件在主线程完成：已取走的条目不再计入急件，`pump` 的循环才会收敛
        answer_due = self._inbox.wants_answer()
        self._entries = self._inbox.take_for_call(answer_due)
        # 取件时定下历史跳过段；重试沿用它，避免条目在提示里出现两次
        self._skip = self._take_own_seqs(self._entries)
        self._self_run = any(entry.type == "self_start" for entry in self._entries)
        self._note = self._inbox.take_dropped_note()
        self._record_urgent()
        logger.debug(f"[PlaytogetherSession] run {self._run_id} start")
        self.note(KIND_MODEL, self._run_open_text())
        self._launch(self._run_id)

    def _run_open_text(self) -> str:
        """开轮的一句话：谁触发的、带了哪些条目。"""
        reasons = [lookup(entry.type).log_name for entry in self._entries
                   if lookup(entry.type).log_name]
        head = "自驱开轮" if self._self_run else "开始一轮"
        if not reasons:
            return head
        unique = list(dict.fromkeys(reasons))
        return f"{head}：{'、'.join(unique[:4])}"

    def _launch(self, run_id: int) -> None:
        """把计算交给工作线程，结果经 `dispatch` 回到主线程结算。"""
        entries = self._entries
        note = self._note
        skip = self._skip
        token = self._run_token

        def work():
            output = self._run_episode(entries, note, skip, token=token)
            self._dispatch(lambda: self._finish_turn(run_id, output))

        if self._run_in_background is None:
            work()
        else:
            self._run_in_background(work)

    def _take_own_seqs(self, entries: list) -> tuple:
        """取走本轮条目在事件日志里的序号；完成回执不取，它要留在投影里当工具结果。"""
        seqs = []
        for entry in entries:
            seq = self._event_seqs.pop(entry.seq, 0)
            if seq and not lookup(entry.type).completion:
                seqs.append(seq)
        return tuple(seqs)

    def _run_episode(self, entries: list, note: str | None, skip: tuple = (),
                     token: object | None = None):
        """一次调用的计算部分；在工作线程执行，只读快照、不碰内核状态。token 同时记为本回合令牌。"""
        if self._turn is None:
            return PlaytogetherSessionOutput()
        self._turn_token = token
        try:
            if self._turn_takes_token:
                return self._turn(entries, note, skip, token=token)
            return self._turn(entries, note, skip)
        except Exception as e:
            logger.warning(f"[PlaytogetherSession] call failed: {e}")
            return None
        finally:
            # 作废后已开下一轮时不清掉那一轮的令牌
            if self._turn_token is token:
                self._turn_token = None

    def token_current(self, token: object) -> bool:
        """令牌是否仍属当前轮：作废后工作线程在轮次边界自行退出。"""
        return self._active and token is self._run_token

    def abort_current(self, reason: str = "abort") -> bool:
        """作废当前轮并放开推进；在途计算靠令牌失效自行收手。"""
        if not self._busy:
            return False
        self._run_token = None
        self._set_busy(False)
        self._clear_call()
        self._cancel_bridge_script()
        logger.debug(f"[PlaytogetherSession] run {self._run_id} aborted {reason}")
        self.note(KIND_MODEL, f"这一轮被打断（{reason}）")
        return True

    def _cancel_bridge_script(self) -> None:
        """停掉桥上正在执行的脚本；失败只记录，不阻断取消。"""
        client = self._client
        if client is None:
            return
        try:
            client.call("cancel", {}, timeout_s=5.0)
        except Exception as e:
            logger.warning(f"[PlaytogetherSession] cancel bridge script failed: {e}")

    def _finish_turn(self, run_id: int, output) -> None:
        """一轮结束：落地输出并按需补一次间隔唤醒。"""
        if not self._owns(run_id):
            return
        if output is None:
            self.on_call_failed(run_id)
            return
        self.apply_output(output)
        self._record(output)
        self._set_busy(False)
        self._clear_call()
        # 期间到达的急件要当场接上，不必等下一次定时推进
        if self._inbox.wants_answer():
            if self._turn_gap_elapsed():
                self._gap_pending = False
                self.pump()
            else:
                self._schedule_gap_recheck()

    def _record(self, output) -> None:
        try:
            self._record_turn(output)
        except Exception as e:
            logger.warning(f"[PlaytogetherSession] record turn failed: {e}")

    def _clear_call(self) -> None:
        self._entries = []
        self._skip = ()
        self._note = None

    def _owns(self, run_id: int) -> bool:
        """回调是否仍属于当前这一轮；取消靠 id，不靠令牌对象。"""
        return self._active and self._busy and self._run_id == run_id

    def on_call_failed(self, run_id: int) -> None:
        """调用失败：同一轮先重试一次，再进 `BLOCKED` 等探测恢复。"""
        if not self._owns(run_id):
            return
        if not self._retried:
            self._retried = True
            logger.debug(f"[PlaytogetherSession] run {run_id} retry")
            self.note(KIND_MODEL, "调用失败，重试一次")
            self._launch(run_id)
            return
        self._set_busy(False)
        self.set_model_hold(True)

    def _run_controls(self) -> bool:
        """执行墙上的控制条目；没有执行任何一条返回 False。"""
        entries = self._inbox.take_controls()
        if not entries:
            return False
        for entry in entries:
            handler = lookup(entry.type).handler
            if handler is None:
                logger.warning(f"[PlaytogetherSession] 控制条目没有执行函数，已丢弃：{entry.type}")
                continue
            logger.debug(f"[PlaytogetherSession] control {entry.type}")
            handler(self)
        return True

    def _steer_urgent(self) -> None:
        """在途时把新到的事件急件挪进插话箱；当前这一轮在工具批次后取走。"""
        entries = self._inbox.take_steer()
        if entries:
            with self._steering_lock:
                self._steering.extend(entries)

    def _restore_steering(self) -> None:
        """这一轮没用上的插话条目放回队列；已取走的条目不再记序号。"""
        with self._steering_lock:
            entries, self._steering = self._steering, []
            consumed, self._steered_seqs = self._steered_seqs, []
        for seq in consumed:
            self._event_seqs.pop(seq, None)
        if entries:
            self._inbox.restore(entries)

    def take_steering(self, token: object | None = None) -> list:
        """插话取件；不在途或令牌失效时返回空，条目留在箱里。"""
        with self._steering_lock:
            if not self._active or not self._busy:
                return []
            if token is not None and not self.token_current(token):
                return []
            entries, self._steering = self._steering, []
            self._steered_seqs.extend(entry.seq for entry in entries)
        return entries

    def apply_output(self, output) -> None:
        """落地一次游戏会话输出：台词与表情。"""
        if not self._active:
            return
        self._emit_output(output)

    def create_plan(self, steps, goal: str = "") -> str:
        """新建计划并覆盖旧的；入参不合法时返回错误说明。"""
        return self._plan.create(steps, goal)

    def update_plan(self, seq=None, status=None, text=None, add=None) -> str:
        """推进单个节点或追加一步；入参不合法时返回错误说明。"""
        return self._plan.update(seq=seq, status=status, text=text, add=add)

    def plan_snapshot(self) -> dict:
        """当前计划的只读副本：计划头加节点列表。"""
        return self._plan.snapshot()

    def plan_text(self) -> str:
        """注入「当前状态」的计划正文；游戏状态结束的提示只出现一次。"""
        parts = [self._plan.text(), self._plan.take_notice()]
        return "\n".join(part for part in parts if part)

    def narrate(self, output) -> None:
        """工具轮次的中间台词：回主线程播报，会话结束后丢弃。"""
        self._dispatch(lambda: self._emit_output(output))

    def _emit_output(self, output) -> None:
        if not self._active:
            return
        speech = getattr(output, "speech", None)
        if speech:
            self._speak(speech)
        emotion = getattr(output, "emotion", None)
        if emotion:
            self._show_emotion(emotion)

    def end(self, reason: str = "") -> None:
        """结束会话：主线程释放桥与队列；`reason` 非空才写摘要，空表示进程退出。"""
        if not self._active and not self._busy:
            return
        logger.info(f"[PlaytogetherSession] end {reason or 'shutdown'}")
        # 先作废在途轮次：工作线程在下次轮次边界退出，桥上脚本一并取消
        self._run_token = None
        self._cancel_bridge_script()
        self._set_busy(False)
        self._game_hold = ""
        self._model_hold = ""
        self._active = False
        self._gap_pending = False
        self._probe_ticks = 0
        self._last_turn_at = None
        self._clear_call()
        self._inbox.clear_all()
        self._release_bridge()
        self._plan.close()
        self.sync_ticker()
        if reason:
            self._finish(reason)

    def shutdown(self) -> None:
        """进程退出：跳过摘要。"""
        self.end(reason="")

    def _release_bridge(self) -> None:
        """断开 WS 客户端、关掉桥子进程并移除本局登记的工具方法。"""
        client, self._client = self._client, None
        process, self._process = self._process, None
        self._detach_tools()
        if client is None and process is None:
            return
        if client is not None:
            client.on_event = None
            client.reply_waker = None

        def stop():
            # 断开与收进程各自要等几秒，放后台避免卡住调用线程
            if client is not None:
                try:
                    client.stop()
                except Exception as e:
                    logger.warning(f"[PlaytogetherSession] client stop failed: {e}")
            if process is not None:
                try:
                    process.stop()
                except Exception as e:
                    logger.warning(f"[PlaytogetherSession] bridge stop failed: {e}")

        if self._run_in_background is None:
            stop()
        else:
            self._run_in_background(stop)

    def _detach_tools(self) -> None:
        """移除本局登记的工具方法并释放客户端；start 与 stop 不受影响。"""
        self._tool_name = ""
        if self._adapter is None:
            return
        try:
            self._adapter.detach_tools()
        except Exception as e:
            logger.warning(f"[PlaytogetherSession] detach tools failed: {e}")
        self._adapter.disconnect()

    def on_bridge_event(self, name: str, payload: dict) -> None:
        """桥推送的事件入口，可能在 WS 读线程被调用。"""
        self._dispatch(lambda: self._accept_bridge_event(name, payload))

    def _accept_bridge_event(self, name: str, payload: dict) -> None:
        if not self._active:
            return
        # ready 与收场事件是桥自己的控制面，其余事件的含义交给适配器判断
        if name == "ready":
            return
        if name in _BRIDGE_FATAL:
            self.end(reason=name)
            return
        if self._adapter is not None:
            kind = self._adapter.hear_filter(name, payload)
            if kind is None:
                return
            if kind != name:
                name = kind
                payload = {**payload, "urgent": False}
        text = payload.get("headline") or payload.get("text") or name
        urgent = bool(payload.get("urgent"))
        try:
            self.push(name, str(text), urgent=urgent,
                      tool_call_id=payload.get("tool_call_id") or "",
                      ok=payload.get("ok", True))
        except KeyError:
            logger.warning(f"[PlaytogetherSession] 未登记的游戏事件被丢弃：{name}：{text}")
            return
        self._interrupt_if_needed(name)
        self.pump()

    def _interrupt_if_needed(self, name: str) -> None:
        """到达即打断的输入：补一次取消。桥侧已就地停下动作，这里只是兜底。"""
        if name not in interrupt_types() or self._client is None:
            return
        if self._interrupt_blocked or self._interrupt_busy:
            return
        self._interrupt_busy = True
        client = self._client

        def work():
            try:
                client.call("cancel", {})
            except Exception as e:
                # 桥没连上时每次事件都会失败，压制到重新进入世界为止
                self._interrupt_blocked = True
                logger.warning(f"[PlaytogetherSession] interrupt failed ({name}): {e}")
            finally:
                self._interrupt_busy = False

        threading.Thread(target=work, daemon=True).start()

    def _probe_hold(self) -> None:
        """端点挂起定期放行一次：端点恢复后不靠用户说话也能继续。"""
        if not self._model_hold:
            self._probe_ticks = 0
            return
        self._probe_ticks += 1
        if self._probe_ticks < _PROBE_TICKS:
            return
        self._probe_ticks = 0
        logger.debug("[PlaytogetherSession] model hold probe")
        self.set_model_hold(False)

    def tick(self) -> float:
        """定时推进一次，返回距下次推进的秒数；收场条件命中则先结束会话。"""
        if not self._active:
            return 0.0
        if self._model_hold:
            self._probe_hold()
        if self._adapter is None:
            self.pump()
            return 0.0
        try:
            rhythm = self._adapter.rhythm()
        except Exception as e:
            logger.warning(f"[PlaytogetherSession] rhythm failed: {e}")
            rhythm = None
        look = rhythm or {}
        # 能不能动手每轮重问一次
        self.set_game_hold(self._adapter.hold_note(rhythm))
        reason = self._adapter.terminal(look)
        if reason:
            self.end(reason=reason)
            return 0.0
        self._refresh_notice(look)
        self._maybe_self_start(look)
        self.pump()
        delay = self._adapter.next_delay(look)
        if self._game_hold:
            # 挂起时缩短重问间隔
            delay = min(delay, _HOLD_POLL_S)
        if self._drive_first_due is not None:
            # 首轮待办比常规间隔近时按它算，否则 5 秒会被拖到下一个周期
            delay = min(delay, self.next_wake())
        return delay

    def _maybe_self_start(self, rhythm: dict) -> None:
        """到点自己找事做；事件高峰期间退避且不补跑，连续自驱让间隔翻倍。"""
        adapter = self._adapter
        if adapter is None:
            return
        if self.hold or self._busy:
            self._drive_deferred = self._busy
            return
        self._drive_deferred = False
        if self._inbox.urgent_pending(PRIORITY_EVENT):
            return
        base = adapter.self_start_interval(rhythm)
        if base <= 0 or not adapter.self_start_ready(rhythm):
            return
        now = self._now()
        if self._drive_first_due is not None:
            # 首轮只等一个固定短延迟，不走翻倍周期
            if now < self._drive_first_due:
                return
        else:
            gap = min(adapter.self_start_max_interval(), base * (2 ** self._drive_level))
            if self._last_drive_at is not None and now - self._last_drive_at < gap:
                return
        prompt = (adapter.self_start_prompt(rhythm) or "").strip()
        if not prompt:
            return
        self._drive_first_due = None
        self._last_drive_at = now
        self._drive_level += 1
        self.push("self_start", prompt)

    def _refresh_notice(self, rhythm: dict) -> None:
        """让游戏刷新自持状态，已结束的部分交给计划表提示复核。"""
        adapter = self._adapter
        if adapter is None:
            return
        try:
            closed = adapter.sync(rhythm, self._now()) or []
        except Exception as e:
            logger.warning(f"[PlaytogetherSession] sync failed: {e}")
            return
        self._plan.note_cleared(closed)

    def snapshot(self) -> dict:
        """面板用的只读快照。"""
        return {
            "active": self._active,
            "busy": self._busy,
            "hold": self.hold,
            "inbox": self._inbox.snapshot(),
            "drive": {
                "level": self._drive_level,
                "deferred": self._drive_deferred,
                "since_last": None if self._last_drive_at is None
                else round(self._now() - self._last_drive_at, 1),
            },
            "plan": self._plan.snapshot(),
        }
