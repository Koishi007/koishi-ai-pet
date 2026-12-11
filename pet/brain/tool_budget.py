"""工具轮次的上下文卫生：单条结果裁剪、轮次与压力双阈值、重复调用提醒。"""

import json
import logging
from dataclasses import dataclass, field
from typing import Optional

from pet.config import config

logger = logging.getLogger(__name__)

# 单条工具结果的裁剪阈值，按 Unicode 码点计
PRUNE_THRESHOLD_CHARS = 8192
PRUNE_HEAD_CHARS = 4096
PRUNE_TAIL_CHARS = 1024
PRUNE_MARKER = "\n\n[... 工具结果中段已省略 ...]\n\n"

# 上下文压力上限的默认值，实际取值来自配置 LLM_TOOL_PRESSURE_TOKENS
CONTEXT_PRESSURE_TOKENS = 65536
# 一张附图的固定估算成本
IMAGE_TOKENS = 1000
# 每轮工具调用的实测均量
AVG_ROUND_TOKENS = 169
# 压力上限留出的轮次余量
MIN_HEADROOM_ROUNDS = 10

# 重复调用提醒的连续次数
REPEAT_THRESHOLDS = (3, 5, 8)
# 提醒里展示的参数长度
REPEAT_PREVIEW_CHARS = 200


def prune_text(text: str, threshold: int = PRUNE_THRESHOLD_CHARS,
               head: int = PRUNE_HEAD_CHARS, tail: int = PRUNE_TAIL_CHARS) -> str:
    """超长结果保留头尾，中段换成标记；不超阈值原样返回。"""
    if not isinstance(text, str):
        return text
    if len(text) <= threshold:
        return text
    if head + tail >= threshold:
        # 预算不足时只保留头部
        return text[:threshold]
    return f"{text[:head]}{PRUNE_MARKER}{text[-tail:]}"


def estimate_tokens(text: str) -> int:
    """token 估算：中文按 1.5、其余按 0.25。"""
    chinese = sum(1 for ch in (text or "") if "\u4e00" <= ch <= "\u9fff")
    other = len(text or "") - chinese
    return max(1, int(chinese * 1.5 + other * 0.25))


def messages_tokens(messages: list) -> int:
    """一轮请求的 token 估算：逐段累加，不先拼出整段字符串。"""
    total = 0
    for message in messages or []:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if isinstance(content, str):
            total += estimate_tokens(content)
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                if isinstance(part.get("text"), str):
                    total += estimate_tokens(part["text"])
                elif part.get("type") == "image" or part.get("image_url"):
                    total += IMAGE_TOKENS
        for call in message.get("tool_calls") or []:
            if isinstance(call, dict):
                total += estimate_tokens(str(call.get("arguments") or ""))
        total += estimate_tokens(str(message.get("role") or ""))
    return total


def tools_tokens(tools) -> int:
    """工具声明的 token 成本：名称、描述与参数 schema 逐项累加。"""
    total = 0
    for tool in tools or []:
        if not isinstance(tool, dict):
            continue
        total += estimate_tokens(str(tool.get("name") or ""))
        total += estimate_tokens(str(tool.get("description") or ""))
        try:
            total += estimate_tokens(json.dumps(tool.get("parameters") or {},
                                                ensure_ascii=False))
        except (TypeError, ValueError):
            total += estimate_tokens(str(tool.get("parameters") or ""))
    return total


