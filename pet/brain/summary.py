"""摘要流水线的执行端：从事件日志取未压过的旧对话，压成一句写回上下文。

有 LLM 就用 LLM 总结，不可用或调用失败时退化为拼接。
"""

import logging
import threading
from dataclasses import dataclass
from typing import Callable, List, Optional

from pet.brain.budget import output_budget
from pet.brain.events import HISTORY_SUMMARY_PREFIX
from pet.brain.projection import summary_candidates

logger = logging.getLogger(__name__)

_CLAIMS: set = set()
_claims_lock = None


def _claims_guard() -> threading.Lock:
    """首次使用时才建锁，import 不留副作用。"""
    global _claims_lock
    if _claims_lock is None:
        _claims_lock = threading.Lock()
    return _claims_lock


def claim(key: str) -> bool:
    """同一段事件只让一路压；抢到返回 True，空 key 不设限。"""
    if not key:
        return True
    with _claims_guard():
        if key in _CLAIMS:
            return False
        _CLAIMS.add(key)
        return True


def release(key: str) -> None:
    if not key:
        return
    with _claims_guard():
        _CLAIMS.discard(key)


def next_batch(store, session_id: str, *, trigger: int, keep: int,
               include_tools: bool = False) -> Optional[tuple[list[str], tuple]]:
    """取下一段要压缩的对话；候选不足 `trigger` 行返回 None。

    候选取自事件日志里没被 `covers` 盖住的部分，最新 `keep` 行留原文不压。
    """
    if store is None or not getattr(store, "available", False) or not session_id:
        return None
    events = store.load(session_id=session_id)
    candidates = summary_candidates(events, include_tools=include_tools)
    if len(candidates) < trigger:
        return None
    head = candidates[:max(0, len(candidates) - keep)]
    if include_tools:
        # 不含工具事件时不会切断调用记录，不必按未闭合组裁剪
        head = _clip_open_group(events, head)
    if not head:
        return None
    return [f"[{role}] {text}" for role, text, _ in head], (head[0][2], head[-1][2])


def _clip_open_group(events: list, head: list) -> list:
    """丢掉末尾未闭合工具组里的行，避免摘要切断一次调用的记录。"""
    pending: dict[str, int] = {}
    for event in events:
        if not event.group_id:
            continue
        if event.type == "tool_call":
            pending[event.group_id] = pending.get(event.group_id, 0) + 1
        elif event.type == "tool_result":
            pending[event.group_id] = pending.get(event.group_id, 0) - 1
    open_groups = {gid for gid, count in pending.items() if count > 0}
    if not open_groups:
        return head
    cut = min((event.seq for event in events if event.group_id in open_groups), default=None)
    if cut is None:
        return head
    return [item for item in head if item[2] < cut]


def append_summary(store, session_id: str, text: str, covers=None) -> None:
    """写回一条摘要事件；`covers` 是它隐藏的原文区间。"""
    refs = {"covers": [int(covers[0]), int(covers[1])]} if covers else {}
    store.append("summary", {"text": HISTORY_SUMMARY_PREFIX + text},
                 session_id=session_id, refs=refs)


@dataclass
class SummaryHooks:
    """摘要流水线需要的能力：候选、LLM 调用与写回，都由编排方注入。

    `drain` 返回 (待摘要文本, 本轮覆盖区间)；区间随摘要一起写回，不经实例状态中转。
    `summarize` 为 None 表示 LLM 不可用（未配 API key 等），直接走 `fallback`。
    """

    drain: Callable[[], tuple]
    summarize: Optional[Callable[[List[str]], Optional[str]]]
    add_context: Callable[..., None]
    fallback: Callable[[List[str]], str]


def flush_summaries(hooks: SummaryHooks) -> None:
    """处理待摘要队列：LLM 优先，失败退回拼接，最后作为系统摘要写回上下文。"""
    items, covers = hooks.drain()
    if not items:
        return

    logger.info(f"[Behavior] flushing pending summaries: {len(items)} items")
    summary = None
    if hooks.summarize is not None:
        try:
            summary = hooks.summarize(items)
        except Exception:
            logger.warning("[Behavior] LLM summarization failed, using fallback")

    if not summary:
        summary = hooks.fallback(items)

    if summary:
        hooks.add_context(role="system", content=HISTORY_SUMMARY_PREFIX + summary,
                          is_summary=True, covers=covers)
        logger.info(f"[Behavior] flushed pending summaries: {len(items)} items → {summary[:50]}...")


def summarize_with_llm(messages: list, item_count: int, call_llm: Callable[..., object]) -> Optional[str]:
    """拿一条独立请求把历史条目压成一句摘要；空响应按不可用处理。

    call_llm(messages, max_tokens) 由编排方提供（含重试与备选方案切换）。
    """
    resp = call_llm(messages, max_tokens=output_budget("summary"))
    raw = resp.content
    result = (raw or "").strip()
    if not result:
        logger.warning(f"[Behavior] LLM summarize returned empty content, raw={raw!r}, "
                       f"finish_reason={resp.finish_reason}")
        return None
    logger.info(f"[Behavior] LLM summarized {item_count} items → {result}")
    return result
