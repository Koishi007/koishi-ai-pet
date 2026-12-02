"""会话窗口：进入与离开游戏会话、启动恢复、会话内滚动摘要与结束摘要写回。事件按 `session_id` 隔离，切会话即切窗口。"""
import logging
import time

from pet.brain.projection import superseded_results, uncovered_events

logger = logging.getLogger(__name__)

# 桌面会话 id 与游戏会话 id 的配对键
PARENT_KEY = "playtogether_parent"
ACTIVE_KEY = "playtogether_active"


def _write_note(store, session_id: str, text: str) -> None:
    """往指定会话写一条 system_note；失败只告警。"""
    if store is None or not getattr(store, "available", False) or not session_id:
        return
    try:
        store.append("system_note", {"text": text}, session_id=session_id)
    except Exception as e:
        logger.warning(f"[playtogether] write session note failed: {e}")


def start_text(label: str) -> str:
    """开局通知的正文。"""
    return f"开始一起玩{label}" if label else "开始一起玩"


def end_text(label: str, duration_s: float | None = None) -> str:
    """收场通知的正文；有时长时带上。"""
    head = f"一起玩{label}结束" if label else "一起玩结束"
    if duration_s is None or duration_s < 60:
        return head
    return f"{head}，一共 {int(duration_s // 60)} 分钟"


def enter_session(store, label: str = "") -> str:
    """进入游戏会话：记下桌面会话 id，切到新的游戏会话。两个会话都写开局通知。

    返回游戏会话 id。
    """
    parent = store.current_session_id()
    store.meta_set(PARENT_KEY, parent)
    playtogether_id = store.new_session()
    store.meta_set(ACTIVE_KEY, playtogether_id)
    note = start_text(label)
    _write_note(store, parent, note)
    _write_note(store, playtogether_id, note)
    logger.info(f"[playtogether] session {playtogether_id} entered, parent {parent}")
    return playtogether_id


def leave_session(store, label: str = "", duration_s: float | None = None) -> str:
    """离开游戏会话：切回桌面会话并清掉 active 键。两个会话都写收场通知。

    返回桌面会话 id。
    """
    parent = store.meta_get(PARENT_KEY)
    active = store.meta_get(ACTIVE_KEY)
    desktop_id = parent or store.new_session()
    if active:
        note = end_text(label, duration_s)
        _write_note(store, active, note)
        _write_note(store, desktop_id, note)
    store.meta_set("current_session", desktop_id)
    store.meta_set(ACTIVE_KEY, "")
    logger.info(f"[playtogether] session left, back to {desktop_id}")
    return desktop_id


def recover_on_startup(store) -> str | None:
    """启动恢复：上次未正常收场时切回桌面会话，返回切回的会话 id。"""
    active = store.meta_get(ACTIVE_KEY)
    if not active:
        return None
    parent = store.meta_get(PARENT_KEY)
    if parent:
        store.meta_set("current_session", parent)
    store.meta_set(ACTIVE_KEY, "")
    logger.warning(f"[playtogether] recovered stale session {active} -> {parent}")
    return parent


# 摘要：会话短于该时长不写，工具结果逐条截断到该字符数
SKIP_UNDER_S = 120
_TOOL_RESULT_LIMIT = 2000

_SUMMARY_PROMPT = """你在把一段一起玩游戏的记录压缩成一条摘要，供之后聊天时回忆。

要求：
- 三到五句话，写清玩了什么、做了什么、和主人有什么互动
- 只写记录里出现过的事实，不要补充推测
- 用第三人称叙述，不要写「你」「用户」这类称呼

只输出摘要正文，不要任何标题或标签。"""


def flatten_events(events: list) -> str:
    """把游戏会话事件摊平成文本，供摘要调用。"""
    stale = superseded_results(events)
    lines = []
    for event in events:
        kind = event.type
        payload = event.payload or {}
        if event.seq in stale:
            continue
        text = (payload.get("text") or payload.get("summary")
                or payload.get("brief") or "").strip()
        if not text:
            continue
        if kind == "user_msg":
            lines.append(f"[User] {text}")
        elif kind == "assistant_turn":
            lines.append(f"[Assistant] {text}")
        elif kind == "tool_result":
            lines.append(f"[Tool result] {text[:_TOOL_RESULT_LIMIT]}")
        else:
            lines.append(f"[{kind}] {text}")
    return "\n".join(lines)


def write_summary(store, playtogether_session_id: str, desktop_session_id: str,
                  gateway, build_messages) -> bool:
    """摊平游戏会话事件，交一次模型调用，把摘要写回桌面会话；失败不写，返回 False。"""
    events = store.load(session_id=playtogether_session_id)
    transcript = flatten_events(events)
    if not transcript.strip():
        return False
    try:
        reply = gateway.complete(build_messages(transcript), max_tokens=512)
    except Exception as e:
        logger.warning(f"[playtogether] summary call failed: {e}")
        return False
    text = (getattr(reply, "content", "") or "").strip()
    if not text:
        return False
    store.append("summary", {"text": text}, session_id=desktop_session_id)
    logger.info(f"[playtogether] summary written to {desktop_session_id}")
    return True


