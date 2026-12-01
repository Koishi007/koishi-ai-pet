"""单轮计算：拼上下文、带工具调模型、执行工具、解析输出。在工作线程执行，不修改会话状态。"""

import logging
import time

from pet.brain.projection import Budget, Profile, project
from pet.brain.tool_batch import execute_tool_batch
from pet.brain.tool_budget import LoopBudget, RepeatGuard
from pet.config import config
from pet.playtogether import playtogether_prompts as prompts
from pet.playtogether.input_types import lookup
from pet.playtogether.playtogether_output import PlaytogetherSessionOutput, parse
from pet.playtogether.playtogether_prompts import build_system_prompt
from pet.tools.executor import ToolExecutor

logger = logging.getLogger(__name__)

def _max_rounds() -> int:
    """轮次预算。"""
    return config.LLM_TOOL_MAX_ROUNDS

# 对话条数里留给工具组的比例，与桌面投影同一口径
_GROUP_RATIO = 0.4

_TURN_STEPS = prompts.TURN_STEPS


def _age_text(ts: float, now: float) -> str:
    """条目在队列里等了多久；未记时间的条目不标。"""
    if not ts or not now:
        return ""
    seconds = now - ts
    if seconds < prompts.AGE_FLOOR_S:
        return ""
    for unit, label in prompts.AGE_UNITS:
        if seconds >= unit:
            return f"[{int(seconds // unit)} {label}] "
    return ""


def _block_of(entries: list, now: float = 0.0) -> list[tuple[str, str, list]]:
    """按类型把条目分块，同类型的合成一块，顺序按首次出现。

    `label` 为空的类型不进 user 段。
    """
    blocks: dict[str, tuple[str, str, list]] = {}
    for entry in entries:
        try:
            spec = lookup(getattr(entry, "type", ""))
        except KeyError:
            spec = None
        label = spec.label if spec else ""
        if not label:
            continue
        text = _age_text(getattr(entry, "ts", 0.0), now) + entry.text
        block = blocks.get(label)
        if block is None:
            blocks[label] = (label, spec.hint, [text])
        else:
            block[2].append(text)
    return list(blocks.values())


class PlaytogetherTurn:
    """游戏会话的一次调用。`complete` 返回带 `content` 与 `tool_calls` 的结果。"""

    def __init__(self, complete, playtogether_name: str, guide=None, tools=None, observe=None,
                 history=None, record_tool_events=None, memory=None,
                 narrate=None, speak_aside=None, max_rounds: int | None = None,
                 now=None, owns=None):
        self._complete = complete
        self._playtogether_name = playtogether_name
        self._guide = guide or (lambda: "")
        self._tools = tools or (lambda: [])
        self._observe = observe or (lambda: "")
        self._history = history or (lambda skip=(): [])
        self._record_tool_events = record_tool_events or (lambda *args: None)
        self._memory = memory or (lambda: "")
        self._narrate_hook = narrate or (lambda output: None)
        self._speak_aside = speak_aside or (lambda text: None)
        self._max_rounds = max_rounds
        self._now = now or time.monotonic
        self._owns = owns

    @property
    def max_rounds(self) -> int:
        """本轮的轮次上限；未显式指定时现读配置。"""
        return self._max_rounds if self._max_rounds is not None else _max_rounds()

    def __call__(self, entries: list, note: str | None, skip: tuple = (),
                 token: object | None = None) -> PlaytogetherSessionOutput:
        messages = self._build_messages(entries, note, skip)
        return self._converse(messages, token)

    def _build_messages(self, entries: list, note: str | None, skip: tuple) -> list:
        """系统提示 + 本会话历史 + 本轮状态与触发原因；系统前缀逐轮不变。"""
        state = self._scene()
        blocks = [prompts.section(prompts.STATE_TITLE) + prompts.STATE_NOTE
                  + ("\n" + state if state else "")]
        why = [prompts.section(prompts.WHY_TITLE)]
        for label, hint, texts in _block_of(entries, self._now()):
            why.append(prompts.block(label) + "\n" + "\n".join(texts))
            if hint:
                why.append(hint)
        if note:
            why.append(note)
        if len(why) > 1:
            blocks.append("\n\n".join(why))
        current = "\n\n".join(blocks) + "\n\n" + _TURN_STEPS
        return [
            *self._merge_system(self._history(skip)),
            {"role": "user", "content": current},
        ]

    def _merge_system(self, history: list) -> list:
        """把历史里的 system 消息并进主 system 提示：部分后端要求 system 唯一且位于首位。"""
        notes = [str(message.get("content") or "") for message in history
                 if message.get("role") == "system"]
        dialog = [message for message in history if message.get("role") != "system"]
        system = build_system_prompt(self._playtogether_name, self._guide(), self._memory_text())
        if notes:
            system = system + "\n\n[上下文备注]\n" + "\n".join(notes)
        return [{"role": "system", "content": system}, *dialog]

    def _memory_text(self) -> str:
        """本局召回的记忆正文；召回失败不影响本轮。"""
        try:
            return self._memory() or ""
        except Exception as e:
            logger.warning(f"[PlaytogetherTurn] memory recall failed: {e}")
            return ""

    def _scene(self) -> str:
        try:
            return self._observe() or ""
        except Exception as e:
            logger.warning(f"[PlaytogetherTurn] observe failed: {e}")
            return ""

    def _converse(self, messages: list, token: object | None = None) -> PlaytogetherSessionOutput:
        """调模型；模型请求工具时先播这一轮的台词，再执行工具。

        `token` 是协作式取消令牌，与 `is_current` 配对：工具轮次边界上令牌失效就收手，
        不再发起下一次调用，也不再下发工具。
        """
        tools = self._tools()
        content = ""
        calls: list = []
        rounds = self.max_rounds
        budget = LoopBudget(max_rounds=rounds)
        budget.apply_floor(messages)
        repeat = RepeatGuard()
        # 请求次数是工具轮次加一：最后一轮只取结论，不再执行工具
        for _ in range(rounds + 1):
            if token is not None and not self._is_current(token):
                logger.info("[PlaytogetherTurn] call cancelled, stop before model call")
                return parse(content)
            # 压力判定在请求之前
            if budget.pressure_hit(messages):
                logger.warning(
                    f"[PlaytogetherTurn] stop by pressure after {budget.rounds_done} rounds")
                return parse(content)
            content, calls = self._complete(messages, tools=tools or None)
            if not calls:
                return parse(content)
            if token is not None and not self._is_current(token):
                logger.info("[PlaytogetherTurn] call cancelled, drop pending tool calls")
                return parse(content)
            if budget.rounds_exhausted():
                logger.warning(
                    f"[PlaytogetherTurn] reached MAX_TOOL_ROUNDS={rounds} "
                    f"(pruned={budget.pruned})")
                return parse(content)
            # 工具调用那一轮的正文先播出去：动作一旦下发就会在游戏里发生
            self._narrate(parse(content))
            messages = self._with_tool_round(messages, content, calls, budget)
            budget.note_round()
            for call in calls:
                note = repeat.observe(call.get("name", ""), call.get("arguments"))
                if note:
                    messages = [*messages, {"role": "user", "content": note}]
        logger.warning(
            f"[PlaytogetherTurn] reached MAX_TOOL_ROUNDS={rounds} "
            f"(pruned={budget.pruned})")
        return parse(content)

    def _is_current(self, token: object) -> bool:
        """令牌是否仍属当前调用；会话没给判据时一律视为当前。"""
        if self._owns is None:
            return True
        try:
            return bool(self._owns(token))
        except Exception as e:
            logger.warning(f"[PlaytogetherTurn] owns check failed: {e}")
            return True

    def _narrate(self, output: PlaytogetherSessionOutput) -> None:
        """播报工具轮次的中间输出；最终输出的落地由会话负责。"""
        if not (output.speech or output.emotion):
            return
        try:
            self._narrate_hook(output)
        except Exception as e:
            logger.warning(f"[PlaytogetherTurn] narrate failed: {e}")

    def _with_tool_round(self, messages: list, content: str, calls: list, budget=None) -> list:
        """执行一批工具，把调用与结果按协议追加成消息；超长结果按预算裁剪。"""
        assistant = {"role": "assistant", "tool_calls": [
            {"id": call["id"], "name": call["name"], "arguments": call["arguments"]}
            for call in calls]}
        if content.strip():
            assistant["content"] = content
        out = [*messages, assistant]
        recorder = _Recorder(self._record_tool_events)
        batches = execute_tool_batch(calls, ToolExecutor(), recorder,
                                     speak_aside=self._speak_aside)
        for call, batch in zip(calls, batches):
            text = budget.prune_tool_text(batch.text) if budget is not None else batch.text
            out.append({"role": "tool", "tool_call_id": call["id"], "content": text})
        return out


