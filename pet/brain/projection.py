"""事件日志到 `Message[]` 的投影：纯函数，只依赖事件、Profile 与 Budget。"""

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from pet.brain.events import ASSISTANT_TURN_VERSION, Event

CHANNELS = ("native", "user-note", "system-note", "none")

_NOTE_PREFIX = "（环境记录）"

# 工具组配额占对话条数的比例
_GROUP_RATIO = 0.4
# 摘要席位占对话条数的比例
_SUMMARY_RATIO = 0.2
# 弹性上限在基础上多留的比例
ELASTIC_RATIO = 0.4


def elastic_cap(base: int) -> int:
    """基础条数之上的弹性上界；注入上限与摘要触发线都用它。"""
    return base + max(1, round(base * ELASTIC_RATIO))


# system_note 的两种投影形态
SYSTEM_NOTE_REMINDER = "reminder"   # 原位保留，包成 <system-reminder> 的 user 消息
SYSTEM_NOTE_MERGE = "merge"         # 抽出来并进主 system 的 [上下文备注]
SYSTEM_NOTE_MODES = (SYSTEM_NOTE_REMINDER, SYSTEM_NOTE_MERGE)


@dataclass(frozen=True)
class Profile:
    """模型能力：只影响投影形态，不影响存储。"""
    name: str = "native"
    tool_channel: str = "native"
    replay_args_mode: str = "minimal"

    def __post_init__(self):
        if self.tool_channel not in CHANNELS:
            raise ValueError(f"unknown tool_channel: {self.tool_channel}")


@dataclass(frozen=True)
class Budget:
    """条数与 token 预算；`now` 由调用方传入以保持纯函数。"""
    max_entries: int = 15
    max_groups: int = -1      # -1 表示按 max_entries 比例派生
    max_tokens: int = 8192
    max_summaries: int = -1   # -1 表示按 max_entries 比例派生
    evict_before_ts: float = 0.0
    now: float = 0.0
    skip_last: int = 0
    system_notes: str = SYSTEM_NOTE_REMINDER


@dataclass
class _Group:
    group_id: str
    seq: int
    ts: float
    calls: list = field(default_factory=list)
    results: dict = field(default_factory=dict)

    @property
    def aside_text(self) -> str:
        """组内 aside 按 Speech 行渲染，作为工具轮的 assistant 正文。"""
        parts = []
        for call in self.calls:
            aside = _call_aside(call)
            if aside:
                parts.extend(_speech_lines(aside))
        return "\n".join(parts)

    @property
    def cost_text(self) -> str:
        """记账文本：调用参数与结果正文，aside 由 `replay_args` 一并带出。"""
        parts = []
        for call in self.calls:
            parts.append(replay_args(call))
            result = self.result_for(call)
            if result is not None:
                parts.append(str(result.payload.get("brief") or ""))
        return "\n".join(part for part in parts if part)

    def result_for(self, call: Event) -> Optional[Event]:
        return self.results.get(call.refs.get("tool_call_id", ""))

    @property
    def complete(self) -> bool:
        return all(self.result_for(c) is not None for c in self.calls)


@dataclass
class _Item:
    kind: str          # user | assistant_fields | system | summary | group
    seq: int
    ts: float
    event: Optional[Event] = None
    group: Optional[_Group] = None
    rendered: str = ""  # 结构化字段渲染结果

    def text(self) -> str:
        if self.rendered:
            return self.rendered
        if self.kind == "group":
            return self.group.cost_text
        return (self.event.payload.get("text") or "") if self.event else ""


def project(events: list, profile: Optional[Profile] = None,
            budget: Optional[Budget] = None, stats: Optional[dict] = None) -> list[dict]:
    """把事件日志投影成逻辑消息列表；不做 system 合并。"""
    profile = profile or Profile()
    budget = budget or Budget()
    stats = stats if stats is not None else {}

    live = _drop_superseded(events)
    snapshot, live = _apply_snapshot(live)
    ranges = _covered_ranges(live)
    items = _build_items(live, snapshot, ranges, stats)
    items = _expire_tool_groups(items, budget, stats)
    items = _apply_skip_last(items, budget)
    items = _trim(items, budget, stats)
    return _render(items, profile, budget)


