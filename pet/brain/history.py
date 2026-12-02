"""历史投影：读事件日志、回读 artifact 参数、投影成消息。桌面与游戏共用同一套流程。"""

import logging

from pet.brain.projection import Budget, Profile, project
from pet.config import config

logger = logging.getLogger(__name__)


def hydrate_call_args(store, events: list) -> None:
    """投影前把落在 artifacts 的完整参数读回 payload，回放才有内容。"""
    if store is None:
        return
    for event in events:
        if event.type != "tool_call" or "args" in event.payload:
            continue
        artifact_id = event.refs.get("args_artifact")
        if not artifact_id:
            continue
        body = store.get_artifact(artifact_id)
        if body:
            event.payload["args"] = body


def context_budget(entries: int, tokens: int, now: float, half_life_s: float,
                   skip_last: int = 0, system_notes: str = None) -> Budget:
    """构造投影配额：工具组与摘要席位由投影按条数派生，这里只给条数与 token。

    `now` 为 0 表示不按时间淘汰，此时不产生负边界。
    `system_notes` 为空时读配置的 `CONTEXT_SYSTEM_NOTE_MODE`。
    """
    return Budget(
        max_entries=entries,
        max_tokens=tokens,
        evict_before_ts=now - half_life_s if now else 0.0,
        now=now,
        skip_last=skip_last,
        system_notes=system_notes or config.CONTEXT_SYSTEM_NOTE_MODE,
    )


def build_history(store, session_id, budget: Budget, profile: Profile = None,
                  skip_seqs: tuple = (), stats: dict = None) -> list:
    """从事件日志投影历史消息；日志不可用或投影失败返回空列表。

    `session_id` 为空时读当前会话；`skip_seqs` 里的序号不进历史；
    `stats` 非空时由投影写入丢弃与孤立组的计数。
    """
    if store is None or not getattr(store, "available", False):
        return []
    try:
        events = store.load(session_id=session_id) if session_id else store.load()
    except Exception as e:
        logger.warning(f"[History] load events failed: {e}")
        return []
    if skip_seqs:
        dropped = set(skip_seqs)
        events = [event for event in events if event.seq not in dropped]
    hydrate_call_args(store, events)
    try:
        return project(events, profile or Profile(), budget, stats)
    except Exception as e:
        logger.warning(f"[History] projection failed: {e}")
        return []
