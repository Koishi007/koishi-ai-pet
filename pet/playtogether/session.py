"""会话内核：`Run`、`Hold`、单推进点 `pump()`。

内核不含 Qt，也不导入 `host`。线程约束由宿主保证：`pump()` 只在单一线程执行，
异步回调经注入的 `dispatch(callable)` 回到该线程。`schedule(delay, callable)`
用于调用间隔的闭环，实现由宿主决定。
"""

import logging
import time
from dataclasses import dataclass
from enum import Enum

from pet.config import config
from pet.playtogether.inbox import Inbox
from pet.playtogether.output import parse
from pet.playtogether.prompts import build_system_prompt
from pet.playtogether.types import clear_on_interrupt_types, lookup

logger = logging.getLogger(__name__)


class Phase(Enum):
    """run 的当前步：调模型，或跑一批工具。"""
    MODEL = "model"
    TOOLS = "tools"


@dataclass
class Run:
    """一次决策的推进单元；`run is None` 即闲。"""
    id: int
    phase: Phase
    retried: bool = False


class Hold(Enum):
    """停摆原因；`None` 即没有停摆。"""
    DEAD = "dead"                     # 桥报告角色死亡，等重生
    DISCONNECTED = "disconnected"     # 桥断线且仍在重连
    BLOCKED = "blocked"               # 模型端点不可用
    FAILED = "failed"                 # 调用失败且不再重试


# 身体不在时，别的停牌无意义
_MOBILITY = (Hold.DEAD, Hold.DISCONNECTED)

# 用户说话与急件能解除的停牌
_USER_RELEASABLE = (Hold.BLOCKED, Hold.FAILED)

# 桥上报即收场的事件：控制面消失或重连用尽
_BRIDGE_FATAL = ("bridge_give_up", "bridge_gone")


