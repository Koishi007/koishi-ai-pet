"""会话窗口：进入与离开游戏会话、启动恢复、会话内滚动摘要与结束摘要写回。事件按 `session_id` 隔离，切会话即切窗口。"""
import logging
import time

from pet.brain.projection import summary_candidates
from pet.brain.summary import append_summary, next_batch

logger = logging.getLogger(__name__)

# 桌面会话 id 与游戏会话 id 的配对键
PARENT_KEY = "playtogether_parent"
ACTIVE_KEY = "playtogether_active"
# 游戏会话 id 持久保存，下一局接着用同一条历史
GAME_KEY = "playtogether_session"
# 当前这一局的摘要起点；正常收场写完摘要就清掉，崩溃时留到下一局一并压
ROUND_KEY = "playtogether_round_start"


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
    """进入游戏会话，返回游戏会话 id；两个会话都写开局通知。"""
    parent = store.current_session_id()
    store.meta_set(PARENT_KEY, parent)
    playtogether_id = store.meta_get(GAME_KEY)
    if playtogether_id:
        store.meta_set("current_session", playtogether_id)
    else:
        playtogether_id = store.new_session()
        store.meta_set(GAME_KEY, playtogether_id)
    store.meta_set(ACTIVE_KEY, playtogether_id)
    note = start_text(label)
    _write_note(store, parent, note)
    _write_note(store, playtogether_id, note)
    logger.info(f"[playtogether] session {playtogether_id} entered, parent {parent}")
    return playtogether_id


def leave_session(store, label: str = "", duration_s: float | None = None) -> str:
    """离开游戏会话，返回桌面会话 id；两个会话都写收场通知。"""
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
    # 桌面会话 id 丢了就新开一个，不能让当前会话停在游戏会话上
    parent = store.meta_get(PARENT_KEY) or store.new_session()
    store.meta_set("current_session", parent)
    store.meta_set(ACTIVE_KEY, "")
    logger.warning(f"[playtogether] recovered stale session {active} -> {parent}")
    return parent


# 摘要：会话短于该时长不写
SKIP_UNDER_S = 120

# 会话摘要另存一条记忆：类别 event，L2，importance 3
SUMMARY_MEMORY_IMPORTANCE = 3
SUMMARY_MEMORY_LEVEL = "L2"

_SUMMARY_PROMPT = """你在把一段一起玩游戏的记录压缩成一条摘要，供之后聊天时回忆。

要求：
- 三到五句话，写清玩了什么、做了什么、和用户有什么互动
- 只写记录里出现过的事实，不要补充推测
- 用第三人称叙述，不要写「你」「用户」这类称呼

只输出摘要正文，不要任何标题或标签。"""


def session_transcript(events: list) -> str:
    """整场会话的摘要用文本：已压过的摘要正文 + 还没压的对话。"""
    lines = [event.payload["text"] for event in events
             if event.type == "summary" and event.payload.get("text")]
    lines.extend(f"[{role}] {text}"
                 for role, text, _ in summary_candidates(events, include_tools=True))
    return "\n".join(lines)


def write_summary(store, playtogether_session_id: str, desktop_session_id: str,
                  gateway, build_messages, start_seq: int = 0,
                  memory_store=None) -> bool:
    """摊平本局事件，交一次模型调用，把摘要写回桌面会话；失败返回 False。"""
    events = [event for event in store.load(session_id=playtogether_session_id)
              if event.seq > start_seq]
    transcript = session_transcript(events)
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
    append_summary(store, desktop_session_id, text)
    logger.info(f"[playtogether] summary written to {desktop_session_id}")
    save_summary_memory(memory_store, text)
    return True


def save_summary_memory(memory_store, text: str) -> None:
    """会话摘要另记一条 event 记忆；写失败只记日志。"""
    if memory_store is None:
        return
    try:
        memory_store.save(category="event", content=text,
                          keywords=memory_store.extract_keywords(text),
                          importance=SUMMARY_MEMORY_IMPORTANCE,
                          level=SUMMARY_MEMORY_LEVEL)
    except Exception as e:
        logger.warning(f"[playtogether] summary memory failed: {e}")