@dataclass
class LoopBudget:
    """一次工具循环的预算判定：轮次与上下文压力谁先到谁生效。

    压力线约束整条请求：messages、工具声明与输出预留三者之和。
    """

    max_rounds: int
    pressure_tokens: int = -1
    schema_tokens: int = 0
    output_reserve: int = 0
    prune_threshold: int = PRUNE_THRESHOLD_CHARS
    rounds_done: int = 0
    pruned: int = 0
    hint_index: int = -1
    floor_applied: bool = False
    ceiling_tokens: int = 0

    def __post_init__(self):
        # 未显式给定时读配置
        if self.pressure_tokens < 0:
            try:
                self.pressure_tokens = int(
                    config.LLM_TOOL_PRESSURE_TOKENS or CONTEXT_PRESSURE_TOKENS)
            except (AttributeError, TypeError, ValueError):
                self.pressure_tokens = CONTEXT_PRESSURE_TOKENS
        # 构造时的取值即抬升硬上限：它代表调用方允许的整条请求规模
        self.ceiling_tokens = max(self.pressure_tokens, CONTEXT_PRESSURE_TOKENS)

    def set_schema_tokens(self, tools) -> None:
        """记录本轮工具声明的 token 成本；分组激活后每轮重算。"""
        self.schema_tokens = tools_tokens(tools)

    def total_tokens(self, messages: list) -> int:
        """整条请求的占用：messages + 工具声明 + 输出预留。"""
        return messages_tokens(messages) + self.schema_tokens + self.output_reserve

    def apply_floor(self, messages: list) -> None:
        """按基础上下文抬升压力上限，只抬一次，余量取最少轮次折算的 token。

        抬升上限是构造时的取值。
        """
        if self.floor_applied:
            return
        self.floor_applied = True
        base = messages_tokens(messages)
        rounds = min(self.max_rounds, MIN_HEADROOM_ROUNDS)
        floor = base + rounds * AVG_ROUND_TOKENS
        if self.pressure_tokens < floor:
            capped = min(floor, self.ceiling_tokens)
            logger.info(f"[ToolBudget] pressure raised {self.pressure_tokens} -> {capped} "
                        f"(base context {base}, {rounds} rounds)")
            self.pressure_tokens = capped

    def prune_tool_text(self, text: str) -> str:
        """裁剪一条工具结果，记录发生次数。"""
        out = prune_text(text, self.prune_threshold, PRUNE_HEAD_CHARS, PRUNE_TAIL_CHARS)
        if out is not text and len(out) < len(text or ""):
            self.pruned += 1
        return out

    def stop_reason(self, messages: list) -> Optional[str]:
        """还要不要继续下一轮：返回原因即停止，返回 None 继续。"""
        if self.rounds_exhausted():
            return "rounds"
        if self.pressure_hit(messages):
            return "pressure"
        return None

    def rounds_exhausted(self) -> bool:
        """轮次额度是否已用完。"""
        return self.rounds_done >= self.max_rounds

    def pressure_hit(self, messages: list) -> bool:
        """整条请求是否已到压力上限。"""
        return self.total_tokens(messages) >= self.pressure_tokens

    def note_round(self) -> None:
        self.rounds_done += 1

    def hint_text(self, messages: list, real_round: int) -> str:
        """给模型的额度提示：剩余轮次与上下文占用，接近上限时附收尾提示。"""
        remaining = max(0, self.max_rounds - real_round)
        low_threshold = max(1, -(-self.max_rounds // 10))
        used = self.total_tokens(messages)
        parts = [f"剩余工具轮次：{remaining}/{self.max_rounds}",
                 f"上下文约 {used}/{self.pressure_tokens} token"]
        tight = remaining <= low_threshold or used >= self.pressure_tokens * 3 // 4
        tail = "，额度快满了请尽快输出结论" if tight else ""
        head = "工具已执行，可直接输出最终行为（Summary+Speech(可多个)+Action），无需重复分析；" \
               "有值得记忆的信息才输出 Memory"
        return f"{head}（{'，'.join(parts)}{tail}）"


@dataclass
class RepeatGuard:
    """同一工具同一参数连续重复时提醒模型换方法；只建议，不阻止。"""

    thresholds: tuple = REPEAT_THRESHOLDS
    last_key: str = ""
    count: int = 0
    fired: set = field(default_factory=set)

    def observe(self, name: str, arguments) -> Optional[str]:
        """记一次调用；到阈值时返回提醒文本，否则 None。"""
        key = f"{name}|{_canonical(arguments)}"
        if key == self.last_key:
            self.count += 1
        else:
            self.last_key = key
            self.count = 1
            self.fired.clear()
        if self.count in self.thresholds and self.count not in self.fired:
            self.fired.add(self.count)
            return self._text(name, arguments)
        return None

    def reset(self) -> None:
        """清零重复计数。"""
        self.last_key = ""
        self.count = 0
        self.fired.clear()

    def _text(self, name: str, arguments) -> str:
        preview = str(arguments or "")
        if len(preview) > REPEAT_PREVIEW_CHARS:
            preview = preview[:REPEAT_PREVIEW_CHARS] + "…"
        return (f"你已连续 {self.count} 次用相同参数调用 {name}（{preview}）。"
                "先看上一次的结果，换个方法或直接结束这件事")


def _canonical(arguments) -> str:
    """参数规范化为键序无关的 JSON 文本。"""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments or "{}")
        except json.JSONDecodeError:
            return arguments
    try:
        return json.dumps(arguments or {}, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return str(arguments)
