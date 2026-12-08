"""与 AI 通信的一次决策编排：三条管线（自主/对话/交互）的入口、锁与降级。"""

from datetime import datetime
import logging
import threading

from pet.brain.base import BrainMixin
from pet.brain.budget import output_budget
from pet.brain.context_builder import ContextBuilder
from pet.brain.llm_client import LLMClient
from pet.brain.llm_gateway import LlmGateway
from pet.brain.llm_stats import LlmStats
from pet.brain.local_fallback import chat_decide_local, decide_local, interact_decide_local
from pet.brain.output import ActionStep, BehaviorOutput, CancelledError
from pet.brain.parsing import BehaviorParser, parse_behavior, parse_stream_chunks
from pet.brain.repair import (repair_messages, retry_if_incomplete,
                              action_requirement, RETRY_TEMPERATURE)
from pet.brain.summary import (SummaryHooks, claim as summary_claim,
                               flush_summaries, release as summary_release,
                               summarize_with_llm)
from pet.brain.tool_loop import run_tool_loop
from pet.tools.executor import ToolExecutor
from pet.config import config
from pet.tools.context import TOOL_CTX
from pet.tools.registry import GROUP_NOT_TO_LIST, TOOL_REGISTRY

logger = logging.getLogger(__name__)

_ARGS_LOG_LIMIT = 500

# 修复轮回传的上轮原文上限：容得下完整字段行，模型才能只补缺失字段
_REPAIR_SAMPLE_LIMIT = 1000


def _one_line(text: str) -> str:
    """换行折成字面 \\n。"""
    return str(text).replace("\r\n", "\n").replace("\n", "\\n")


def _msg_brief(message: dict) -> str:
    """content 与 tool_calls 压成一行。"""
    parts: list[str] = []
    content = message.get("content")
    if isinstance(content, str):
        parts.append(_one_line(content))
    elif isinstance(content, list):
        for j, part in enumerate(content):
            if part["type"] == "text":
                parts.append(f"part[{j}]={_one_line(part['text'])}")
            else:
                parts.append(f"part[{j}]={part['type']} len={len(str(part))} (binary omitted)")
    else:
        # 工具调用的 assistant 消息 content 为 null，属协议允许
        parts.append(f"content={content!r}")
    for k, call in enumerate(message.get("tool_calls") or []):
        args = str(call.get("arguments") or "")
        if len(args) > _ARGS_LOG_LIMIT:
            args = f"{args[:_ARGS_LOG_LIMIT]}…(+{len(args) - _ARGS_LOG_LIMIT})"
        parts.append(f"call[{k}]={call.get('name', '')} id={call.get('id', '')} args={args}")
    return " | ".join(parts)


def _describe_provider(llm) -> str:
    """日志用的 provider 描述。"""
    provider = getattr(llm, "provider", None) if llm else None
    if provider is None:
        return "None (local)"
    return f"{type(provider).__name__}(model={getattr(provider, 'model', None)})"


