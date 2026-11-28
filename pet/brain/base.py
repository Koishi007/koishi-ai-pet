import json
import logging
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional

from pet.config import config
from pet.db import get_conn
from pet.brain.events import (ARTIFACT_INLINE_LIMIT, ASSISTANT_TEXT_LIMIT,
                              ASSISTANT_TURN_VERSION, EventStore, truncate_bytes)
from pet.brain.output import sanitize_assistant_fields
from pet.playtogether.yield_to import game_active as _playtogether_active
from pet.brain.projection import Budget, project
from pet.brain.tool_channel import default_state

logger = logging.getLogger(__name__)


@dataclass
class ContextEntry:
    """一条上下文记录；`seq` 指向事件日志，仅调试快照使用。"""
    role: str           # "user" | "assistant" | "system"
    content: str
    timestamp: float = field(default_factory=time.time)
    is_summary: bool = False
    seq: int = 0


class BrainMixin:
    """为 Behavior 提供结构化上下文存储与加权检索。"""

    @property
    def _MAX_ENTRIES(self) -> int:
        # 候选池容量与每轮注入上限是同一个值：池内条目一定有机会入选本轮，
        # 被淘汰的条目一定进摘要队列，不存在"留在池里却永远选不进"的死区。
        return config.CONTEXT_HISTORY_ENTRIES

    @property
    def _MAX_POOL_ENTRIES(self) -> int:
        """注入时该取多少条：池子在常态下的上界，即 `_evict_context` 的批量淘汰软上限。

        池子在 `_MAX_ENTRIES` 与 `_MAX_ENTRIES + _EVICT_BATCH_SIZE` 之间震荡，注入上限取
        池子的常态上界，池内条目才不会被一个更小的数字每轮排除。
        """
        return self._MAX_ENTRIES + self._EVICT_BATCH_SIZE

    @property
    def _MAX_HISTORY_SUMMARIES(self) -> int:
        return max(2, int(config.CONTEXT_HISTORY_ENTRIES * 0.2))

    _ROLE_WEIGHTS = {"user": 3, "system": 2, "assistant": 1}
    _DEDUP_NGRAM_SIZE = 3
    _DEDUP_THRESHOLD = 0.35
    _MAX_PENDING_QUEUE = 50  # 防止摘要队列无限增长
    _MAX_DEDUP_COMPARE = 3   # 摘要去重时比较最近的条目数
    _EVICT_BATCH_SIZE = 6    # 每次淘汰时触发摘要的软上限

    def __init__(self, db_path: Optional[str] = None):
        self._context: List[ContextEntry] = []
        self._ctx_lock = threading.RLock()  # 使用可重入锁
        self._db_path = db_path
        self._events: Optional[EventStore] = None
        self._pending_summary_queue: List[tuple] = []  # (start_seq, end_seq, 文本)
        self._reported_groups: set = set()

        if db_path:
            self._init_db()
            self._load_context()


    def _init_db(self):
        """初始化事件日志；旧 context_entries 表保留但不再读写。"""
        try:
            self._events = EventStore(self._db_path)
        except Exception as e:
            logger.warning(f"[BrainMixin] persistence init failed: {e}")
            self._events = None

    def _load_context(self):
        """启动时重建调试快照、处理离开时长与未闭合工具组。"""
        if self._events is None or not self._events.available:
            return
        self._rebuild_context_snapshot()
        self._scan_unclosed_groups()
        meta = self._events.meta_get("shutdown_time")
        if not meta:
            return
        try:
            shutdown_time = datetime.fromisoformat(meta)
            away_seconds = (datetime.now() - shutdown_time).total_seconds()
            if away_seconds > 60:
                away_str = self.format_duration(away_seconds)
                self.add_context(role="system", content=f"用户离开了 {away_str}，刚刚回来")
                logger.info(f"[BrainMixin] user was away for {away_str}")
        except Exception:
            pass

    def _rebuild_context_snapshot(self):
        """从当前会话事件重建调试面板用的内存快照，不触发淘汰与摘要。"""
        try:
            events = self._events.load()
        except Exception as e:
            logger.warning(f"[BrainMixin] rebuild context snapshot failed: {e}")
            return
        entries: List[ContextEntry] = []
        for event in events:
            text = event.payload.get("text") or ""
            if not text:
                continue
            if event.type == "user_msg":
                entries.append(ContextEntry("user", text, event.ts, False, event.seq))
            elif event.type == "assistant_turn":
                entries.append(ContextEntry("assistant", text, event.ts, False, event.seq))
            elif event.type == "system_note":
                entries.append(ContextEntry("system", text, event.ts, False, event.seq))
            elif event.type == "summary":
                entries.append(ContextEntry("system", text, event.ts, True, event.seq))
        # 只取池子上限内的条目，避免重启后第一条消息就触发淘汰与摘要
        with self._ctx_lock:
            self._context = entries[-self._MAX_ENTRIES:]

    def _scan_unclosed_groups(self):
        """崩溃窗口：未闭合组只记录，不重放、不重试。"""
        try:
            groups = self._events.unclosed_groups()
        except Exception as e:
            logger.warning(f"[BrainMixin] scan unclosed groups failed: {e}")
            return
        for group in groups:
            if group["group_id"] in self._reported_groups:
                continue
            self._reported_groups.add(group["group_id"])
            logger.warning(f"[BrainMixin] 未闭合工具组 {group['group_id']}: "
                           f"calls={group['calls']} results={group['results']}，不重放")

    def _tool_channel(self):
        """投影用的工具通道状态：优先取本对象持有的实例，未接时用模块级默认。"""
        return getattr(self, "_channel_state", None) or default_state()

    @property
    def events(self):
        """会话事件日志；未初始化时为 None。"""
        return self._events

    def close_events(self):
        """关闭事件日志连接。"""
        if self._events is not None:
            self._events.close()

    def maintenance(self):
        """slow_tick：清理过期 artifact、折叠事件日志并复查未闭合组。

        陪玩期间跳过折叠：`compact()` 的 session_id 缺省取 `current_session_id()`，
        那时指向正在进行的游戏会话，折叠会把它的前缀变成快照，上下文突然断层。
        """
        if self._events is None or not self._events.available:
            return
        try:
            self._events.cleanup_artifacts()
        except Exception as e:
            logger.warning(f"[BrainMixin] artifact cleanup failed: {e}")
        if not _playtogether_active():
            try:
                self._events.compact(max_summaries=self._MAX_HISTORY_SUMMARIES)
            except Exception as e:
                logger.warning(f"[BrainMixin] snapshot compaction failed: {e}")
        self._scan_unclosed_groups()

    def dump_events(self, limit: int = 50) -> List[dict]:
        """调试入口：按时间列出最近事件。"""
        if self._events is None or not self._events.available:
            return []
        rows = self._events.load()
        return [{"seq": e.seq, "ts": e.ts, "type": e.type, "group_id": e.group_id,
                 "payload": e.payload, "refs": e.refs} for e in rows[-limit:]]

    def dump_projection(self) -> List[dict]:
        """调试入口：按当前 Profile 与配置预算投影一次。"""
        return self.get_multi_turn_messages(
            max_entries=self._MAX_POOL_ENTRIES,
            token_budget=config.CONTEXT_TOKEN_BUDGET,
        )

    def _save_context(self, record_shutdown: bool = False):
        """记录关机时刻，供下次启动计算离开时长。"""
        if self._events is None or not self._events.available or not record_shutdown:
            return
        try:
            self._events.meta_set("shutdown_time", datetime.now().isoformat())
        except Exception as e:
            logger.warning(f"[BrainMixin] save context failed: {e}")

    @staticmethod
    def format_duration(seconds: float) -> str:
        """将秒数格式化为人类可读的时长。"""
        if seconds < 3600:
            return f"{int(seconds // 60)} 分钟"
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        if hours < 24:
            return f"{hours} 小时 {minutes} 分钟" if minutes else f"{hours} 小时"
        days = int(hours // 24)
        remaining_hours = hours % 24
        return f"{days} 天 {remaining_hours} 小时" if remaining_hours else f"{days} 天"


    def add_context(self, role: str, content: str, is_summary: bool = False,
                    covers: Optional[tuple] = None):
        """写一条非 assistant 事件，并维护供调试面板查看的内存快照。

        assistant 内容只来自模型响应，用 `add_assistant_turn` 写入。
        covers 是摘要覆盖的事件区间，由排空待摘要队列的一方传入。
        """
        if role == "assistant":
            raise ValueError("assistant 内容用 add_assistant_turn 写入")
        with self._ctx_lock:
            index = self._find_similar_summary(content) if is_summary else -1
            supersedes = self._context[index].seq if index >= 0 else 0
            event = self._write_event(role, content, is_summary, supersedes, covers)
            entry = ContextEntry(role=role, content=content, is_summary=is_summary,
                                 seq=event.seq if event else 0)
            if index >= 0:
                self._context[index] = entry
            else:
                self._context.append(entry)
            self._evict_context()

    def _find_similar_summary(self, content: str) -> int:
        """与最近 _MAX_DEDUP_COMPARE 条摘要去重；命中返回其下标，未命中返回 -1。"""
        compared = 0
        for i in range(len(self._context) - 1, -1, -1):
            entry = self._context[i]
            if not entry.is_summary:
                continue
            compared += 1
            if self._text_similarity(content, entry.content) >= self._DEDUP_THRESHOLD:
                return i
            if compared >= self._MAX_DEDUP_COMPARE:
                break
        return -1

    def _write_event(self, role: str, content: str, is_summary: bool,
                     supersedes: int = 0, covers: Optional[tuple] = None):
        """把一次上下文写入映射为事件。"""
        if is_summary:
            refs: dict = {}
            if supersedes:
                refs["supersedes"] = int(supersedes)
                covers = self._merge_covers(covers, self._summary_covers(supersedes))
            if covers:
                refs["covers"] = list(covers)
            return self._append_event("summary", {"text": content}, refs or None)
        payload = {"text": content}
        if role == "user":
            return self._append_event("user_msg", payload)
        return self._append_event("system_note", payload)

    def _summary_covers(self, seq: int) -> Optional[tuple]:
        """指定摘要事件记录的覆盖区间。"""
        if self._events is None or not self._events.available:
            return None
        try:
            for event in self._events.load():
                if event.seq == seq and event.type == "summary":
                    covers = event.refs.get("covers")
                    if isinstance(covers, (list, tuple)) and len(covers) == 2:
                        return (int(covers[0]), int(covers[1]))
        except Exception as e:
            logger.warning(f"[BrainMixin] read summary covers failed: {e}")
        return None

    @staticmethod
    def _merge_covers(first: Optional[tuple], second: Optional[tuple]) -> Optional[tuple]:
        if first and second:
            return (min(first[0], second[0]), max(first[1], second[1]))
        return first or second

    def _append_event(self, type: str, payload: dict, refs: dict | None = None):
        """写一条事件；失败只告警，不影响主流程。"""
        if self._events is None or not self._events.available:
            return None
        try:
            return self._events.append(type, payload, refs=refs)
        except Exception as e:
            logger.warning(f"[BrainMixin] append event failed: {e}")
            return None

    def add_assistant_turn(self, fields: dict, text: str):
        """写一条结构化模型响应：fields 为解析出的字段，text 只作审计。

        text 超过 ASSISTANT_TEXT_LIMIT 时按字节截断，并标记 text_truncated。
        """
        body = {"v": ASSISTANT_TURN_VERSION}
        if text:
            body["text"] = truncate_bytes(text, ASSISTANT_TEXT_LIMIT)
            if body["text"] != text:
                body["text_truncated"] = True
        body.update(sanitize_assistant_fields(fields))
        with self._ctx_lock:
            event = self._append_event("assistant_turn", body)
            self._context.append(ContextEntry(
                role="assistant", content=body.get("text", ""),
                seq=event.seq if event else 0))
            self._evict_context()

    def record_failed_turn(self, text: str, finish_reason: str = "", tag: str = ""):
        """解析失败的响应只留档，不进入任何视图。"""
        if self._events is None or not self._events.available or not text:
            return
        try:
            self._events.append("failed_turn", {
                "text": text[:1000], "finish_reason": finish_reason, "tag": tag})
        except Exception as e:
            logger.warning(f"[BrainMixin] append failed_turn failed: {e}")

    def record_tool_events(self, group_id: str, calls: list, results: list):
        """把一轮工具调用写成同组事件，供投影聚合成原子组。"""
        if self._events is None or not self._events.available:
            return
        for call in calls:
            call_id = call.get("id", "")
            payload = {"name": call.get("name", ""),
                       "side_effect": bool(call.get("side_effect", False))}
            refs = {"tool_call_id": call_id}
            self._store_call_args(call.get("args"), payload, refs)
            try:
                self._events.append("tool_call", payload, group_id=group_id, refs=refs)
            except Exception as e:
                logger.warning(f"[BrainMixin] append tool_call failed: {e}")
        for result in results:
            call_id = result.get("tool_call_id", "")
            artifact_id = None
            raw = result.get("raw") or ""
            if raw:
                artifact_id = self._store_artifact(raw)
            try:
                self._events.append(
                    "tool_result",
                    {"ok": bool(result.get("ok", False)),
                     "brief": result.get("brief", ""),
                     "artifact_id": artifact_id},
                    group_id=group_id, refs={"tool_call_id": call_id})
            except Exception as e:
                logger.warning(f"[BrainMixin] append tool_result failed: {e}")

    def _hydrate_call_args(self, events: list) -> None:
        """投影前把落在 artifacts 的完整参数读回 payload，回放才有内容。"""
        if self._events is None:
            return
        for event in events:
            if event.type != "tool_call" or "args" in event.payload:
                continue
            artifact_id = event.refs.get("args_artifact")
            if not artifact_id:
                continue
            body = self._events.get_artifact(artifact_id)
            if body:
                event.payload["args"] = body

    def _store_call_args(self, args, payload: dict, refs: dict) -> None:
        """完整参数内联进事件；超过内联阈值时落 artifacts 并记 id。

        参数要逐字回放，落 artifacts 时不截断。
        """
        if not args:
            return
        try:
            text = json.dumps(args, ensure_ascii=False)
        except (TypeError, ValueError):
            return
        if len(text) <= ARTIFACT_INLINE_LIMIT:
            payload["args"] = text
            return
        artifact_id = self._store_artifact(text, truncate=False)
        if artifact_id:
            refs["args_artifact"] = artifact_id

    def _store_artifact(self, raw: str, *, truncate: bool = True) -> Optional[str]:
        """原文超过内联阈值时落 artifacts，返回 id；否则不建。"""
        try:
            return self._events.put_artifact(raw, truncate=truncate)
        except Exception as e:
            logger.warning(f"[BrainMixin] put artifact failed: {e}")
            return None

    def clear_context(self):
        """切到新会话：结束当前会话，并删除历史会话的事件与 artifact。"""
        with self._ctx_lock:
            self._context.clear()
            self._pending_summary_queue.clear()

        if self._events is not None and self._events.available:
            # 先切到新会话再删：在途请求的 append 落到新会话，不会复活已删的旧会话
            session_id = self._events.new_session()
            self._events.purge_sessions(session_id)

    def context_count(self) -> int:
        with self._ctx_lock:
            return len(self._context)

    def context_entries(self) -> List[ContextEntry]:
        """上下文条目只读快照，供调试面板消费。"""
        with self._ctx_lock:
            return list(self._context)

    def score_entry(self, entry: ContextEntry) -> float:
        """单条上下文的淘汰打分，供调试面板消费。"""
        return self._score_entry(entry)

    def save_context(self, record_shutdown: bool = False):
        """立即落盘上下文，退出流程使用。"""
        self._save_context(record_shutdown=record_shutdown)

    def get_multi_turn_messages(self, max_entries: int = 10, skip_last: int = 0,
                                token_budget: int = 0) -> List[dict]:
        """从事件日志投影出多轮消息；没有事件日志时返回空列表。"""
        if self._events is None or not self._events.available:
            return []

        now = time.time()
        stats: dict = {}
        started = time.perf_counter()
        try:
            budget = Budget(
                max_entries=max_entries,
                max_tokens=token_budget,
                max_summaries=self._MAX_HISTORY_SUMMARIES,
                evict_before_ts=now - config.CONTEXT_HALF_LIFE_S,
                now=now,
                skip_last=skip_last,
            )
            profile = self._tool_channel().profile()
            events = self._events.load()
            self._hydrate_call_args(events)
            messages = project(events, profile, budget, stats)
        except Exception as e:
            logger.warning(f"[BrainMixin] projection failed: {e}")
            return []
        logger.debug(
            f"[BrainMixin] project session={self._events.current_session_id()[:8]} "
            f"profile={profile.name} messages={len(messages)} "
            f"dropped={stats.get('dropped_groups', 0)} orphan={stats.get('orphan_groups', 0)} "
            f"elapsed={int((time.perf_counter() - started) * 1000)}ms")
        return messages

    @staticmethod
    def format_context_time(timestamp: float) -> str:
        """将 float 时间戳转为绝对时间：同天→HH:MM，昨天→昨天 HH:MM，前天→前天 HH:MM，更早→MM-DD HH:MM"""
        ref = datetime.fromtimestamp(timestamp)
        now = datetime.now()
        day_diff = (now.date() - ref.date()).days
        if day_diff == 0:
            return ref.strftime("%H:%M")
        elif day_diff == 1:
            return ref.strftime("昨天 %H:%M")
        elif day_diff == 2:
            return ref.strftime("前天 %H:%M")
        else:
            return ref.strftime("%m-%d %H:%M")

    def _score_entry(self, entry: ContextEntry) -> float:
        """对单条上下文打分"""
        role_score = float(self._ROLE_WEIGHTS.get(entry.role, 1))
        age = time.time() - entry.timestamp
        half_life = config.CONTEXT_HALF_LIFE_S
        time_score = 2.0 * (0.5 ** (age / half_life))
        density_score = min(2.0, 0.4 * ((max(0, len(entry.content) - 10) + 9) // 10))
        return role_score + time_score + density_score

    @classmethod
    def _char_ngrams(cls, text: str) -> set:
        text = re.sub(r'[^\w]', '', text.lower())
        n = cls._DEDUP_NGRAM_SIZE
        if len(text) < n:
            return {text}
        return {text[i:i + n] for i in range(len(text) - n + 1)}

    @classmethod
    def _text_similarity(cls, a: str, b: str) -> float:
        sa, sb = cls._char_ngrams(a), cls._char_ngrams(b)
        if not sa or not sb:
            return 0.0
        return len(sa & sb) / len(sa | sb)

    def _evict_context(self):
        """超过上限时按分数保留摘要、按时间保留对话，被淘汰的进摘要队列。"""
        summaries = [e for e in self._context if e.is_summary]
        chats = [e for e in self._context if not e.is_summary]

        summaries.sort(key=self._score_entry, reverse=True)
        summaries = summaries[:self._MAX_HISTORY_SUMMARIES]

        # clamp 到 0：预留席位超限时普通对话要全部进摘要队列，
        # 否则负数切片会按"从倒数第 N 个开始"的语义误保留一批
        base_limit = max(0, self._MAX_ENTRIES - len(summaries))
        soft_limit = base_limit + self._EVICT_BATCH_SIZE
        if len(chats) > soft_limit:
            chats.sort(key=lambda e: e.timestamp, reverse=True)
            evicted = chats[base_limit:]
            if evicted:
                self._pending_summary_queue.extend(
                    (e.seq, e.seq, f"[{e.role}] {e.content}") for e in evicted)
                if len(self._pending_summary_queue) > self._MAX_PENDING_QUEUE:
                    self._pending_summary_queue = self._pending_summary_queue[-self._MAX_PENDING_QUEUE:]
                logger.info(f"[BrainMixin] evicted {len(evicted)}, queued for summarization")

            chats = chats[:base_limit]

        self._context = sorted(summaries + chats, key=lambda e: e.timestamp)

    def drain_pending_summaries(self) -> tuple[list[str], Optional[tuple]]:
        """取出待摘要文本与覆盖区间；区间由调用方随摘要一起写回。"""
        with self._ctx_lock:
            items = self._pending_summary_queue[:]
            self._pending_summary_queue.clear()
        starts = [a for a, _, _ in items if a]
        ends = [b for _, b, _ in items if b]
        covers = (min(starts), max(ends)) if starts and ends else None
        return [text for _, _, text in items], covers

    @staticmethod
    def _build_fallback_summary(items: List[str]) -> str:
        """LLM 不可用时的兜底摘要。"""
        return " | ".join(item[:50] for item in items[:5])