def degrade_messages(messages: list, channel: str = "user-note") -> list:
    """把已投影的 native 工具消息就地降级为文本形态，用于端点拒绝后的重试。"""
    out: list = []
    index = 0
    while index < len(messages):
        message = messages[index]
        if not isinstance(message, dict):
            out.append(message)
            index += 1
            continue
        calls = message.get("tool_calls")
        if message.get("role") == "assistant" and calls:
            briefs: dict = {}
            cursor = index + 1
            while cursor < len(messages) and isinstance(messages[cursor], dict) \
                    and messages[cursor].get("role") == "tool":
                briefs[messages[cursor].get("tool_call_id")] = messages[cursor].get("content") or ""
                cursor += 1
            if message.get("content"):
                out.append({"role": "assistant", "content": message["content"]})
            aside_text = "\n".join(
                line for call in calls for line in _speech_lines(_message_aside(call)))
            if channel == "none":
                if aside_text:
                    out.append({"role": "assistant", "content": aside_text})
                index = cursor
                continue
            if aside_text:
                out.append({"role": "assistant", "content": aside_text})
            lines = [f"- {briefs.get(call.get('id'), '操作已完成')}" for call in calls]
            note = f"{_NOTE_PREFIX}\n" + "\n".join(lines)
            if channel == "system-note":
                out.append({"role": "system", "content": note})
            else:
                out.append({"role": "user", "content": note})
            index = cursor
            continue
        if message.get("role") == "tool":
            index += 1
            continue
        out.append(message)
        index += 1
    return out


def _speech_lines(text: str) -> list[str]:
    """一段或多段台词：逐行加 Speech 标签，分段不合并不丢行。"""
    return [f"Speech: {line}" for line in text.splitlines() if line.strip()]


def _call_aside(call: Event) -> str:
    """从事件参数取 aside；参数缺失或损坏时返回空。"""
    try:
        value = json.loads(replay_args(call)).get("aside")
    except (json.JSONDecodeError, TypeError):
        return ""
    return value if isinstance(value, str) else ""


def _message_aside(call: dict) -> str:
    """从已投影的 tool_call 参数取 aside；缺失或损坏时返回空。"""
    try:
        args = json.loads(call.get("arguments") or "{}")
    except (json.JSONDecodeError, TypeError):
        return ""
    value = args.get("aside")
    return value if isinstance(value, str) else ""


def uses_native_tools(messages: list) -> bool:
    """消息里是否还有 native 工具结构：assistant 的 tool_calls 或 role=tool。"""
    for message in messages or []:
        if not isinstance(message, dict):
            continue
        if message.get("role") == "tool" or message.get("tool_calls"):
            return True
    return False


def replay_args(call: Event, mode: str = "minimal") -> str:
    """回放参数：取事件里的完整 args；缺失或损坏时回空对象。"""
    if mode == "empty":
        return "{}"
    stored = call.payload.get("args")
    if isinstance(stored, str) and stored.strip():
        try:
            json.loads(stored)
        except (json.JSONDecodeError, ValueError):
            return "{}"
        return stored
    return "{}"


def _result_rank(event) -> tuple:
    """tool_result 胜出顺序：final 回执优先于占位结果，同类取 seq 最大。"""
    return (bool(event.payload.get("final")), event.seq)


def superseded_results(events: list) -> set:
    """同一 `tool_call_id` 只认一条 `tool_result`；返回落选那些的 seq。"""
    winners: dict = {}
    for event in events:
        if event.type != "tool_result":
            continue
        call_id = event.refs.get("tool_call_id")
        if call_id and (call_id not in winners
                        or _result_rank(event) > _result_rank(winners[call_id])):
            winners[call_id] = event
    return {event.seq for event in events
            if event.type == "tool_result" and event.refs.get("tool_call_id")
            and event is not winners[event.refs["tool_call_id"]]}


