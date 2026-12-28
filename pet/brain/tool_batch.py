"""工具批执行：派发、执行、记账与渲染。"""

import concurrent.futures
import json
import logging

from pet.config import config
from pet.brain.events import new_group_id
from pet.tools.executor import ToolCall, ToolExecutor, ToolResult
from pet.tools.output import (RECORD_LIMIT, ImageBlock, render_failure, render_record,
                              render_text, render_turn, validate)
from pet.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)

FAILURE_HINTS = {
    "bad_arguments": "检查参数名与类型后重试。",
    "bad_param": "按方法描述里的字段名重试；数组参数直接给 JSON 数组，不要序列化成字符串。",
    "timeout": "稍后重试，或换用其他工具；有副作用的操作不要重复调用。",
    "handler_error": "稍后重试，或换用其他工具。",
    "unknown_tool": "检查工具名是否存在于工具列表，并使用完整函数名重新调用；动作名不能当作工具。",
    "output_violation": "换用其他工具，或调整输入避免触发该输出。",
}
DEFAULT_FAILURE_HINT = "根据错误信息调整后重试。"


class BatchResult:
    """一条工具调用的执行结果，供外层循环拼消息与记账。"""
    def __init__(self, index, call, result, text, aside):
        self.index = index
        self.call = call
        self.result = result
        self.text = text
        self.aside = aside

    @property
    def ok(self) -> bool:
        return bool(self.result.ok)


def failure_hint(result) -> str:
    """失败视图的下一步提示；优先用工具自带的那条。"""
    return (getattr(result, "hint", "")
            or FAILURE_HINTS.get(result.error_code, DEFAULT_FAILURE_HINT))


def is_serial(full_name: str) -> bool:
    """按工具声明判断同批是否需要串行；未注册按串行无要求处理。"""
    tool_name = full_name.split("__", 1)[0]
    tool = TOOL_REGISTRY.get_tool(tool_name)
    return bool(tool and getattr(tool, "serial", False))


def execute_tool_batch(calls: list, executor: ToolExecutor, session,
                       speak_aside=None, record=True, cancel_check=None) -> list[BatchResult]:
    """执行一批工具调用：派发、执行、记账，返回每条结果。"""
    indices = list(range(len(calls)))
    order = sorted(indices)
    results = _dispatch(calls, order, executor, session, speak_aside, cancel_check)
    batches = [results[index] for index in sorted(results)]
    if record:
        _record(session, calls, order, {item.index: item for item in batches})
    return batches


def _dispatch(calls: list, indices: list, executor: ToolExecutor, session,
              speak_aside, cancel_check=None) -> dict:
    """执行一批调用，返回 {index: BatchResult}。"""
    has_stateful = any(is_serial(calls[index]["name"]) for index in indices)
    use_parallel = config.LLM_TOOL_PARALLEL and len(indices) > 1 and not has_stateful

    results: dict = {}
    if use_parallel:
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(indices)) as pool:
            futures = {
                pool.submit(_exec_one, calls, index, executor, session, speak_aside,
                            cancel_check): index
                for index in indices
            }
            for future in concurrent.futures.as_completed(futures):
                item = future.result()
                results[item.index] = item
    else:
        for index in indices:
            item = _exec_one(calls, index, executor, session, speak_aside, cancel_check)
            results[item.index] = item
    return results


def _parse_args(raw) -> dict:
    """把 arguments 解成 dict；模型给的形态不合法时按空参数处理。"""
    try:
        args = json.loads(raw or "{}")
    except (json.JSONDecodeError, TypeError, RecursionError):
        return {}
    return args if isinstance(args, dict) else {}


def _exec_one(calls: list, index: int, executor: ToolExecutor, session,
              speak_aside, cancel_check=None) -> BatchResult:
    """执行单个调用：校验参数、跑 handler、校验输出契约、渲染失败视图。"""
    call_spec = calls[index]
    if _cancelled(cancel_check):
        result = ToolResult(name=call_spec["name"], error_code="cancelled",
                            error_message="工具调用被新请求取消")
        blocks = render_failure(call_spec["name"], result.error_code,
                                result.error_message, failure_hint(result))
        return BatchResult(index, call_spec, result, render_text(blocks), None)
    args = _parse_args(call_spec.get("arguments"))
    # 通用 aside 参数：模型调用工具时可带自言自语，播出后不传给 handler
    aside = args.pop("aside", None)
    if aside and speak_aside is not None:
        logger.info(f"[ToolBatch] tool_call aside: {aside}")
        speak_aside(str(aside))
    try:
        tool_call = ToolCall(name=call_spec["name"], args=args,
                             id=call_spec.get("id", ""))
        if cancel_check is None:
            result = executor.execute_one(tool_call)
        else:
            result = executor.execute_one(tool_call, cancel_check=cancel_check)
    finally:
        if aside and speak_aside is not None:
            _end_aside(session)
    if not result.ok:
        blocks = render_failure(call_spec["name"], result.error_code, result.error_message,
                                failure_hint(result))
        return BatchResult(index, call_spec, result, render_text(blocks), aside)

    definition = result.output_schema
    problems = validate(definition, result.output)
    if problems:
        logger.warning(f"[ToolBatch] {call_spec['name']} 输出不符合 schema: {problems[:3]}")
        result.error_code = "output_violation"
        result.error_message = problems[0]
        blocks = render_failure(call_spec["name"], result.error_code, result.error_message,
                                failure_hint(result))
        return BatchResult(index, call_spec, result, render_text(blocks), aside)

    blocks = render_turn(definition, result.output)
    text = render_text(blocks)
    images = [block for block in blocks if isinstance(block, ImageBlock)]
    if images:
        result.meta["images"] = [
            {"base64": block.base64, "mime": block.mime, "caption": block.caption}
            for block in images
        ]
    result.meta["record"] = render_record(definition, result.output)
    return BatchResult(index, call_spec, result, text or "操作已完成", aside)


def _cancelled(cancel_check) -> bool:
    if cancel_check is None:
        return False
    try:
        return bool(cancel_check())
    except Exception:
        return False


def _end_aside(session) -> None:
    ender = getattr(session, "end_aside", None)
    if ender is not None:
        ender()


def tool_brief(result, result_text: str = "") -> str:
    """历史短句：失败取错误消息，成功取结果首行；截 120 字符。"""
    text = ""
    if not result.ok:
        text = str(result.error_message or "").strip()
    if not text and result_text:
        stripped = result_text.strip()
        head = stripped.splitlines()[0].strip() if stripped else ""
        if head and not head.startswith(("{", "[")):
            text = head
    return (text or ("操作已完成" if result.ok else "操作失败"))[:RECORD_LIMIT]


def _record(session, calls: list, indices: list, results: dict) -> None:
    """把这一批写成同组事件。"""
    recorder = getattr(session, "record_tool_events", None)
    if recorder is None:
        return
    group_id = new_group_id()
    call_rows, result_rows = [], []
    for index in indices:
        item = results[index]
        call_rows.append({
            "id": item.call["id"], "name": item.call["name"],
            "args": _parse_args(item.call.get("arguments")),
            "thought_signature": item.call.get("thought_signature", ""),
            "side_effect": TOOL_REGISTRY.is_side_effect(item.call["name"]),
        })
        result_rows.append({
            "tool_call_id": item.call["id"], "ok": bool(item.result.ok),
            "brief": item.result.meta.get("record") or tool_brief(item.result, item.text),
            "raw": item.text,
        })
    try:
        recorder(group_id, call_rows, result_rows)
    except Exception:
        logger.exception("[ToolBatch] record tool events failed")