class _Recorder:
    """`execute_tool_batch` 需要的最小会话协议：记账，不参与工具发现与旁白。"""

    meta_tool_names = frozenset()
    meta_tool_max_rounds = 0
    recall_tool_names = frozenset()
    has_vision = False

    def __init__(self, record_tool_events):
        self._record_tool_events = record_tool_events

    def tools_param(self, enable_tools):
        return None

    def activate_groups(self, name, result, arguments: dict):
        return None

    def note_progress(self):
        return None

    def speak_aside(self, text: str):
        return None

    def end_aside(self):
        return None

    def executor(self):
        return ToolExecutor()

    def stream(self, *args, **kwargs):
        raise NotImplementedError("元工具多轮由 PlaytogetherTurn 自己驱动")

    def record_tool_events(self, group_id, calls, results):
        self._record_tool_events(group_id, calls, results)


def history_messages(store, session_id: str, adapter, now: float,
                     skip: tuple = ()) -> list:
    """从事件日志投影本会话历史；`skip` 里的序号不进历史。"""
    if store is None or not getattr(store, "available", False) or not session_id:
        return []
    try:
        events = store.load(session_id=session_id)
    except Exception as e:
        logger.warning(f"[PlaytogetherTurn] load events failed: {e}")
        return []
    if skip:
        dropped = set(skip)
        events = [event for event in events if event.seq not in dropped]
    profile = Profile(name="native", tool_channel="native",
                      replay_args_mode=config.NATIVE_REPLAY_ARGS)
    try:
        return project(events, profile, playtogether_budget(adapter, now))
    except Exception as e:
        logger.warning(f"[PlaytogetherTurn] projection failed: {e}")
        return []


def playtogether_budget(adapter=None, now: float = 0.0) -> Budget:
    """游戏会话的投影配额。"""
    quota = adapter.context_quota() if adapter is not None else {
        "entries": 200, "tokens": 32768, "groups": 40}
    max_entries = quota["entries"]
    return Budget(
        max_entries=max_entries,
        # 显式传值：`_Item.text()` 对工具组只返回 aside 文本，按比例派生会低估 token
        max_groups=quota["groups"],
        max_tokens=quota["tokens"],
        max_summaries=max(1, int(max_entries * _GROUP_RATIO)),
        now=now,
    )