def format_event_time(ts: float, now: float = 0.0) -> str:
    """事件时间前缀；now 为 0 时只输出时钟。"""
    ref = datetime.fromtimestamp(ts)
    if not now:
        return ref.strftime("%H:%M")
    today = datetime.fromtimestamp(now).date()
    days = (today - ref.date()).days
    if days <= 0:
        return ref.strftime("%H:%M")
    if days == 1:
        return "昨天 " + ref.strftime("%H:%M")
    if days == 2:
        return "前天 " + ref.strftime("%H:%M")
    return ref.strftime("%m-%d %H:%M")


def format_relative_time(ts: float, now: float = 0.0) -> str:
    """距今多久：刚刚 / N 分钟前 / N 小时前 / 昨天 22:10 / 前天 09:12 / 10-20 22:10。"""
    if not now:
        return format_event_time(ts, 0)
    ref = datetime.fromtimestamp(ts)
    delta = max(0.0, now - ts)
    if delta < 60:
        return "刚刚"
    if delta < 3600:
        return f"{int(delta // 60)} 分钟前"
    days = (datetime.fromtimestamp(now).date() - ref.date()).days
    if days <= 0:
        return f"{int(delta // 3600)} 小时前"
    if days == 1:
        return "昨天 " + ref.strftime("%H:%M")
    if days == 2:
        return "前天 " + ref.strftime("%H:%M")
    return ref.strftime("%m-%d %H:%M")


def join_briefs(calls: list, group: _Group) -> str:
    """一组工具的短句列表。"""
    lines = []
    for call in calls:
        result = group.result_for(call)
        brief = (result.payload.get("brief") or "操作已完成") if result else "操作结果未知"
        lines.append(f"- {brief}")
    return "\n".join(lines)


def estimate_tokens(text: str) -> int:
    """与 BrainMixin 同口径的 token 估算。"""
    chinese = len(re.findall(r"[\u4e00-\u9fff]", text or ""))
    other = len(text or "") - chinese
    return max(1, int(chinese * 1.5 + other * 0.25))


def _drop_superseded(events: list) -> list:
    replaced = set()
    for event in events:
        value = event.refs.get("supersedes")
        if isinstance(value, int):
            replaced.add(value)
        elif isinstance(value, list):
            replaced.update(v for v in value if isinstance(v, int))
    return [e for e in events if e.seq not in replaced]


def _apply_snapshot(events: list) -> tuple[Optional[Event], list]:
    snapshots = [e for e in events if e.type == "snapshot"]
    if not snapshots:
        return None, events
    latest = max(snapshots, key=lambda e: e.seq)
    covered_until = int(latest.payload.get("covered_until") or 0)
    return latest, [e for e in events if e.seq > covered_until]


def _covered_ranges(events: list) -> list[tuple[int, int]]:
    ranges = []
    for event in events:
        if event.type != "summary":
            continue
        covers = event.refs.get("covers")
        if isinstance(covers, (list, tuple)) and len(covers) == 2:
            try:
                ranges.append((int(covers[0]), int(covers[1])))
            except (TypeError, ValueError):
                continue
    return ranges


def _hidden(seq: int, ranges: list[tuple[int, int]]) -> bool:
    return any(start <= seq <= end for start, end in ranges)


def uncovered_events(events: list) -> list:
    """未被摘要覆盖的事件；滚动摘要按它挑出还要压缩的一段。"""
    ranges = _covered_ranges(events)
    return [event for event in events if not _hidden(event.seq, ranges)]


_SUMMARY_ROLES = {"user_msg": "user", "assistant_turn": "assistant", "system_note": "system"}
_TOOL_LINE_LIMIT = 2000


def _call_id(event) -> str:
    return event.refs.get("tool_call_id") or event.payload.get("tool_call_id") or ""


def _summary_text(event) -> str:
    """摘要输入文本：assistant 只取 Speech 与 Summary 字段，其余字段不进摘要。"""
    if event.type == "assistant_turn":
        parts = [str(p).strip() for p in event.payload.get("speech_parts") or []]
        summary = str(event.payload.get("summary") or "").strip()
        return "\n".join([p for p in parts if p] + ([summary] if summary else []))
    return str(event.payload.get("text") or "").strip()


