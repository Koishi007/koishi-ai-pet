"""游戏会话的输出规范：`PlaytogetherSessionOutput` 与行标签解析。字段集不含 `Action`/`Mood`/`Vitals`。"""

import re
from dataclasses import dataclass, field
from typing import Optional

# 表情名与 payload 版本号与桌面共用同一份定义
from pet.brain.events import ASSISTANT_TURN_VERSION
from pet.brain.output import normalize_emotion

# 桌面规范的标签：出现即跳过，不能当成上一个字段的续行
_FOREIGN_TAGS = tuple(
    re.compile(rf"^\s*{name}[:：]", re.IGNORECASE)
    for name in ("Action", "Mood", "Vitals")
)

# 标签：只认游戏会话定义的五个，未知标签按正文丢弃
_TAGS: dict[str, re.Pattern] = {
    "summary": re.compile(r"^\s*Summary[:：]", re.IGNORECASE),
    "speech": re.compile(r"^\s*Speech[:：]", re.IGNORECASE),
    "emotion": re.compile(r"^\s*Emotion[:：]", re.IGNORECASE),
    "goal": re.compile(r"^\s*Goal[:：]", re.IGNORECASE),
    "memory": re.compile(r"^\s*Memory[:：]", re.IGNORECASE),
}

# 只剩占位标记的行不算内容
_SILENCE_MARKERS = ("none", "null", "无")


@dataclass
class PlaytogetherSessionOutput:
    """一次游戏会话决策的输出；`goal` 落库前拼进 `summary`，`memory` 交给记忆库。"""
    summary: str = ""
    speech: Optional[str] = None
    emotion: Optional[str] = None
    goal: Optional[str] = None
    memory: Optional[str] = None
    raw: Optional[str] = field(default=None, repr=False)

    def has_fields(self) -> bool:
        return bool(self.summary or self.speech or self.emotion)

    def history_summary(self) -> str:
        """进历史的那一行：`summary` 之后拼上目标。"""
        text = self.summary.strip()
        if not self.goal:
            return text
        return f"{text} | 目标: {self.goal.strip()}"

    def assistant_fields(self) -> dict:
        """落库的结构化字段：投影白名单里的三项加 payload 版本号。"""
        fields = {"v": ASSISTANT_TURN_VERSION}
        summary = self.history_summary()
        if summary:
            fields["summary"] = summary
        if self.emotion:
            fields["emotion"] = self.emotion
        if self.speech:
            fields["speech_parts"] = [self.speech]
        return fields


def _clean(raw: str) -> Optional[str]:
    text = (raw or "").strip()
    if not text or text.lower() in _SILENCE_MARKERS:
        return None
    return text


def parse(content: str) -> PlaytogetherSessionOutput:
    """解析一段模型响应；未知标签与未标注的正文都不进输出。"""
    output = PlaytogetherSessionOutput(raw=content)
    current: Optional[str] = None
    acc: dict[str, list[str]] = {name: [] for name in _TAGS}

    for line in (content or "").splitlines():
        matched = None
        for name, pattern in _TAGS.items():
            if pattern.match(line):
                matched = name
                acc[name].append(pattern.sub("", line, count=1))
                break
        if matched is not None:
            current = matched
            continue
        if any(pattern.match(line) for pattern in _FOREIGN_TAGS):
            current = None
            continue
        if current is not None:
            acc[current].append(line)

    output.summary = _clean("\n".join(acc["summary"])) or ""
    output.speech = _clean("\n".join(acc["speech"]))
    output.goal = _clean("\n".join(acc["goal"]))
    output.memory = _clean("\n".join(acc["memory"]))
    emotions = normalize_emotion("\n".join(acc["emotion"]))
    output.emotion = ", ".join(emotions) if emotions else None
    return output