class Behavior(BrainMixin):

    def __init__(self, memory_store=None, screen_reader=None, vitals=None, mood=None,
                 recent_events_fn=None, once_events_fn=None, progress_fn=None,
                 dock_side_fn=None, repair_fn=None, reasoning_fn=None):
        db_path = memory_store.db_path if memory_store else None
        super().__init__(db_path=db_path)
        self._llm = LLMClient()
        self._channel_state = self._llm.tool_channel
        self._dock_side_fn = dock_side_fn or (lambda: "")
        # 进展心跳回调：每产生一次实质进展（chunk / 工具轮次 / LLM 返回）通知一次，
        # 供看门狗区分「跑得慢」与「挂死」，避免长流程被误判
        self._progress_fn = progress_fn
        # 修复轮开始前的回调：作废已流出的半截台词，避免补写时重复播出
        self._repair_fn = repair_fn
        # 思考正文回调：只给调试面板看，不进历史
        self._reasoning_fn = reasoning_fn
        self._lock = threading.RLock()
        self._counter_lock = threading.Lock()  # 仅保护 _rounds_without_user，避免主线程等待 LLM 长锁
        self._rounds_without_user = 0
        # 未解析正文按线程隔离：脑线程被顶替后新旧请求并发，共享一份会互相覆盖
        self._unparsed_local = threading.local()

        self.parser = BehaviorParser(self)
        self.ctx = ContextBuilder(
            memory_store=memory_store, screen_reader=screen_reader,
            vitals=vitals, mood=mood, brain_mixin=self,
            recent_events_fn=recent_events_fn, once_events_fn=once_events_fn,
            dock_side_fn=self._dock_side_fn,
        )
        self.llm_stats = LlmStats()
        self.gateway = LlmGateway(self._llm, self.llm_stats,
                                  on_retry=self._on_llm_retry, note_progress=self.note_progress)

        self._active_tool_groups: set[str] = {"default"}

        t = datetime.now().strftime("%H:%M:%S")
        logger.info(f"[{t}] [Behavior] init: client={_describe_provider(self._llm)}")

    def rebuild_client(self):
        """运行时重建 LLM 客户端（设置界面修改连接配置后调用）。"""
        with self._lock:
            self._llm.rebuild()
        logger.info(f"[Behavior] rebuild_client: {_describe_provider(self._llm)}")

    def close_llm(self):
        """释放 LLM 连接池；退出流程调用。"""
        self._llm.close()

    def _on_llm_retry(self, exc: BaseException | None = None) -> bool:
        """重试前切换到备选模型方案；返回是否发生了切换。

        由 llm_retry / llm_stream_with_retry 在每次重试前回调，
        覆盖调用报错、读超时与建流超时三种情况。
        """
        if not config.LLM_FALLBACK_ENABLED:
            return False
        switched = self._llm.activate_fallback()
        if switched:
            cause = type(exc).__name__ if exc is not None else "unknown"
            logger.warning(
                f"[Behavior] retry with alternative model: {self._llm.model} "
                f"(profile={self._llm.effective_profile}, cause={cause})"
            )
        return switched

    @property
    def has_vision(self) -> bool:
        return self._llm.has_vision

    def _llm_available(self) -> bool:
        self._llm.reset_effective()
        return bool(self._llm)

    def _docked(self) -> bool:
        """当前是否贴边；供本地兜底选择动作池。"""
        try:
            return bool(self._dock_side_fn())
        except Exception:
            return False

    def note_progress(self):
        """上报一次管线进展（best-effort，回调异常不影响主流程）。"""
        if not self._progress_fn:
            return
        try:
            self._progress_fn()
        except Exception:
            pass

    def note_unparsed(self, text: str):
        """接住本轮未解析出字段的正文，供重试时回传给模型。"""
        self._last_unparsed = text

    def note_finish_reason(self, reason: str):
        """接住本轮响应的结束原因（解析器上报），供修复轮判断失败性质。"""
        self._last_finish_reason = reason

    def note_reasoning(self, text: str, tag: str = "", final: bool = False):
        """思考增量交给调试面板；不进历史，也不回传模型。"""
        if not self._reasoning_fn or (not text and not final):
            return
        try:
            self._reasoning_fn(text, tag, final)
        except Exception:
            pass

    @property
    def _last_unparsed(self) -> str:
        """本轮未解析出字段的正文；按线程隔离，脑线程重叠时各请求各持一份。"""
        return getattr(self._unparsed_local, "text", "")

    @_last_unparsed.setter
    def _last_unparsed(self, value: str):
        self._unparsed_local.text = value

    @property
    def _repair_missing(self) -> str:
        """修复轮指出的缺失字段，按线程隔离。"""
        return getattr(self._unparsed_local, "missing", "")

    @_repair_missing.setter
    def _repair_missing(self, value: str):
        self._unparsed_local.missing = value

    @property
    def _last_finish_reason(self) -> str:
        """本轮响应的 finish_reason；与 _last_unparsed 一样按线程隔离。"""
        return getattr(self._unparsed_local, "finish_reason", "")

    @_last_finish_reason.setter
    def _last_finish_reason(self, value: str):
        self._unparsed_local.finish_reason = value

    def _build_tools_param(self, enable_tools: bool | None = None):
        """根据当前已激活的分组构建 tools 参数；enable_tools 非 None 时覆盖全局开关。"""
        if enable_tools is False:
            return None
        if enable_tools is None and not config.LLM_TOOLS_ENABLED:
            return None
        return TOOL_REGISTRY.to_tool_specs(groups=self._active_tool_groups)

    def _activate_tool_groups_from_search(self, groups: list[str]):
        """根据搜索命中的分组名激活分组。"""
        for grp in groups:
            if grp and grp != "default" and grp not in self._active_tool_groups:
                self._active_tool_groups.add(grp)
                logger.info(f"[Behavior] activated tool group: {grp} (from search result)")

    def _activate_groups_from_keyword(self, keyword: str):
        """搜索关键词匹配分组名，自动激活命中的分组。"""
        kw = keyword.strip().lower() if keyword else ""
        if not kw:
            return
        for grp in TOOL_REGISTRY.get_groups():
            if grp == "default" or grp in GROUP_NOT_TO_LIST:
                continue
            if kw in grp.lower() and grp not in self._active_tool_groups:
                self._active_tool_groups.add(grp)
                logger.info(f"[Behavior] activated tool group: {grp} (keyword: {kw})")

    def reset_active_tool_groups(self):
        """互动结束时重置激活状态，仅保留 default 组。"""
        self._active_tool_groups = {"default"}
        logger.debug("[Behavior] reset active tool groups")

    def note_autonomous_round(self):
        """自主行动一轮：累计未与用户互动的轮次。"""
        with self._counter_lock:
            self._rounds_without_user += 1

    def reset_user_interaction(self):
        """用户主动互动（chat/interact）：清零未互动轮次。"""
        with self._counter_lock:
            self._rounds_without_user = 0

    @property
    def rounds_without_user(self) -> int:
        """连续未与用户互动的自主轮次数（供 context 注入关注提示）。"""
        with self._counter_lock:
            return self._rounds_without_user
    
    def autonomous_decide(self, context: str = "", screenshot: bool = True) -> BehaviorOutput:
        t = datetime.now().strftime("%H:%M:%S")
        if not self._llm_available():
            return decide_local(docked=self._docked())

        messages = self.ctx.build_autonomous_decide(context, screenshot=screenshot)
        is_vision = isinstance(messages[-1]["content"], list)
        tag = "autonomous_vision" if is_vision else "autonomous_non_vision"
        ctx_preview = context[:60] if context else "(empty)"
        logger.info(f"[{t}] [Behavior] === LLM REQUEST ({tag}) ===")
        logger.info(f"[{t}] [Behavior]   model: {self._llm.model}, context({len(context)} chars): \"{ctx_preview}\"")
        logger.info(f"[{t}] [Behavior]   history: {self.context_count()} entries")

        return self._decide_with_repair(
            lambda repair=False: self._call_llm_and_parse(
                messages, messages[0]["content"], tag=tag,
                mode="autonomous", repair=repair),
            tag,
        )

    def autonomous_decide_stream(self, context: str = "", screenshot: bool = True,
                      on_chunk=None, on_stream_end=None,
                      cancel_check: callable = None) -> BehaviorOutput:
        if not self._llm_available():
            return decide_local(docked=self._docked())
        if not self._lock.acquire(timeout=0.5):
            logger.warning("[Behavior] autonomous_decide_stream: busy, skip")
            return decide_local(docked=self._docked())
        try:
            messages = self.ctx.build_autonomous_decide(context, screenshot=screenshot)
            is_vision = isinstance(messages[-1]["content"], list)
            tag = "autonomous_decide_vision_stream" if is_vision else "autonomous_decide_stream"
            return self._decide_with_repair(
                lambda repair=False: self._stream_and_build_output(
                    messages, tag=tag, mode="autonomous", on_chunk=on_chunk,
                    on_stream_end=on_stream_end,
                    cancel_check=cancel_check, repair=repair),
                tag, stream=True,
            )
        except CancelledError:
            raise
        except Exception:
            # 上下文构建失败不应让整轮崩掉：记完整堆栈后退回本地兜底
            logger.exception("[Behavior] autonomous_decide_stream: build failed")
            return decide_local(docked=self._docked())
        finally:
            self._lock.release()

    def interact_decide(self, event_hint: str) -> BehaviorOutput:
        if not self._llm_available():
            return interact_decide_local(event_hint, docked=self._docked())
        messages = self.ctx.build_interact(event_hint)
        return self._decide_with_repair(
            lambda repair=False: self._call_llm_and_parse(
                messages, messages[0]["content"], tag="interact",
                mode="interact", repair=repair),
            "interact",
        )

    def interact_decide_stream(self, event_hint: str,
                               on_chunk=None, on_stream_end=None,
                               thinking: bool | None = None,
                               enable_tools: bool | None = None,
                               cancel_check: callable = None,
                               attachment_text: str | None = None,
                               attachment_image=None) -> BehaviorOutput:
        if not self._llm_available():
            return interact_decide_local(event_hint, docked=self._docked())
        if not self._lock.acquire(timeout=2):
            logger.warning("[Behavior] interact_decide_stream: busy, skip")
            return interact_decide_local(event_hint, docked=self._docked())
        try:
            messages = self.ctx.build_interact(event_hint, attachment_text=attachment_text,
                                               attachment_image=attachment_image)
            return self._decide_with_repair(
                lambda repair=False: self._stream_and_build_output(
                    messages, tag="interact", mode="interact", on_chunk=on_chunk,
                    on_stream_end=on_stream_end,
                    thinking=thinking, enable_tools=enable_tools,
                    cancel_check=cancel_check, repair=repair),
                "interact", stream=True,
            )
        finally:
            self._lock.release()



    def chat_decide(self, user_message: str, context: str = "", screenshot: bool = True) -> BehaviorOutput:
        t = datetime.now().strftime("%H:%M:%S")
        logger.info(f"[{t}] [Behavior] chat_decide(msg={user_message[:50]}, ctx={context[:30]})")

        if not self._llm_available():
            return chat_decide_local(user_message, docked=self._docked())

        messages = self.ctx.build_chat_decide(user_message, context, screenshot=screenshot)
        is_vision = isinstance(messages[-1]["content"], list)
        tag = "chat_vision" if is_vision else "chat_non_vision"
        logger.info(f"[{t}] [Behavior] === LLM REQUEST ({tag}) ===")
        logger.info(f"[{t}] [Behavior]   model: {self._llm.model}")
        logger.info(f"[{t}] [Behavior]   history: {self.context_count()} entries")

        return self._decide_with_repair(
            lambda repair=False: self._call_llm_and_parse(
                messages, messages[0]["content"], tag=tag,
                mode="chat", repair=repair),
            tag,
        )

    def chat_decide_stream(self, user_message: str, context: str, screenshot: bool = True,
                           on_chunk=None, on_stream_end=None,
                           thinking: bool | None = None,
                           enable_tools: bool | None = None,
                           cancel_check: callable = None,
                           attachment_text: str | None = None,
                           attachment_image=None) -> BehaviorOutput:
        if not self._llm_available():
            return chat_decide_local(user_message, docked=self._docked())
        if not self._lock.acquire(timeout=5):
            logger.warning("[Behavior] chat_decide_stream: busy, timeout")
            return BehaviorOutput(
                actions=[ActionStep("look_around", kwargs={"duration": 5})],
                speech="嚎……等一下，我还在想……",
            )
        try:
            messages = self.ctx.build_chat_decide(user_message, context, screenshot=screenshot,
                                                  attachment_text=attachment_text,
                                                  attachment_image=attachment_image)
            is_vision = isinstance(messages[-1]["content"], list)
            tag = "chat_decide_vision_stream" if is_vision else "chat_decide_stream"
            return self._decide_with_repair(
                lambda repair=False: self._stream_and_build_output(
                    messages, tag=tag, mode="chat", on_chunk=on_chunk,
                    on_stream_end=on_stream_end,
                    thinking=thinking, enable_tools=enable_tools,
                    cancel_check=cancel_check, repair=repair),
                tag, stream=True,
            )
        except CancelledError:
            raise
        except Exception:
            logger.exception("[Behavior] chat_decide_stream: build failed")
            return chat_decide_local(user_message, docked=self._docked())
        finally:
            self._lock.release()

    def analyze_decide_stream(self, user_message: str, context: str, screenshot: bool = False,
                              on_chunk=None, on_stream_end=None,
                              thinking: bool | None = None,
                              enable_tools: bool | None = None,
                              cancel_check: callable = None,
                              attachment_text: str | None = None,
                              attachment_image=None) -> BehaviorOutput:
        if not self._llm_available():
            return chat_decide_local(user_message, docked=self._docked())
        if not self._lock.acquire(timeout=5):
            logger.warning("[Behavior] analyze_decide_stream: busy, timeout")
            return BehaviorOutput(
                actions=[ActionStep("look_around", kwargs={"duration": 5})],
                speech="嚎……等一下，我还在想……",
            )
        try:
            messages = self.ctx.build_analyze_decide(user_message, context, screenshot=screenshot,
                                                     attachment_text=attachment_text,
                                                     attachment_image=attachment_image)
            is_vision = isinstance(messages[-1]["content"], list)
            tag = "analyze_decide_vision_stream" if is_vision else "analyze_decide_stream"
            return self._decide_with_repair(
                lambda repair=False: self._stream_and_build_output(
                    messages, tag=tag, mode="analyze", on_chunk=on_chunk,
                    on_stream_end=on_stream_end,
                    thinking=thinking, enable_tools=enable_tools,
                    cancel_check=cancel_check, repair=repair),
                tag, stream=True,
            )
        finally:
            self._lock.release()

    def _call_llm_and_parse(self, messages: list, system_content: str, tag: str, mode: str,
                            thinking: bool | None = None,
                            enable_tools: bool | None = None,
                            repair: bool = False) -> BehaviorOutput:
        t = datetime.now().strftime("%H:%M:%S")
        if repair:
            thinking = self._thinking_for_repair(thinking)
            messages = repair_messages(
                messages, self._last_unparsed, self._repair_missing,
                action_requirement(mode, self._docked()))
        else:
            self._last_unparsed = ""
            self._last_finish_reason = ""
            self._repair_missing = ""
        self._llm.reset_effective()  # 新请求链从首选方案开始
        self._apply_cache_control(messages)
        self._dump_context(tag, messages)
        self.gateway.log_prompt_size(messages, tag)
        try:
            tools_param = self._build_tools_param(enable_tools)
            max_tokens = output_budget(mode, thinking=thinking, has_tools=bool(tools_param))
            resp = self.gateway.complete(messages, max_tokens=max_tokens, tools=tools_param,
                                           thinking=thinking,
                                           temperature=RETRY_TEMPERATURE if repair else None)
            content = resp.content or ""
            self._last_unparsed = content[:_REPAIR_SAMPLE_LIMIT]
            self._last_finish_reason = resp.finish_reason or ""
            logger.info(f"[{t}] [Behavior] === LLM RESPONSE ({tag}) ===")
            logger.info(f"[{t}] [Behavior]   finish_reason: {self._last_finish_reason}")
            if content:
                logger.info(f"[{t}] [Behavior]   raw: {content}")

            if resp.tool_calls:
                tool_calls_map = {}
                for i, tc in enumerate(resp.tool_calls):
                    row = {
                        "id": tc.id,
                        "name": tc.name,
                        "arguments": tc.arguments,
                    }
                    if tc.thought_signature:
                        row["thought_signature"] = tc.thought_signature
                    tool_calls_map[i] = row
                return self._handle_tool_calls(
                    messages, tool_calls_map, content,
                    tag=tag, mode=mode,
                    max_rounds=config.LLM_TOOL_MAX_ROUNDS,
                    speech_streamed=False, enable_tools=enable_tools,
                )

            result = parse_behavior(content, action_fallback=False)
            logger.info(f"[{t}] [Behavior]   parsed -> {result}")
            self._note_budget_truncation(tag, result)
            return result
        except Exception as e:
            logger.exception(f"[{t}] [Behavior]   {tag} LLM call failed: {type(e).__name__}: {e}")
            logger.warning(f"[{t}] [Behavior]   falling back to local")
            return self._failed_output()

    def _stream_and_build_output(self, messages: list, on_chunk=None, on_stream_end=None,
                                 tag: str = "", mode: str = "chat",
                                 thinking: bool | None = None,
                                 enable_tools: bool | None = None,
                                 cancel_check: callable = None,
                                 repair: bool = False) -> BehaviorOutput:
        """跑一次流式管线；修复与兜底由入口负责。"""
        if repair:
            thinking = self._thinking_for_repair(thinking)
            messages = repair_messages(
                messages, self._last_unparsed, self._repair_missing,
                action_requirement(mode, self._docked()))
        else:
            self._last_unparsed = ""
            self._last_finish_reason = ""
            self._repair_missing = ""
        self._llm.reset_effective()  # 新请求链从首选方案开始
        self._apply_cache_control(messages)
        self._dump_context(tag, messages)
        self.gateway.log_prompt_size(messages, tag)
        try:
            tools_param = self._build_tools_param(enable_tools)
            logger.info(f"[Behavior] {tag} tools={len(tools_param or [])} "
                        f"groups={sorted(self._active_tool_groups)}")
            max_tokens = output_budget(mode, thinking=thinking, has_tools=bool(tools_param))
            stream = self.gateway.stream(messages, max_tokens=max_tokens, tools=tools_param,
                                              thinking=thinking,
                                              temperature=RETRY_TEMPERATURE if repair else None)
            chunk_sent = [False]

            def _spy_chunk(delta: str):
                chunk_sent[0] = True
                if on_chunk:
                    on_chunk(delta)

            raw, tool_calls_map = parse_stream_chunks(
                stream, config.LLM_STREAM_TIMEOUT, sink=self, tag=tag,
                cancel_check=cancel_check, on_chunk=_spy_chunk, on_stream_end=on_stream_end,
                action_fallback=False,
            )
            speech_streamed = chunk_sent[0]
            if raw:
                # 解析成功也留一份：修复轮只需补齐缺失字段，不必重新推理
                self._last_unparsed = raw[:_REPAIR_SAMPLE_LIMIT]

            if tool_calls_map:
                # 之后每轮由 tool_loop 在 stream 返回后调用 on_stream_end 断句，
                # 否则下一轮的 Speech 会拼进上一句的气泡
                return self._handle_tool_calls(
                    messages, tool_calls_map, raw,
                    on_chunk=on_chunk, on_stream_end=on_stream_end, tag=tag, mode=mode,
                    max_rounds=config.LLM_TOOL_MAX_ROUNDS,
                    speech_streamed=speech_streamed, enable_tools=enable_tools,
                    thinking=thinking, cancel_check=cancel_check,
                )

            output = self.parser.parse_behavior(raw, action_fallback=False)
            output.speech_streamed = speech_streamed
            self._note_budget_truncation(tag, output)
            return output

        except CancelledError:
            logger.info(f"[{tag}] stream cancelled")
            raise
        except Exception as e:
            logger.exception(f"[{tag}] stream failed: {type(e).__name__}: {e}")
            return self._failed_output()

    def tool_session(self, cancel_check=None) -> "_BehaviorToolSession":
        """工具轮次需要的能力：按当前管线参数注入取消检查。"""
        return _BehaviorToolSession(self, cancel_check)

    def _handle_tool_calls(self, messages, tool_calls_map, first_content,
                           on_chunk=None, on_stream_end=None, tag="", mode: str = "chat",
                           max_rounds=5,
                           speech_streamed: bool = False,
                           enable_tools: bool | None = None,
                           thinking: bool | None = None,
                           cancel_check: callable = None) -> BehaviorOutput:
        """转发到 pet/brain/tool_loop.py 的 run_tool_loop。"""
        return run_tool_loop(
            messages, tool_calls_map, first_content, self.tool_session(cancel_check),
            on_chunk=on_chunk, on_stream_end=on_stream_end, tag=tag,
            max_rounds=max_rounds,
            max_tokens=output_budget(mode, thinking=thinking, has_tools=True),
            speech_streamed=speech_streamed, enable_tools=enable_tools,
            thinking=thinking,
        )

    def _thinking_for_repair(self, thinking: bool | None) -> bool | None:
        """修复轮的思考设定：上一轮被预算截断（finish_reason=length）时关思考"""
        if self._last_finish_reason == "length":
            return False
        return thinking

    def _note_budget_truncation(self, tag: str, output: BehaviorOutput):
        """空输出时区分预算耗尽与格式失败，并把原文记为 failed_turn。"""
        if output.actions or output.speech:
            return
        if self._last_finish_reason == "length":
            logger.warning(f"[Behavior] [{tag}] 空响应来自预算耗尽（finish_reason=length）："
                           f"内容被思考占满 max_tokens")
        self.record_failed_turn(self._last_unparsed, self._last_finish_reason, tag)

    def _failed_output(self) -> BehaviorOutput:
        """调用失败后的本轮产出：本地兜底，并标记没拿到模型响应。

        标记让重跑走原样重发而不是格式修复，见 pet/brain/repair.py。
        """
        output = decide_local(docked=self._docked())
        output.call_failed = True
        return output

    def _decide_with_repair(self, pipeline, tag: str, stream: bool = False) -> BehaviorOutput:
        """本轮没有可用输出时重跑一次，仍无动作时补 sit 兜底。"""
        def _on_retry(missing: str):
            self._repair_missing = missing
            if stream:
                self._discard_stream_before_repair()

        output = retry_if_incomplete(pipeline, tag, on_before_retry=_on_retry)
        if not output.actions:
            output.actions = [ActionStep("sit", kwargs={"duration": 5})]
            output.action_fallback = True
        return output

    def _discard_stream_before_repair(self):
        """重试会整段重写：已经流出的半截台词先作废，免得补写后重复。"""
        if self._repair_fn is None:
            return
        try:
            self._repair_fn()
        except Exception:
            logger.warning("[Behavior] repair hook failed", exc_info=True)

    def flush_summaries(self):
        """把事件日志里还没压过的旧对话压成摘要（实现见 pet/brain/summary.py）。"""
        key = self._events.current_session_id() if self._events is not None else ""
        if not summary_claim(key):
            return
        try:
            flush_summaries(SummaryHooks(
                drain=self.drain_pending_summaries,
                summarize=self._llm_summarize if self._llm_available() else None,
                add_context=self.add_context,
                fallback=self._build_fallback_summary,
            ))
        finally:
            summary_release(key)

    def _llm_summarize(self, items: list) -> str | None:
        """用 LLM 把多条历史上下文压成一句简洁摘要。"""
        self._llm.reset_effective()  # 独立请求，不继承上一条链的备选回退状态
        messages = self.ctx.build_summary_messages(items)
        return summarize_with_llm(
            messages, len(items),
            lambda msgs, max_tokens: self.gateway.complete(msgs, max_tokens=max_tokens),
        )

    def _apply_cache_control(self, messages: list):
        """给 system 消息加上 provider 扩展键 cache_control。

        仅在 config.LLM_CACHE_PROMPT 启用时生效。键随中性片段保留，
        是否透传由 provider 决定：忽略该键的端点不受影响。
        """
        if not config.LLM_CACHE_PROMPT:
            return
        if not messages or messages[0]["role"] != "system":
            return
        content = messages[0]["content"]
        if not isinstance(content, str):
            return
        messages[0]["content"] = [
            {"type": "text", "text": content, "cache_control": {"type": "ephemeral"}}
        ]

    def _dump_context(self, tag: str, messages: list):
        t = datetime.now().strftime("%H:%M:%S")
        logger.debug(f"[{t}] [Behavior] ====== FULL CONTEXT ({tag}) ======")
        for i, m in enumerate(messages):
            role = m.get("role")
            # tool 消息补调用 id
            meta = f" tool_call_id={m.get('tool_call_id', '')}" if role == "tool" else ""
            logger.debug(f"[{t}] [Behavior] --- msg[{i}] role={role}{meta} --- {_msg_brief(m)}")
        logger.debug(f"[{t}] [Behavior] ====== END CONTEXT ({tag}) ======")