class GameSession:
    """实时陪玩会话，与会话同生命周期。

    会话是否存活由 `has_active_session()` 回答，与 `GAME.has_active_session()` 同形。
    """

    def __init__(self, dispatch=None, schedule=None, inbox=None, level=None,
                 min_turn_gap_ms=None, now=None, speak=None, show_emotion=None,
                 finish=None):
        self._dispatch = dispatch or (lambda fn: fn())
        self._schedule = schedule or (lambda delay, fn: None)
        self._now = now or time.monotonic
        self._speak = speak or (lambda text: None)
        self._show_emotion = show_emotion or (lambda name: None)
        self._finish = finish or (lambda reason: None)
        self._llm = None
        self._observe = None
        self._record = None
        self._inbox = inbox if inbox is not None else Inbox(cap=config.PLAY_INBOX_CAP)
        self._level = config.PLAY_INITIATIVE if level is None else level
        self._min_turn_gap_ms = (
            config.PLAY_MIN_TURN_GAP_MS if min_turn_gap_ms is None else min_turn_gap_ms)

        self._run: Run | None = None
        self._hold: Hold | None = None
        self._hold_reason = ""
        self._pumping = False
        self._again = False
        self._next_run_id = 1
        self._last_turn_at = 0.0
        self._active = False
        self._gap_pending = False
        self._game_id = ""
        self._process = None
        self._client = None

    @property
    def hold(self) -> Hold | None:
        return self._hold

    @property
    def run(self) -> Run | None:
        return self._run

    @property
    def inbox(self) -> Inbox:
        return self._inbox

    def has_active_session(self) -> bool:
        """会话是否在运行；生命周期由持有者开关。"""
        return self._active

    def start(self) -> None:
        """建立会话：此后队列可推进。"""
        self._active = True
        self._hold = None
        self._hold_reason = ""

    def attach(self, game_id: str, process=None, client=None) -> None:
        """接上桥与游戏：记下持有物，注册事件回调后开始推进。"""
        self._game_id = game_id
        self._process = process
        self._client = client
        if client is not None:
            client.on_event = self.on_bridge_event
        self.start()

    @property
    def client(self):
        return self._client

    @property
    def process(self):
        return self._process

    def bind(self, speak=None, show_emotion=None, finish=None,
             llm=None, observe=None, record=None) -> None:
        """注入外部依赖；未传的项保持原值。装配入口调用一次。"""
        if speak is not None:
            self._speak = speak
        if show_emotion is not None:
            self._show_emotion = show_emotion
        if finish is not None:
            self._finish = finish
        if llm is not None:
            self._llm = llm
        if observe is not None:
            self._observe = observe
        if record is not None:
            self._record = record

    def set_hold(self, hold: Hold | None, reason: str = "") -> None:
        """置停牌；`DEAD` 与 `DISCONNECTED` 不会被可解除档覆盖。"""
        if hold is not None and self._hold in _MOBILITY and hold not in _MOBILITY:
            return
        self._hold = hold
        self._hold_reason = reason if hold is not None else ""
        if hold is not None:
            logger.info(f"[GameSession] hold={hold.value} {reason}")
            self._run = None

    def push(self, type: str, text: str, urgent: bool = False):
        """入队一条输入；急件解除可被用户解除的停牌。

        投递后不自动推进：调用方在主线程调 `pump()`。
        """
        entry = self._inbox.push(type, text, urgent=urgent)
        if entry.urgent and self._hold in _USER_RELEASABLE:
            self.set_hold(None)
        return entry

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
        finally:
            self._pumping = False

    def _step(self) -> bool:
        """走一步；返回 True 表示这一圈还有进展，值得再看一眼。"""
        if not self._active:
            return False
        if self._run is not None:
            return False
        if self._hold not in _MOBILITY and self._hold is None and self._can_start_run():
            self._start_run()
            return True
        return self._run_controls()

    def _can_start_run(self) -> bool:
        if not self._inbox.ripeness(self._now(), self._level).ripe:
            return False
        if self._turn_gap_elapsed():
            self._gap_pending = False
            return True
        self._schedule_gap_recheck()
        return False

    def _turn_gap_elapsed(self) -> bool:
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

    def _start_run(self) -> None:
        """开一轮：记下时间供间隔闭环，把单步派发出去。"""
        self._last_turn_at = self._now()
        run = Run(id=self._next_run_id, phase=Phase.MODEL)
        self._next_run_id += 1
        self._run = run
        logger.info(f"[GameSession] run {run.id} start")
        run_id = run.id
        self._dispatch(lambda: self._run_model_step(run_id))

    def _run_controls(self) -> bool:
        """执行墙上的控制条目；没有执行任何一条返回 False。"""
        entries = self._inbox.take_controls()
        if not entries:
            return False
        for entry in entries:
            self._handle_control(entry)
        return True

    def _handle_control(self, entry) -> None:
        logger.info(f"[GameSession] control {entry.type}")
        if entry.type == "end":
            self.end(reason="user")

    def end(self, reason: str = "") -> None:
        """结束会话：先让界面恢复，再补记录。

        第 1、2 步在主线程：作废在飞调用、释放桥、清队列。第 3、4 步交给注入的
        `finish(reason)`，它负责切回桌面会话并在后台生成摘要。
        摘要在主线程做会冻结界面，因此不在这里同步调用模型。
        """
        if not self._active and self._run is None:
            return
        logger.info(f"[GameSession] end {reason}")
        self._run = None
        self._hold = None
        self._hold_reason = ""
        self._active = False
        self._gap_pending = False
        self._inbox.clear_types(*clear_on_interrupt_types())
        self._inbox.clear_all()
        self._release_bridge()
        self._finish(reason)

    def shutdown(self) -> None:
        """进程退出：跳过摘要，作废在飞调用、释放桥并停用会话。"""
        self._run = None
        self._hold = None
        self._hold_reason = ""
        self._active = False
        self._gap_pending = False
        self._inbox.clear_all()
        self._release_bridge()

    def _release_bridge(self) -> None:
        """断开 WS 客户端并关掉桥子进程；先解绑事件回调，避免关闭期间仍有事件入队。"""
        client, self._client = self._client, None
        process, self._process = self._process, None
        if client is not None:
            client.on_event = None
            try:
                client.stop()
            except Exception as e:
                logger.warning(f"[GameSession] client stop failed: {e}")
        if process is not None:
            try:
                process.stop()
            except Exception as e:
                logger.warning(f"[GameSession] bridge stop failed: {e}")

    def _run_model_step(self, run_id: int) -> None:
        """一次调用的单步：取件、注入、调模型。

        取件在这里发生，因此单步结束后队列熟度不再成立，`pump` 的循环必然收敛。
        """
        if not self._owns(run_id):
            return
        answer_due = self._inbox.wants_answer()
        entries = self._inbox.take_for_call(answer_due)
        note = self._inbox.take_dropped_note()
        self.call_model(run_id, entries, note)

    def call_model(self, run_id: int, entries: list, note: str | None) -> None:
        """把取到的条目交给模型：拼上下文、解析输出、落地。

        没有接注入的模型时只结算，便于内核独立测试。
        """
        if self._llm is None:
            self._settle_run(run_id)
            return
        try:
            messages = self._build_messages(entries, note)
            content = self._llm(messages, None)
        except Exception as e:
            logger.warning(f"[GameSession] call failed: {e}")
            self.on_call_failed(run_id)
            return
        output = parse(content)
        self.apply_output(output)
        self._record_turn(output)
        self._settle_run(run_id)

    def _build_messages(self, entries: list, note: str | None) -> list:
        """系统提示 + 实时场面 + 本批条目。系统前缀逐轮不变。"""
        scene = ""
        if self._observe is not None:
            try:
                observation = self._observe()
                scene = observation.get("scene") or ""
            except Exception as e:
                logger.warning(f"[GameSession] observe failed: {e}")
        user_parts = [part for part in (scene,) if part]
        for entry in entries:
            user_parts.append(entry.text)
        if note:
            user_parts.append(note)
        return [
            {"role": "system", "content": build_system_prompt(self._game_id or "游戏")},
            {"role": "user", "content": "\n".join(user_parts) or "（暂无新事件）"},
        ]

    def _record_turn(self, output) -> None:
        """把本轮输出写进事件日志；会话已结束时丢弃。"""
        if not self._active:
            return
        recorder = self._record
        if recorder is None:
            return
        try:
            recorder(output)
        except Exception as e:
            logger.warning(f"[GameSession] record turn failed: {e}")

    def apply_output(self, output) -> None:
        """落地一次游戏会话输出：台词与表情。

        台词不走 `TOOL_CTX.speech`：那里无条件发信号，拦不住迟到的台词。
        这里在发出前查会话是否仍在运行。
        """
        if not self._active:
            return
        speech = getattr(output, "speech", None)
        if speech:
            self._speak(speech)
        emotion = getattr(output, "emotion", None)
        if emotion:
            self._show_emotion(emotion)

    def _settle_run(self, run_id: int) -> None:
        """一轮结束：清 run，并按需补一次间隔唤醒。"""
        if not self._owns(run_id):
            return
        self._run = None
        if self._inbox.wants_answer() and not self._turn_gap_elapsed():
            self._schedule_gap_recheck()

    def _owns(self, run_id: int) -> bool:
        """回调是否仍属于当前 run；取消靠 id，不靠令牌对象。"""
        return self._run is not None and self._run.id == run_id

    def on_call_failed(self, run_id: int) -> None:
        """调用失败：同一 run 先重试一次，再进 `FAILED`。"""
        if not self._owns(run_id):
            return
        if not self._run.retried:
            self._run.retried = True
            self._run.phase = Phase.MODEL
            self._dispatch(lambda: self._run_model_step(run_id))
            return
        self._run = None
        self.set_hold(Hold.FAILED, "调用失败")

    def on_bridge_event(self, name: str, payload: dict) -> None:
        """桥推送的事件入口，可能在 WS 读线程被调用。

        先经 `dispatch` 回到主线程再入队，内核字段因此只在一条线程上被读写。
        """
        self._dispatch(lambda: self._accept_bridge_event(name, payload))

    def _accept_bridge_event(self, name: str, payload: dict) -> None:
        if not self._active:
            return
        if name == "ready":
            return
        if name == "disconnected":
            self.set_hold(Hold.DISCONNECTED, "断线重连中")
            return
        if name == "spawn":
            if self._hold is Hold.DISCONNECTED:
                self.set_hold(None)
            return
        if name in _BRIDGE_FATAL:
            self.end(reason=name)
            return
        if name == "death":
            self.set_hold(Hold.DEAD, "角色死亡")
        elif name == "respawn" and self._hold is Hold.DEAD:
            self.set_hold(None)
        text = payload.get("headline") or payload.get("text") or name
        urgent = bool(payload.get("urgent"))
        try:
            self.push(name, str(text), urgent=urgent)
        except KeyError:
            logger.warning(f"[GameSession] 未登记的游戏事件被丢弃：{name}")
            return
        self.pump()

    def has_work(self) -> bool:
        """队列里还有可取的东西吗；宿主据此决定是否值得再唤醒。"""
        return self._inbox.wants_answer() or bool(self._inbox.next_controls())

    def snapshot(self) -> dict:
        """面板用的只读快照。"""
        return {
            "active": self._active,
            "hold": self._hold.value if self._hold else "",
            "hold_reason": self._hold_reason,
            "phase": self._run.phase.value if self._run else "",
            "inbox": self._inbox.snapshot(),
        }
