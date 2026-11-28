"""上下文隔离：会话切换、投影配额与启动恢复。

游戏会话的历史由事件日志投影，`EventStore` 已按 `session_id` 隔离事件，
因此切换会话即可获得独立窗口，不需要新造上下文池。
"""

import logging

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
