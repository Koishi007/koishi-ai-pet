"""工具轮次：执行 LLM 请求的工具并循环，直到模型不再请求工具。"""

import json
import logging
from typing import Optional, Protocol

from pet.brain.tool_batch import DEFAULT_FAILURE_HINT, FAILURE_HINTS, execute_tool_batch
from pet.brain.tool_budget import LoopBudget, RepeatGuard
from pet.brain.output import BehaviorOutput, CancelledError
from pet.brain.parsing import ordered_tool_calls, parse_behavior
from pet.tools.executor import ToolExecutor
from pet.tools.output import render_failure, render_text

logger = logging.getLogger(__name__)

# 失败视图的下一步提示：只进当轮视图，不进历史。
# 这里只放引擎自己产生的错误码；工具私有的码由工具在返回里带 hint。
_FAILURE_HINTS = FAILURE_HINTS
_DEFAULT_FAILURE_HINT = DEFAULT_FAILURE_HINT


class ToolSession(Protocol):
    """工具轮次需要的会话能力：轮次策略、工具开关、分组激活与流式回传。"""

    # 元工具
    meta_tool_names: frozenset

    # 元工具调用安全上限
    meta_tool_max_rounds: int

    # 只读回忆类工具
    recall_tool_names: frozenset

    # 模型是否支持视觉；
    has_vision: bool

    def tools_param(self, enable_tools: Optional[bool]) -> Optional[list]: ...

    def activate_groups(self, name: str, result, arguments: dict) -> None: ...

    def note_progress(self) -> None: ...

    def speak_aside(self, text: str) -> None: ...

    def end_aside(self) -> None: ...

    def executor(self) -> ToolExecutor: ...

    def cancelled(self) -> bool: ...

    def stream(self, messages: list, max_tokens: int, tools, thinking: Optional[bool], *,
               tag: str, on_chunk=None, on_stream_end=None): ...