class _BehaviorToolSession:
    """把 Behavior 的工具会话能力暴露给 run_tool_loop（协议见 pet/brain/tool_loop.py）。"""

    meta_tool_names = frozenset({
        "tool_search__search", "tool_search__list_groups",
        "food__spawn", "food__status",
        "game__list", "game__init", "game__play", "game__stop",
        "recall__search", "recall__browse",
    })
    meta_tool_max_rounds = 99  # 元工具不占配额，需要独立上限防死循环

    # 只读回忆类工具：结果本就在记忆库里，无需再写 Memory 行
    recall_tool_names = frozenset({"recall__search", "recall__browse"})

    def __init__(self, behavior: Behavior, cancel_check=None):
        self._behavior = behavior
        self._cancel_check = cancel_check

    @property
    def has_vision(self):
        return self._behavior.has_vision

    def tools_param(self, enable_tools):
        return self._behavior._build_tools_param(enable_tools)

    def activate_groups(self, name, result, arguments: dict):
        if name != "tool_search__search":
            return
        try:
            keyword = arguments.get("keyword", "")
            groups = (result.output.get("groups")
                      if result.ok and isinstance(result.output, dict) else None)
            if isinstance(groups, list):
                self._behavior._activate_tool_groups_from_search(groups)
            # 兜底：keyword 直接匹配组名
            self._behavior._activate_groups_from_keyword(keyword)
        except Exception:
            logger.exception("[Behavior] activate tool groups failed")

    def note_progress(self):
        self._behavior.note_progress()

    def speak_aside(self, text: str):
        TOOL_CTX.speech(text, duration=2000)
        TOOL_CTX.push_model_aside_pending()

    def end_aside(self):
        TOOL_CTX.pop_model_aside_pending()

    def record_tool_events(self, group_id: str, calls: list, results: list):
        self._behavior.record_tool_events(group_id, calls, results)

    def executor(self):
        return ToolExecutor()

    def stream(self, messages, max_tokens, tools, thinking, *, tag, on_chunk=None, on_stream_end=None):
        stream = self._behavior.gateway.stream(
            messages, max_tokens=max_tokens, tools=tools, thinking=thinking)
        return parse_stream_chunks(
            stream, config.LLM_STREAM_TIMEOUT, self._behavior,
            tag=tag, cancel_check=self._cancel_check,
            on_chunk=on_chunk, on_stream_end=on_stream_end)