def summary_candidates(events: list, include_tools: bool = False) -> list[tuple[str, str, int]]:
    """未被摘要覆盖的对话文本，按 seq 升序返回 (角色, 正文, seq)，summary 事件不算候选。"""
    names: dict[str, str] = {}
    if include_tools:
        for event in events:
            if event.type == "tool_call":
                call_id = _call_id(event)
                if call_id:
                    names[call_id] = event.payload.get("name") or "tool"

    picked: list[tuple[str, str, int]] = []
    tools: dict[str, tuple[str, str, int]] = {}
    for event in uncovered_events(events):
        role = _SUMMARY_ROLES.get(event.type)
        text = _summary_text(event) if role else ""
        if role and text:
            picked.append((role, text, event.seq))
            continue
        if not include_tools or event.type != "tool_result":
            continue
        call_id = _call_id(event)
        brief = (event.payload.get("brief") or "").strip()
        if call_id and brief:
            tools[call_id] = (
                "tool",
                f"{names.get(call_id, 'tool')} → {brief[:_TOOL_LINE_LIMIT]}",
                event.seq,
            )
    picked.extend(tools.values())
    picked.sort(key=lambda item: item[2])
    return picked


def _build_items(events: list, snapshot: Optional[Event],
                 ranges: list[tuple[int, int]], stats: dict) -> list[_Item]:
    groups: dict[str, _Group] = {}
    by_call: dict[str, str] = {}
    # 完成回执可能早于 tool_call 落库，先扫一遍建立 call_id 到组的映射
    for event in events:
        if event.type == "tool_call" and event.group_id \
                and not _hidden(event.seq, ranges):
            call_id = event.refs.get("tool_call_id") \
                or event.payload.get("tool_call_id") or ""
            if call_id:
                by_call[call_id] = event.group_id
    for event in events:
        if event.type not in ("tool_call", "tool_result"):
            continue
        if _hidden(event.seq, ranges):
            continue
        call_id = event.refs.get("tool_call_id") or event.payload.get("tool_call_id") or ""
        # 完成回执不带 group_id，按调用 id 归回原组；同 id 结果按 final 优先、seq 最大胜出
        gid = event.group_id or by_call.get(call_id) or f"orphan-{event.seq}"
        group = groups.get(gid)
        if group is None:
            group = _Group(gid, event.seq, event.ts)
            groups[gid] = group
        else:
            group.seq = min(group.seq, event.seq)
        if event.type == "tool_call":
            group.calls.append(event)
            if call_id:
                by_call[call_id] = gid
        else:
            current = group.results.get(call_id)
            if current is None or _result_rank(event) > _result_rank(current):
                group.results[call_id] = event

    items: list[_Item] = []
    if snapshot is not None:
        for summary in snapshot.payload.get("summaries") or []:
            text = (summary or {}).get("text") if isinstance(summary, dict) else None
            if text:
                items.append(_Item("summary", snapshot.seq, snapshot.ts,
                                   event=Event(snapshot.seq, snapshot.session_id, snapshot.ts,
                                               "summary", None, {"text": text}, {})))

    emitted: set[str] = set()

    def emit_group(gid: str, seq: int, ts: float):
        """组 item 首次出现时插入，保持 seq 顺序。"""
        if gid in emitted:
            return
        emitted.add(gid)
        items.append(_Item("group", seq, ts, group=groups[gid]))

    for event in events:
        if event.type == "failed_turn":
            stats["failed_turns"] = stats.get("failed_turns", 0) + 1
            continue
        if _hidden(event.seq, ranges):
            continue

        if event.type == "assistant_turn":
            if event.payload.get("v") == ASSISTANT_TURN_VERSION:
                rendered = _render_assistant_fields(event.payload)
                if rendered:
                    items.append(_Item("assistant_fields", event.seq, event.ts,
                                       event=event, rendered=rendered))
            continue

        gid = event.group_id or f"orphan-{event.seq}"
        if gid in groups:
            emit_group(gid, event.seq, event.ts)
            continue

        if event.type == "user_msg":
            items.append(_Item("user", event.seq, event.ts, event=event))
        elif event.type == "system_note":
            items.append(_Item("system", event.seq, event.ts, event=event))
        elif event.type == "summary":
            items.append(_Item("summary", event.seq, event.ts, event=event))

    for group in groups.values():
        missing = [c for c in group.calls if group.result_for(c) is None]
        if missing:
            stats["orphan_groups"] = stats.get("orphan_groups", 0) + 1
    return items


