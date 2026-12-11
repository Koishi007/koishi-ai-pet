"""工具轮次：执行 LLM 请求的工具并循环，直到模型不再请求工具。

留在 brain 内不上提 agent：轮次预算、分组激活与最终行为解析都属于「一次决策」的编排，
会话能力通过 ToolSession 注入。
"""

import json
import logging
from typing import Optional, Protocol

from pet.brain.tool_batch import DEFAULT_FAILURE_HINT, FAILURE_HINTS, execute_tool_batch
from pet.brain.tool_budget import LoopBudget, RepeatGuard
from pet.brain.output import BehaviorOutput
from pet.brain.parsing import ordered_tool_calls, parse_behavior
from pet.tools.executor import ToolExecutor
from pet.tools.output import render_failure, render_text

logger = logging.getLogger(__name__)

# 失败视图的下一步提示：只进当轮视图，不进历史。
# 这里只放引擎自己产生的错误码；工具私有的码由工具在返回里带 hint。
_FAILURE_HINTS = FAILURE_HINTS
_DEFAULT_FAILURE_HINT = DEFAULT_FAILURE_HINT


class ToolSession(Protocol):
    """工具轮次需要的会话能力：轮次策略、工具开关、分组激活与流式回传。

    三个策略常量由会话提供，测试与将来的多策略实现都改这里，不改轮次实现。
    `executor` 返回 `ToolResult`，`stream` 返回 (原始输出文本, tool_calls 表)。
    """

    # 元工具（工具发现/觅食/游戏类）不消耗实际工具调用轮次
    meta_tool_names: frozenset

    # 元工具调用安全上限：元工具不占配额，需要独立上限防死循环
    meta_tool_max_rounds: int

    # 只读回忆类工具：结果本就在记忆库里，无需再写 Memory 行
    recall_tool_names: frozenset

    # 模型是否支持视觉；工具返回的图片只在此为真时进入下一轮消息
    has_vision: bool

    def tools_param(self, enable_tools: Optional[bool]) -> Optional[list]: ...

    def activate_groups(self, name: str, result, arguments: dict) -> None: ...

    def note_progress(self) -> None: ...

    def speak_aside(self, text: str) -> None: ...

    def end_aside(self) -> None: ...

    def executor(self) -> ToolExecutor: ...

    def stream(self, messages: list, max_tokens: int, tools, thinking: Optional[bool], *,
               tag: str, on_chunk=None, on_stream_end=None): ...


def run_tool_loop(messages: list, tool_calls_map: dict, first_content: str, session: ToolSession, *,
                  on_chunk=None, on_stream_end=None, tag: str = "",
                  max_rounds: int = 5, max_tokens: int = 4000,
                  speech_streamed: bool = False,
                  enable_tools: Optional[bool] = None,
                  thinking: Optional[bool] = None) -> BehaviorOutput:
    """tool_search / list_groups 等元工具不消耗 max_rounds 配额，
    仅当至少执行了一个非元工具时，才计入一轮。
    """
    executor = session.executor()
    current_messages = list(messages)
    final_instruction_added = False  # 最终轮精简指令是否已追加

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
    budget = LoopBudget(max_rounds=max_rounds, output_reserve=max_tokens)
    budget.set_schema_tokens(session.tools_param(enable_tools))
    budget.apply_floor(current_messages)
    repeat = RepeatGuard()
    hard_stopped = False

    while real_round < max_rounds:
        stop = budget.stop_reason(current_messages)
        if stop == "pressure":
            logger.warning(f"[Behavior] context pressure reached, stop after {real_round} rounds")
            break
        session.note_progress()  # 每轮工具调用都算进展，长流程不被看门狗误杀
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
            speak_aside=getattr(session, "speak_aside", None))
        tool_results = {idx: item for idx, item in zip(sorted_indices, batches)}

        # 判断本轮是否全为元工具调用（不消耗实际轮次配额）
        all_meta = all(
            tool_calls_map[idx]["name"] in session.meta_tool_names
            for idx in sorted_indices
        )

        # 按 index 排序后依次 append（保持顺序一致性）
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

        # 回忆结果衔接：想起的内容已在库里，避免模型再写一遍 Memory 行
        if used_recall and not recall_instruction_added:
            recall_instruction_added = True
            current_messages.append({
                "role": "user",
                "content": "这些是你想起来的记忆，本来就在库里，自然说出来即可，不必再输出 Memory 行"
            })

        # 额度提示：只在第一次追加，之后改同一条消息的正文，避免每轮多一条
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

        # 每轮输出都是语义独立的一段：不在轮次边界断句，下一轮的 Speech
        # 会接在没有收尾的上一句里，两句拼进同一个气泡。
        # 调用方的 on_stream_end 自带「本句是否已开头」的守卫，没有副作用。
        if on_stream_end:
            on_stream_end()

        if not new_tool_calls:
            # LLM 不再请求工具，解析最终行为。空解析保持为空：兜底 sit 由入口在
            # 修复轮之后补，否则 sit 会让空响应看起来非空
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