def summary_messages(transcript: str) -> list:
    """摘要调用的 messages。"""
    return [
        {"role": "system", "content": _SUMMARY_PROMPT},
        {"role": "user", "content": transcript},
    ]


# 滚动摘要：未覆盖事件攒到该条数时压一次；每次压掉最旧的一段，留最近若干条不压
ROLLUP_TRIGGER_EVENTS = 40
ROLLUP_KEEP_TAIL = 10


def rollup_items(store, session_id: str,
                 trigger: int = ROLLUP_TRIGGER_EVENTS,
                 keep_tail: int = ROLLUP_KEEP_TAIL) -> tuple[list, tuple] | None:
    """取一段待压缩的事件；不足 trigger 返回 None。

    返回 (事件列表, 覆盖区间)。留最近 `keep_tail` 条不压，正在进行的工具组不拆。
    """
    if store is None or not getattr(store, "available", False) or not session_id:
        return None
    events = store.load(session_id=session_id)
    pending = uncovered_events(events)
    if len(pending) < trigger:
        return None
    head = pending[:-keep_tail] if keep_tail else pending
    head = _drop_tail_groups(head)
    if not head:
        return None
    return head, (head[0].seq, head[-1].seq)


def _drop_tail_groups(events: list) -> list:
    """去掉末尾未闭合的工具组，避免摘要切断一次调用的记录。"""
    if not events:
        return events
    calls: dict[str, int] = {}
    for event in events:
        if event.type == "tool_call" and event.group_id:
            calls[event.group_id] = calls.get(event.group_id, 0) + 1
        elif event.type == "tool_result" and event.group_id:
            calls[event.group_id] = calls.get(event.group_id, 0) - 1
    incomplete = {gid for gid, count in calls.items() if count > 0}
    if not incomplete:
        return events
    kept = []
    for event in events:
        if event.group_id in incomplete:
            break
        kept.append(event)
    return kept


def write_rollup(store, session_id: str, events: list, covers: tuple,
                 gateway, run_in_background=None) -> bool:
    """把一段事件压成摘要写回本会话；原文由 `covers` 在投影时隐藏。"""
    transcript = flatten_events(events)
    if not transcript.strip():
        return False

    def work():
        try:
            reply = gateway.complete(summary_messages(transcript), max_tokens=512)
        except Exception as e:
            logger.warning(f"[playtogether] rollup call failed: {e}")
            return
        text = (getattr(reply, "content", "") or "").strip()
        if not text:
            return
        try:
            store.append("summary", {"text": text}, session_id=session_id,
                         refs={"covers": [int(covers[0]), int(covers[1])]})
            logger.info(f"[playtogether] rollup written, covers {covers}")
        except Exception as e:
            logger.warning(f"[playtogether] rollup write failed: {e}")

    if run_in_background is not None:
        run_in_background(work)
    else:
        work()
    return True


class SessionFinisher:
    """结束会话的编排：主线程释放，摘要派到后台。"""

    def __init__(self, store, gateway, run_in_background,
                 clock=None, skip_under_s: float = SKIP_UNDER_S):
        self._store = store
        self._gateway = gateway
        self._run_in_background = run_in_background
        self._clock = clock or time.monotonic
        self._skip_under_s = skip_under_s
        self._started_at = 0.0
        self._started = False
        self._playtogether_id = ""
        self._label = ""

    def set_label(self, label: str) -> None:
        """游戏名，写进开局与收场的通知正文。"""
        self._label = label

    def mark_started(self, playtogether_session_id: str) -> None:
        """进入会话时记下起点，供时长跳过条件使用。"""
        self._playtogether_id = playtogether_session_id
        self._started_at = self._clock()
        self._started = True

    def finish(self, reason: str = "") -> None:
        """切回桌面会话，把摘要派到后台。"""
        playtogether_id = self._playtogether_id
        self._playtogether_id = ""
        desktop_id = leave_session(self._store, self._label, self.elapsed_s())
        if not playtogether_id or self._too_short():
            return
        self._run_in_background(
            lambda: self._write_summary(playtogether_id, desktop_id, reason))

    def elapsed_s(self) -> float:
        """本局已进行的秒数；没记过起点返回 0。"""
        if not self._started:
            return 0.0
        return self._clock() - self._started_at

    def _too_short(self) -> bool:
        return self.elapsed_s() < self._skip_under_s

    def _write_summary(self, playtogether_id: str, desktop_id: str, reason: str) -> None:
        """摊平事件、调模型、写回桌面会话。"""
        try:
            write_summary(self._store, playtogether_id, desktop_id, self._gateway, summary_messages)
        except Exception as e:
            logger.warning(f"[playtogether] summary failed ({reason}): {e}")