def summary_messages(transcript: str) -> list:
    """摘要调用的 messages。"""
    return [
        {"role": "system", "content": _SUMMARY_PROMPT},
        {"role": "user", "content": transcript},
    ]


def rollup_items(store, session_id: str, *, keep: int,
                 trigger: int) -> tuple[list, tuple] | None:
    """取一段待压缩的对话；不足 trigger 返回 None。返回 (行列表, 覆盖区间)。"""
    return next_batch(store, session_id, trigger=trigger, keep=keep,
                      include_tools=True)


def write_rollup(store, session_id: str, lines: list, covers: tuple,
                 gateway, run_in_background=None, on_done=None) -> bool:
    """把一段对话压成摘要写回本会话；原文由 `covers` 在投影时隐藏。返回 True 时 `on_done` 必被调用一次。"""
    transcript = "\n".join(lines)
    if not transcript.strip():
        return False

    def work():
        try:
            _compress(store, session_id, transcript, covers, gateway)
        finally:
            if on_done is not None:
                on_done()

    if run_in_background is not None:
        run_in_background(work)
    else:
        work()
    return True


def _compress(store, session_id: str, transcript: str, covers: tuple, gateway) -> bool:
    """调一次模型并写回摘要；调用或写回失败只记日志。"""
    try:
        reply = gateway.complete(summary_messages(transcript), max_tokens=512)
    except Exception as e:
        logger.warning(f"[playtogether] rollup call failed: {e}")
        return False
    text = (getattr(reply, "content", "") or "").strip()
    if not text:
        return False
    try:
        append_summary(store, session_id, text, covers)
    except Exception as e:
        logger.warning(f"[playtogether] rollup write failed: {e}")
        return False
    logger.info(f"[playtogether] rollup written, covers {covers}")
    return True


class SessionFinisher:
    """结束会话的编排：主线程释放，摘要派到后台。"""

    def __init__(self, store, gateway, run_in_background,
                 clock=None, skip_under_s: float = SKIP_UNDER_S, memory_store=None):
        self._store = store
        self._gateway = gateway
        self._run_in_background = run_in_background
        self._clock = clock or time.monotonic
        self._skip_under_s = skip_under_s
        self._memory_store = memory_store
        self._started_at = 0.0
        self._started = False
        self._playtogether_id = ""
        self._start_seq = 0
        self._label = ""

    def set_label(self, label: str) -> None:
        """游戏名，写进开局与收场的通知正文。"""
        self._label = label

    def mark_started(self, playtogether_session_id: str) -> None:
        """进入会话时定下摘要起点；上一局没正常收场就沿用它的起点，两局并进同一条摘要。"""
        self._playtogether_id = playtogether_session_id
        saved = self._store.meta_get(ROUND_KEY)
        if saved:
            try:
                self._start_seq = int(saved)
            except ValueError:
                self._start_seq = int(self._store.last_seq(playtogether_session_id) or 0)
        else:
            self._start_seq = int(self._store.last_seq(playtogether_session_id) or 0)
            self._store.meta_set(ROUND_KEY, str(self._start_seq))
        self._started_at = self._clock()
        self._started = True

    def finish(self, reason: str = "") -> None:
        """切回桌面会话，把摘要派到后台。"""
        playtogether_id = self._playtogether_id
        self._playtogether_id = ""
        desktop_id = leave_session(self._store, self._label, self.elapsed_s())
        if not playtogether_id or self._too_short():
            self._store.meta_set(ROUND_KEY, "")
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
        """摊平事件、调模型、写回桌面会话；写成功才清这一局的起点。"""
        try:
            written = write_summary(self._store, playtogether_id, desktop_id, self._gateway,
                                    summary_messages, start_seq=self._start_seq,
                                    memory_store=self._memory_store)
        except Exception as e:
            logger.warning(f"[playtogether] summary failed ({reason}): {e}")
            return
        if written:
            self._store.meta_set(ROUND_KEY, "")