def run_tool_loop(messages: list, tool_calls_map: dict, first_content: str, session: ToolSession, *,
                  on_chunk=None, on_stream_end=None, tag: str = "",
                  max_rounds: int = 5, max_tokens: int = 4000,
                  speech_streamed: bool = False,
                  enable_tools: Optional[bool] = None,
                  thinking: Optional[bool] = None) -> BehaviorOutput:
    """元工具调用不消耗 max_rounds 配额，只有执行了非元工具才计入一轮。"""
    executor = session.executor()
    cancel_check = getattr(session, "cancelled", None)
    current_messages = list(messages)
    final_instruction_added = False

    # 仅当 Speech 被实际流式发送时才标记 speech_streamed=True
    _chunk_invoked = [False]
    _wrapped_chunk = None
    if on_chunk:
        def _wrapped_chunk(delta: str):
            _chunk_invoked[0] = True
            on_chunk(delta)

    real_round = 0  # 实际（非元工具）调用轮次计数
    meta_round = 0  # 元工具调用总轮次（安全防护）
    display_round = 0  # 仅用于日志展示
    used_recall = False  # 整次工具循环里是否用过回忆类工具
    recall_instruction_added = False
    budget = LoopBudget(max_rounds=max_rounds)
    budget.set_schema_tokens(session.tools_param(enable_tools))
    budget.apply_floor(current_messages)
    repeat = RepeatGuard()
    hard_stopped = False

    while real_round < max_rounds:
        stop = budget.stop_reason(current_messages)
        if stop == "pressure":
            logger.warning(f"[Behavior] context pressure reached, stop after {real_round} rounds")
            break
        session.note_progress()
        meta_round += 1
        display_round += 1
        if meta_round > session.meta_tool_max_rounds:
            logger.warning(f"[Behavior] reached META_MAX_ROUNDS={session.meta_tool_max_rounds}, force terminate")
            hard_stopped = True
            break

        tool_calls = ordered_tool_calls(tool_calls_map)
        assistant_msg = {"role": "assistant", "tool_calls": tool_calls}
        if first_content.strip():
            assistant_msg["content"] = first_content
        current_messages.append(assistant_msg)

        sorted_indices = sorted(tool_calls_map.keys())
        call_list = [tool_calls_map[idx] for idx in sorted_indices]
        batches = execute_tool_batch(
            call_list, executor, session,
            speak_aside=getattr(session, "speak_aside", None),
            cancel_check=cancel_check)
        if cancel_check is not None and cancel_check():
            raise CancelledError("工具调用被新请求取消")
        tool_results = {idx: item for idx, item in zip(sorted_indices, batches)}

        all_meta = all(
            tool_calls_map[idx]["name"] in session.meta_tool_names
            for idx in sorted_indices
        )

        # 按 index 排序后依次 append
        round_images = []
        repeat_notes = []
        for idx in sorted_indices:
            item = tool_results[idx]
            tc = item.call
            result = item.result
            current_messages.append({
                "role": "tool",
                "tool_call_id": tc["id"],
                "content": budget.prune_tool_text(item.text),
            })
            logger.info(f"[Behavior] tool_round_{display_round} {tc['name']} -> {'OK' if result.ok else 'FAIL'}")
            note = repeat.observe(tc["name"], tc.get("arguments"))
            if note:
                repeat_notes.append(note)
            images = result.meta.get("images") or []
            if images and session.has_vision:
                # 图片只在当轮上下文里，工具记录留一条可再次读取的引用
                for image in images:
                    round_images.append((
                        {"mime": image.get("mime", "image/png"),
                         "data": image.get("base64", "")},
                        image.get("caption") or tc["name"],
                    ))

            # 搜索工具执行后自动激活匹配的分组
            try:
                arguments = json.loads(tc["arguments"] or "{}")
            except json.JSONDecodeError:
                arguments = {}
            session.activate_groups(tc["name"], result, arguments)

            if tc["name"] in session.recall_tool_names:
                used_recall = True

        # 重复调用提醒：只建议不阻止，放在本轮结果之后
        for note in repeat_notes:
            current_messages.append({"role": "user", "content": note})

        # tool 角色只承载文本，图片另起一条 user 消息附在紧接的一次请求里
        image_msg = None
        if round_images:
            parts = [{"type": "text", "text": "附图：本轮工具读取到的画面。"}]
            for payload, source in round_images:
                parts.append({"type": "text", "text": f"来源：{source}"})
                parts.append({"type": "image", "mime": payload["mime"],
                              "data": payload["data"]})
            image_msg = {"role": "user", "content": parts}
            current_messages.append(image_msg)

        # 非元工具轮次才计数
        if not all_meta:
            real_round += 1
            budget.note_round()

        if used_recall and not recall_instruction_added:
            recall_instruction_added = True
            current_messages.append({
                "role": "user",
                "content": "这些是你想起来的记忆，本来就在库里，自然说出来即可，不必再输出 Memory 行"
            })

        # 额度提示
        if not all_meta:
            hint = budget.hint_text(current_messages, real_round)
            if hint:
                if not final_instruction_added:
                    current_messages.append({"role": "user", "content": hint})
                    final_instruction_added = True
                    budget.hint_index = len(current_messages) - 1
                elif 0 <= budget.hint_index < len(current_messages):
                    current_messages[budget.hint_index]["content"] = hint

        # 再次调用 LLM（每轮重建 tools_param，包含新激活的分组）
        _chunk_invoked[0] = False
        round_tools = session.tools_param(enable_tools)
        budget.set_schema_tokens(round_tools)
        logger.info(f"[Behavior] tool_round_{display_round} tools={len(round_tools or [])}")
        content, new_tool_calls = session.stream(
            current_messages, tools=round_tools,
            max_tokens=max_tokens, thinking=thinking,
            tag=f"{tag}_round_{display_round}", on_chunk=_wrapped_chunk,
            on_stream_end=on_stream_end,
        )
        if image_msg is not None:
            # 图片只随这一次请求发送，后续轮次不再重复上传
            current_messages = [m for m in current_messages if m is not image_msg]
        if _chunk_invoked[0]:
            speech_streamed = True

        if on_stream_end:
            on_stream_end()

        if not new_tool_calls:
            # LLM 不再请求工具，解析最终行为。
            result = parse_behavior(content, action_fallback=False)
            result.speech_streamed = speech_streamed
            result.used_tools = real_round > 0
            return result

        first_content = content
        tool_calls_map = new_tool_calls

    stop = "meta" if hard_stopped else (budget.stop_reason(current_messages) or "rounds")
    logger.warning(
        f"[Behavior] tool loop stopped by {stop} after {real_round} rounds "
        f"(pruned={budget.pruned}, max_rounds={max_rounds})")
    result = parse_behavior(first_content, action_fallback=False)
    result.speech_streamed = speech_streamed
    result.used_tools = real_round > 0
    return result