def _expire_tool_groups(items: list[_Item], budget: Budget, stats: dict) -> list[_Item]:
    if not budget.evict_before_ts:
        return items
    kept = []
    for item in items:
        if item.kind == "group" and item.ts < budget.evict_before_ts:
            stats["dropped_groups"] = stats.get("dropped_groups", 0) + 1
            continue
        kept.append(item)
    return kept


def _apply_skip_last(items: list[_Item], budget: Budget) -> list[_Item]:
    if budget.skip_last <= 0:
        return items
    droppable = [i for i, item in enumerate(items)
                 if item.kind in ("user", "assistant_fields")]
    drop = set(droppable[-budget.skip_last:])
    return [item for i, item in enumerate(items) if i not in drop]


def _trim(items: list[_Item], budget: Budget, stats: dict) -> list[_Item]:
    """摘要、工具组、对话各自配额：工具组不会被对话挤掉，反之亦然。"""
    summaries = [it for it in items if it.kind == "summary"]
    groups = [it for it in items if it.kind == "group"]
    dialogue = [it for it in items if it.kind not in ("summary", "group")]

    summary_limit = budget.max_summaries
    if summary_limit < 0:
        summary_limit = max(2, int(budget.max_entries * _SUMMARY_RATIO))
    if 0 <= summary_limit < len(summaries):
        summaries = summaries[-summary_limit:] if summary_limit else []

    group_limit = budget.max_groups
    if group_limit < 0:
        group_limit = max(3, int(budget.max_entries * _GROUP_RATIO))
    if 0 <= group_limit < len(groups):
        stats["dropped_groups"] = stats.get("dropped_groups", 0) + len(groups) - group_limit
        groups = groups[-group_limit:]

    def total() -> int:
        return sum(estimate_tokens(it.text()) for it in dialogue + groups)

    # 对话配额独立于工具组：组多不会压缩 user/assistant 的席位
    while len(dialogue) > budget.max_entries:
        dialogue.pop(0)

    # token 紧张时先丢最旧的工具组：它只对当前任务有效，对话由摘要兜底
    while budget.max_tokens > 0 and total() > budget.max_tokens:
        if len(groups) > 1:
            groups.pop(0)
            stats["dropped_groups"] = stats.get("dropped_groups", 0) + 1
        elif dialogue:
            dialogue.pop(0)
        else:
            break

    return sorted(summaries + groups + dialogue, key=lambda it: it.seq)


def _reminder_text(text: str) -> str:
    """把一条 system_note 包成环境提醒；正文里的结束标签转义，避免提前闭合。"""
    safe = text.replace("</system-reminder>", "<\\/system-reminder>")
    return f"<system-reminder>\n{safe}\n</system-reminder>"


def _render(items: list[_Item], profile: Profile, budget: Budget) -> list[dict]:
    out: list[dict] = []
    for item in items:
        if item.kind == "group":
            out.extend(_render_group(item.group, profile))
            continue
        text = item.text()
        if not text:
            continue
        if item.kind == "assistant_fields":
            out.append({"role": "assistant", "content": text})
            continue
        prefix = format_relative_time(item.ts, budget.now)
        content = f"[{prefix}] {text}" if prefix else text
        if item.kind == "user":
            out.append({"role": "user", "content": content})
        elif item.kind in ("system", "summary"):
            if budget.system_notes == SYSTEM_NOTE_REMINDER:
                # 原位保留：user 消息在协议里可以出现在任意位置，时序不丢。
                # 相邻的提醒并进同一条，避免连续多条 user 拉长请求。
                _append_reminder(out, _reminder_text(content))
            else:
                out.append({"role": "system", "content": content})
    return out


