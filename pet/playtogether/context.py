"""上下文隔离：会话切换、投影配额与启动恢复。

游戏会话的历史由事件日志投影，`EventStore` 已按 `session_id` 隔离事件，
因此切换会话即可获得独立窗口，不需要新造上下文池。
"""

import logging
import time

from pet.brain.projection import Budget
from pet.config import config

logger = logging.getLogger(__name__)

# 桌面会话 id 与游戏会话 id 的配对键
PARENT_KEY = "playtogether_parent"
ACTIVE_KEY = "playtogether_active"

# 工具组配额占对话条数的比例，桌面用；游戏会话显式传值，不派生
_GROUP_RATIO = 0.4


def game_budget() -> Budget:
    """游戏会话的投影配额。

    `max_groups` 显式传值：`_Item.text()` 对工具组只返回 aside 文本，不计参数与结果，
    按 `0.4` 派生会低估 token，可能直接触发供应商 400。
    """
    max_entries = config.PLAY_CONTEXT_ENTRIES
    return Budget(
        max_entries=max_entries,
        max_groups=config.PLAY_CONTEXT_GROUPS,
        max_tokens=config.PLAY_CONTEXT_TOKENS,
        max_summaries=max(1, int(max_entries * _GROUP_RATIO)),
    )


def enter_session(store) -> str:
    """进入游戏会话：记下桌面会话 id，切到新的游戏会话。返回游戏会话 id。"""
    parent = store.current_session_id()
    store.meta_set(PARENT_KEY, parent)
    game_id = store.new_session()
    store.meta_set(ACTIVE_KEY, game_id)
    logger.info(f"[playtogether] session {game_id} entered, parent {parent}")
    return game_id


def leave_session(store) -> str:
    """离开游戏会话：切回桌面会话并清掉 active 键。返回桌面会话 id。"""
    parent = store.meta_get(PARENT_KEY)
    desktop_id = parent or store.new_session()
    store.meta_set("current_session", desktop_id)
    store.meta_set(ACTIVE_KEY, "")
    logger.info(f"[playtogether] session left, back to {desktop_id}")
    return desktop_id


def recover_on_startup(store) -> str | None:
    """启动恢复：上次未正常收场时切回桌面会话。

    只有 `ACTIVE_KEY` 非空才说明上个进程停在游戏会话里。返回切回的会话 id，
    没有需要恢复的则返回 None。
    """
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

_SUMMARY_PROMPT = """你在把一段游戏陪玩记录压缩成一条摘要，供之后聊天时回忆。

要求：
- 三到五句话，写清玩了什么、做了什么、和主人有什么互动
- 只写记录里出现过的事实，不要补充推测
- 用第三人称叙述，不要写「你」「用户」这类称呼

只输出摘要正文，不要任何标题或标签。"""


def flatten_events(events: list) -> str:
    """把游戏会话事件摊平成文本，供摘要调用。"""
    lines = []
    for event in events:
        kind = event.type
        payload = event.payload or {}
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


def write_summary(store, game_session_id: str, desktop_session_id: str,
                  gateway, build_messages) -> bool:
    """摊平游戏会话事件，交一次模型调用，把摘要写回桌面会话。

    跳过条件与会话时长由调用方判断；这里只管摊平、调用与写回。
    失败或结果为空则不写，返回 False。
    """
    events = store.load(session_id=game_session_id)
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


class SessionFinisher:
    """结束会话的编排：主线程释放，后台补摘要。

    `end` 由 `pump()` 在主线程执行，同步调模型会冻结界面，因此摘要放在
    `run_in_background` 里跑，且失败不影响收场。
    """

    def __init__(self, store, gateway, run_in_background, close_bridge=None,
                 clock=None, skip_under_s: float = SKIP_UNDER_S):
        self._store = store
        self._gateway = gateway
        self._run_in_background = run_in_background
        self._close_bridge = close_bridge or (lambda: None)
        self._clock = clock or time.monotonic
        self._skip_under_s = skip_under_s
        self._started_at = 0.0
        self._game_id = ""

    def mark_started(self, game_session_id: str) -> None:
        """进入会话时记下起点，供时长跳过条件使用。"""
        self._game_id = game_session_id
        self._started_at = self._clock()

    def finish(self, reason: str = "") -> None:
        """第 2 步起：关桥、切回桌面会话、把摘要派到后台。"""
        game_id = self._game_id
        self._game_id = ""
        self._close_bridge()
        desktop_id = leave_session(self._store)
        self._store.meta_set(ACTIVE_KEY, "")
        if not game_id or self._too_short():
            return
        self._run_in_background(
            lambda: self._write_summary(game_id, desktop_id, reason))

    def _too_short(self) -> bool:
        return (self._clock() - self._started_at) < self._skip_under_s

    def _write_summary(self, game_id: str, desktop_id: str, reason: str) -> None:
        """第 3、4 步：摊平事件、调模型、写回桌面会话。"""
        try:
            write_summary(self._store, game_id, desktop_id, self._gateway, summary_messages)
        except Exception as e:
            logger.warning(f"[playtogether] summary failed ({reason}): {e}")