def _append_reminder(out: list, block: str) -> None:
    """把一条提醒接到末尾；上一条也是提醒时合并，只留一个 user 消息。"""
    previous = out[-1] if out else None
    if previous is not None and previous.get("role") == "user" \
            and isinstance(previous.get("content"), str) \
            and previous["content"].lstrip().startswith("<system-reminder>"):
        previous["content"] = f"{previous['content']}\n{block}"
        return
    out.append({"role": "user", "content": block})


def _render_assistant_fields(payload: dict) -> str:
    """结构化字段按协议顺序渲染成字段行；空字段跳过。"""
    lines = []
    summary = payload.get("summary")
    if summary:
        lines.append(f"Summary: {summary}")
    emotion = payload.get("emotion")
    if emotion:
        lines.append(f"Emotion: {emotion}")
    for text in payload.get("speech_parts") or []:
        if str(text).strip():
            lines.append(f"Speech: {text}")
    for action in payload.get("actions") or []:
        line = _action_line(action)
        if line:
            lines.append(line)
    memory = payload.get("memory")
    if memory:
        lines.append(f"Memory: {memory}")
    for label in ("Mood", "Vitals"):
        line = _delta_line(label, payload.get(label.lower()))
        if line:
            lines.append(line)
    return "\n".join(lines)


def _action_line(action) -> str:
    """一条 Action 行：args 为位置参数，kwargs 为键值参数。"""
    if not isinstance(action, dict):
        return ""
    name = str(action.get("name") or "").strip()
    if not name:
        return ""
    parts = [name]
    parts.extend(str(value) for value in action.get("args") or [])
    parts.extend(f"{key}={value}" for key, value in (action.get("kwargs") or {}).items())
    return "Action: " + " ".join(parts)


def _delta_line(label: str, values) -> str:
    """Mood / Vitals 行：值统一带符号，整数不带小数点。"""
    if not isinstance(values, dict):
        return ""
    parts = []
    for key, value in values.items():
        try:
            parts.append(f"{key}{float(value):+g}")
        except (TypeError, ValueError):
            continue
    if not parts:
        return ""
    return f"{label}: " + " ".join(parts)


def _render_group(group: _Group, profile: Profile) -> list[dict]:
    channel = profile.tool_channel

    if channel == "native" and group.complete and group.calls:
        # aside 由 arguments 承载。arguments 为空时退回 content。
        content = (None if profile.replay_args_mode != "empty"
                   else (group.aside_text or None))
        message = {"role": "assistant", "content": content}
        message["tool_calls"] = []
        for call in group.calls:
            row = {"id": call.refs.get("tool_call_id", f"call_{call.seq}"),
                   "name": call.payload.get("name", ""),
                   "arguments": replay_args(call, profile.replay_args_mode)}
            signature = call.payload.get("thought_signature")
            if signature:
                row["thought_signature"] = signature
            message["tool_calls"].append(row)
        out = [message]
        # 结果必须按 calls 的顺序输出：Gemini 的 function_response 按顺序与 function_call 配对
        for call in group.calls:
            result = group.result_for(call)
            out.append({
                "role": "tool",
                "tool_call_id": call.refs.get("tool_call_id", f"call_{call.seq}"),
                "content": (result.payload.get("brief") or "操作已完成") if result else "操作结果未知",
            })
        return out

    aside_text = group.aside_text
    if channel == "none":
        return [{"role": "assistant", "content": aside_text}] if aside_text else []

    # 只有结果没有调用的组：正文按环境记录留下，不丢
    note = f"{_NOTE_PREFIX}\n" + join_briefs(group.calls or list(group.results.values()), group)
    if channel == "system-note":
        out = []
        if aside_text:
            out.append({"role": "assistant", "content": aside_text})
        out.append({"role": "system", "content": note})
        return out
    out = []
    if aside_text:
        out.append({"role": "assistant", "content": aside_text})
    out.append({"role": "user", "content": note})
    return out
