"""LLM 输出解析：把文本行 / 流式 chunk 收敛成 BehaviorOutput。

流式与非流式共用同一套行标签、字段解析与动作校验：改解析规则只需动这里。
"""

import json
import queue
import threading
import time
from datetime import datetime
import logging
import re
from typing import Callable, Optional, Protocol

from pet.action.registry import ACTION_NAMES
from pet.brain.output import (ActionStep, BehaviorOutput, CancelledError, MOOD_FIELDS,
                              VITALS_FIELDS, normalize_emotion)

logger = logging.getLogger(__name__)

_TAGS: dict[str, re.Pattern] = {
    "speech": re.compile(r"^\s*Speech[:：]", re.IGNORECASE),
    "action": re.compile(r"^\s*Action[:：]", re.IGNORECASE),
    "summary": re.compile(r"^\s*Summary[:：]", re.IGNORECASE),
    "memory": re.compile(r"^\s*Memory[:：]", re.IGNORECASE),
    "emotion": re.compile(r"^\s*Emotion[:：]", re.IGNORECASE),
    "mood": re.compile(r"^\s*Mood[:：]", re.IGNORECASE),
    "vitals": re.compile(r"^\s*Vitals[:：]", re.IGNORECASE),
}

# 行首最多缓冲多少字符：超过仍未命中标签就按未知行处理，不再等标签
_TAG_SCAN_LIMIT = 8

# 思考正文上报的节流：攒够字符或过了间隔就发一次增量，调试面板据此边想边刷
_REASONING_FLUSH_CHARS = 200
_REASONING_FLUSH_MS = 200

# 静音标记：Speech 行取这些值时不产出语音
_SILENCE_MARKERS = ("none", "", "null", "无")

# 投影写在 Summary 行首的时间标签；模型照抄时剥掉（可能连写多层），时间由投影按当前时刻重算
_TIME_LABEL = (r"(?:刚刚|\d+\s*(?:分钟|小时)前|(?:昨天|前天|大前天)\s*\d{1,2}:\d{2}"
               r"|\d{1,2}-\d{1,2}\s*\d{1,2}:\d{2}|\d{1,2}:\d{2})")
_SUMMARY_TIME_LABEL = re.compile(rf"^(?:〔{_TIME_LABEL}〕\s*)+")

# 行内标签切行
_TAG_NAMES = ("Speech", "Action", "Summary", "Memory", "Emotion", "Mood", "Vitals")
_TAG_TOKENS: frozenset[str] = frozenset(
    f"{name}{colon}".lower() for name in _TAG_NAMES for colon in (":", "：")
)
_TAG_PREFIXES: frozenset[str] = frozenset(
    token[:i] for token in _TAG_TOKENS for i in range(1, len(token))
)
_HOLD_MAX = max(len(token) for token in _TAG_TOKENS)

# 「字段±值」增量：字段名后允许空格，数字必须带符号
_DELTA = re.compile(r"([A-Za-z]+)\s*([+-]\s*\d+)")

# 无任何字母数字的 token；下划线属于 \w，单独成串时也要算垃圾
_JUNK_TOKEN = re.compile(r"^[\W_]+$", re.UNICODE)

# 回传给模型重试的未解析正文上限
_UNPARSED_SAMPLE_LIMIT = 200

class BehaviorSink(Protocol):
    """解析依赖的编排方能力：进展上报、未解析正文与结束原因回传。"""

    def note_progress(self) -> None: ...

    def note_unparsed(self, text: str) -> None: ...

    def note_finish_reason(self, reason: str) -> None: ...


def parse_deltas(raw: str, fields: tuple[str, ...]) -> Optional[dict]:
    """解析字段增量：白名单外的字段与不带符号的数字都忽略。"""
    deltas = {}
    for match in _DELTA.finditer(raw):
        key = match.group(1).lower()
        if key in fields:
            deltas[key] = float(match.group(2).replace(" ", ""))
    return deltas or None


def parse_mood_line(raw: str) -> Optional[dict]:
    """解析 Mood 行，格式: affection+5 joy+3 sanity-2"""
    return parse_deltas(raw, MOOD_FIELDS)


def parse_vitals_line(raw: str) -> Optional[dict]:
    """解析 Vitals 行，格式: satiety+15 energy-3（仅生理参数）"""
    return parse_deltas(raw, VITALS_FIELDS)


def parse_action_line(raw: str, resolve=ACTION_NAMES.__contains__) -> Optional[ActionStep]:
    """解析 Action 行；动作名不在白名单里返回 None。

    resolve 决定白名单来源（默认 ACTION_NAMES），便于按当前注册表校验。
    """
    parts = raw.split()
    if not parts:
        return None
    name = parts[0].lower()
    if not resolve(name):
        logger.warning(f"[Behavior]   ⚠ unknown action: {name!r}, skipped")
        return None
    args: list = []
    kwargs: dict = {}
    for token in parts[1:]:
        if _JUNK_TOKEN.match(token):
            continue
        if "=" in token:
            k, v = token.split("=", 1)
            if _JUNK_TOKEN.match(v):
                continue
            try:
                v = int(v)
            except ValueError:
                pass
            kwargs[k] = v
        else:
            try:
                token = int(token)
            except ValueError:
                pass
            args.append(token)
    return ActionStep(name, tuple(args), kwargs)


class InlineTagNormalizer:
    """把同一行内嵌的字段标签切成独立行，之后复用同一套按行解析。

    结尾可能构成标签的字符先攒在 hold 里，等后续字符证明不是标签再放行；
    单个 token 最长 8 字符，hold 也因此有界。
    """

    def __init__(self):
        self._hold = ""
        self._line_open = False  # 已输出内容还在当前行内（未以换行结束）

    def feed(self, text: str) -> str:
        out: list[str] = []
        for char in text:
            if char in ("\n", "\r"):
                out.append(self._hold)
                out.append(char)
                self._hold = ""
                self._line_open = False
                continue
            self._hold += char
            self._drain(out)
        return "".join(out)

    def flush(self) -> str:
        """流结束时放行尾字符，其中的完整标签仍按行首处理。"""
        out: list[str] = []
        self._drain(out)
        out.append(self._hold)
        self._hold = ""
        return "".join(out)

    def _drain(self, out: list[str]) -> None:
        while True:
            safe = self._safe_prefix_len()
            if safe:
                out.append(self._hold[:safe])
                self._hold = self._hold[safe:]
                self._line_open = True
            end = self._token_end_at(0)
            if not end:
                return
            if self._line_open:
                out.append("\n")
            out.append(self._hold[:end])
            self._hold = self._hold[end:]
            self._line_open = True

    def _safe_prefix_len(self) -> int:
        """hold 里最早的「可能是标签开头」位置，之前的字符可以放行。"""
        for i in range(len(self._hold)):
            if self._token_end_at(i) or self._hold[i:].lower() in _TAG_PREFIXES:
                return i
        return len(self._hold)

    def _token_end_at(self, start: int) -> int:
        """hold 从 start 起若是完整标签 token 则返回结束位置，否则返回 0。"""
        limit = min(len(self._hold) - start, _HOLD_MAX)
        for size in range(limit, 0, -1):
            if self._hold[start:start + size].lower() in _TAG_TOKENS:
                return start + size
        return 0


class LineTagger:
    """行标签状态机，两种用法共用同一套标签规则。

    - `feed()` 逐字符判行首（流式实时），返回的文字增量由调用方按 chunk 合并回调；
    - `finish()` 判整行（非流式与流式收尾），再由 `raw_value()` 取值。
    """

    def __init__(self, on_stream_end=None):
        self._on_stream_end = on_stream_end
        self._speech_started = False  # 本轮已发过 Speech，再遇 Speech 即分行
        self.reset()

    def reset(self):
        """换行或取消后复位，下一行重新识别标签。"""
        self._buffer = ""
        self._tag: Optional[str] = None
        self._eat_sep = False  # 下一个字符若是空白，则是标签后的分隔空格

    @property
    def tag(self) -> Optional[str]:
        """当前行的标签；尚未判定为 None，"other" 表示未知行。"""
        return self._tag

    @property
    def line(self) -> str:
        """当前行已缓冲的内容。"""
        return self._buffer

    def feed(self, char: str) -> str:
        """喂入一个字符，返回本字符产出的语音增量（无产出返回空串）。

        调用方把同一 chunk 内的增量合并后回调一次，气泡的流式回调与 chunk 对齐。
        """
        self._buffer += char
        if self._tag is None:
            return self._scan()
        if self._tag == "speech":
            # 标签命中处若还没见到分隔空格，它会在这一字符位到达
            if self._eat_sep:
                self._eat_sep = False
                if char in (" ", "\t"):
                    return ""
            return char
        return ""

    def finish(self, line: str) -> Optional[str]:
        """整行判定：命中标签返回标签名，未命中返回 None。"""
        self._buffer = line
        self._tag = None
        stripped = line.strip()
        if stripped:
            for tag, pattern in _TAGS.items():
                if pattern.match(stripped):
                    self._tag = tag
                    break
        return self._tag

    def raw_value(self, line: str) -> str:
        """取标签后的值：按当前标签的正则切分整行，再去掉一个分隔空格。

        标签正则不吃空白，`Speech: 你好` 切出 `' 你好'`，去掉首个空格即值本身；
        值里多出来的空格保留原样。
        """
        pattern = _TAGS.get(self._tag or "")
        if pattern is None:
            return ""
        parts = pattern.split(line.strip(), maxsplit=1)
        if len(parts) < 2:
            return ""
        return parts[1][1:] if parts[1].startswith((" ", "\t")) else parts[1]

    def _scan(self) -> str:
        """行首识别标签；返回标签后的剩余文本（非语音标签恒返回空串）。"""
        stripped = self._buffer.lstrip()
        for tag, pattern in _TAGS.items():
            match = pattern.match(stripped)
            if not match:
                continue
            self._tag = tag
            piece = stripped[match.end():]
            if tag == "speech":
                if self._speech_started and self._on_stream_end:
                    self._on_stream_end()
                self._speech_started = True
                # 分隔空格：随标签后的剩余文本一起到达就当场丢掉，
                # 尚未到达（命中处正好是行尾）就留给下一个字符丢掉
                if piece[:1] in (" ", "\t"):
                    piece = piece[1:]
                    self._eat_sep = False
                else:
                    self._eat_sep = not piece
                return piece
            # 其余字段不转发内容，只吃掉标签本身与紧跟的一个分隔空格
            return ""
        # 长到该作罢就按未知行处理，不再等标签
        if len(stripped) >= _TAG_SCAN_LIMIT:
            self._tag = "other"
        return ""


class BehaviorParser:
    """行为解析器：整段解析与流式解析共用同一套标签与字段规则。"""

    def __init__(self, sink: BehaviorSink, resolve=ACTION_NAMES.__contains__):
        self._sink = sink
        self._resolve = resolve

    def parse_behavior(self, content: str, action_fallback: bool = True) -> BehaviorOutput:
        """整段解析。

        action_fallback 为真时，没有任何动作就补 sit 5s；流式收尾由调用方决定是否补。
        """
        acc = _new_acc()
        tagger = LineTagger()
        normalizer = InlineTagNormalizer()
        for line in (normalizer.feed(content) + normalizer.flush()).split("\n"):
            if not line.strip():
                continue
            tagger.finish(line)
            self.consume_line(tagger, line, acc)

        if action_fallback and not acc["actions"]:
            acc["actions"].append(ActionStep("sit", kwargs={"duration": 5}))
            acc["fallback"] = True
        return _attach_raw(_build_output(acc, speech_streamed=False), content)

    @staticmethod
    def _emit_speech(tagger: LineTagger, pending: list, on_chunk) -> None:
        """把攒下的语音增量合并后回调一次。"""
        if not pending or tagger.tag != "speech":
            pending.clear()
            return
        text = "".join(pending)
        pending.clear()
        if on_chunk:
            on_chunk(text)

    def consume_line(self, tagger: LineTagger, line: str, acc: dict):
        """收下一整行：按标签把值写进累加器。"""
        tag = tagger.tag
        if tag is None:
            return
        value = tagger.raw_value(line)
        if not value and tag not in ("action", "speech"):
            return
        if tag == "action":
            step = parse_action_line(value, self._resolve)
            if step:
                acc["actions"].append(step)
        elif tag == "speech":
            if value.lower() not in _SILENCE_MARKERS:
                acc["speech_parts"].append(value)
        elif tag == "emotion":
            for name in normalize_emotion(value):
                if name not in acc["emotion"]:
                    acc["emotion"].append(name)
        elif tag == "summary":
            acc[tag].append(_SUMMARY_TIME_LABEL.sub("", value))
        else:
            acc[tag].append(value)

    def collect_stream(self, stream, total_timeout: float, tag: str = "",
                       cancel_check: Optional[Callable[[], bool]] = None,
                       on_chunk=None, on_stream_end=None,
                       action_fallback: bool = True) -> tuple[str, dict]:
        """消费流，返回 (还原后的原始输出文本, tool_calls 表)。

        语音片段按 chunk 合并后交给 on_chunk；同一轮里再次出现 `Speech:` 时
        触发 on_stream_end（让气泡分行显示）。action_fallback=False 时不补 sit。
        """
        t0 = time.perf_counter()
        tagger = LineTagger(on_stream_end=on_stream_end)
        normalizer = InlineTagNormalizer()
        acc = _new_acc()
        tool_calls_map: dict = {}
        finish_reason = None
        stream_usage = None
        received: list[str] = []  # 原始 content，供「未解析出字段」时的诊断日志
        reasoning = []
        reasoning_len = 0
        reasoning_pending: list[str] = []
        reasoning_pending_len = 0
        reasoning_sent_at = time.monotonic()
        reasoning_started = False

        def _feed_text(text: str) -> None:
            """逐字符喂给行状态机，换行即结算一行。"""
            # 同一 chunk 内的speech增量合并成一次回调，不逐字符发信号
            pending: list = []
            for char in text:
                if char in ("\n", "\r"):
                    self._emit_speech(tagger, pending, on_chunk)
                    self.consume_line(tagger, tagger.line, acc)
                    tagger.reset()
                else:
                    piece = tagger.feed(char)
                    if piece:
                        pending.append(piece)
            self._emit_speech(tagger, pending, on_chunk)

        def _flush_reasoning(force: bool = False) -> None:
            """按字数或间隔把思考增量交给调试面板；force 用于收尾。"""
            nonlocal reasoning_pending_len, reasoning_sent_at
            if not reasoning_pending:
                return
            now = time.monotonic()
            if not force and reasoning_pending_len < _REASONING_FLUSH_CHARS \
                    and (now - reasoning_sent_at) * 1000 < _REASONING_FLUSH_MS:
                return
            text = "".join(reasoning_pending)
            reasoning_pending.clear()
            reasoning_pending_len = 0
            reasoning_sent_at = now
            self._note_reasoning(text, tag)

        try:
            for event in self.iter_stream_with_timeout(stream, total_timeout, cancel_check=cancel_check):
                # 单条事件可能同时带正文与结束原因，各字段独立处理
                if event.usage:
                    stream_usage = event.usage
                if event.finish_reason:
                    finish_reason = event.finish_reason

                if event.reasoning:
                    reasoning_len += len(event.reasoning)
                    reasoning.append(event.reasoning)
                    reasoning_pending.append(event.reasoning)
                    reasoning_pending_len += len(event.reasoning)
                    if reasoning_started:
                        _flush_reasoning()
                    else:
                        # 首个片段立刻送出，面板马上能看到模型开始思考
                        reasoning_started = True
                        _flush_reasoning(force=True)
                if event.content:
                    received.append(event.content)
                    _feed_text(normalizer.feed(event.content))

                delta = event.tool_call
                if delta is not None:
                    idx = delta.index
                    if idx not in tool_calls_map:
                        tool_calls_map[idx] = {"id": "", "name": "", "arguments": ""}
                    if delta.id:
                        tool_calls_map[idx]["id"] = delta.id
                    if delta.name:
                        tool_calls_map[idx]["name"] = delta.name
                    if delta.thought_signature:
                        tool_calls_map[idx]["thought_signature"] = delta.thought_signature
                    if delta.arguments:
                        # complete 为真表示该序号已完整到达，替换而不是追加
                        if delta.complete:
                            tool_calls_map[idx]["arguments"] = delta.arguments
                        else:
                            tool_calls_map[idx]["arguments"] += delta.arguments
        finally:
            # 超时与取消也把已收到的思考交给调试面板
            _flush_reasoning(force=True)
            if reasoning:
                self._note_reasoning("", tag, final=True)

        _feed_text(normalizer.flush())
        if tagger.line.strip():
            self.consume_line(tagger, tagger.line, acc)

        _log_stream_done(tag, time.perf_counter() - t0, finish_reason, stream_usage)
        if finish_reason:
            self._sink.note_finish_reason(finish_reason)
        # 缺 function name 的调用既执行不了，也拼不出合法的 assistant.tool_calls
        usable = {idx: tc for idx, tc in tool_calls_map.items() if tc["name"]}
        if len(usable) != len(tool_calls_map):
            logger.warning(f"[Behavior] dropped {len(tool_calls_map) - len(usable)} tool call(s) "
                           f"without function name ({tag})")
        # 返回模型原文，调用方据此记录历史与回传修复轮；不做字段重排
        raw = "".join(received)
        counts = (f"content {len(raw)} 字符、reasoning {reasoning_len} 字符"
                  f"、finish_reason {finish_reason}")
        if any(acc.values()):
            logger.info(f"[{datetime.now().strftime('%H:%M:%S')}] [Behavior] === LLM RESPONSE ({tag}) ===")
            logger.info(f"[{datetime.now().strftime('%H:%M:%S')}] [Behavior]   raw: {raw}")
        elif usable and (received or reasoning_len):
            logger.debug(f"[Behavior] [{tag}] 工具轮次无正文：{counts}")
        elif received or reasoning_len:
            self._sink.note_unparsed(raw[:_UNPARSED_SAMPLE_LIMIT])
            logger.warning(f"[Behavior] [{tag}] 响应未解析出字段：{counts}"
                           f"；正文：{raw[:_UNPARSED_SAMPLE_LIMIT]!r}")
        return raw, usable

    def _note_reasoning(self, text: str, tag: str, final: bool = False) -> None:
        """把思考增量交给调试通道；不进 raw，也不进历史。"""
        if not text and not final:
            return
        hook = getattr(self._sink, "note_reasoning", None)
        if hook is None:
            return
        try:
            hook(text, tag, final)
        except Exception:
            logger.debug(f"[Behavior] note reasoning failed ({tag})", exc_info=True)

    def iter_stream_with_timeout(self, stream, total_timeout: float,
                                 cancel_check: Optional[Callable[[], bool]] = None):
        """读流并逐 chunk 产出；总超时到点或取消时抛错。

        迭代放在单独线程里：SDK 的读超时只覆盖单次 recv，
        服务端持续发心跳时整体仍可能无限拖长。
        """
        chunk_queue: queue.Queue = queue.Queue()
        stop_event = threading.Event()
        exception_holder: list = [None]

        def _iter_thread():
            try:
                for chunk in stream:
                    if stop_event.is_set():
                        return
                    chunk_queue.put(('chunk', chunk))
                chunk_queue.put(('done', None))
            except Exception as e:
                exception_holder[0] = e
                try:
                    chunk_queue.put(('error', None))
                except Exception:
                    pass

        t = threading.Thread(target=_iter_thread, daemon=True, name="stream-iter")
        t.start()

        deadline = time.monotonic() + total_timeout
        try:
            while True:
                # 协作式取消：被新请求抢占时尽快退出，释放资源
                if cancel_check and cancel_check():
                    stop_event.set()
                    raise CancelledError("流式调用被新请求取消")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    stop_event.set()
                    raise TimeoutError(f"流式调用总超时 ({total_timeout}s)，已放弃等待")
                try:
                    kind, value = chunk_queue.get(timeout=min(remaining, 1.0))
                except queue.Empty:
                    continue
                if kind == 'done':
                    break
                if kind == 'error':
                    if exception_holder[0]:
                        raise exception_holder[0]
                    break
                self._sink.note_progress()
                yield value
        finally:
            stop_event.set()
            t.join(timeout=3)
            # 关闭被放弃的流式响应，中断挂住的 HTTP 读，释放连接
            close = getattr(stream, "close", None)
            if close is not None:
                try:
                    close()
                except Exception:
                    pass


def _new_acc() -> dict:
    """新建字段累加器：各字段都按出现顺序累积。"""
    return {"actions": [], "speech_parts": [], "summary": [],
            "memory": [], "emotion": [], "mood": [], "vitals": []}


class _NullSink:
    """不需要进展上报的调用方（整段解析）用的空实现。"""

    def note_progress(self) -> None:
        pass

    def note_finish_reason(self, reason: str) -> None:
        pass


def parse_behavior(content: str, resolve=ACTION_NAMES.__contains__,
                   action_fallback: bool = True) -> BehaviorOutput:
    """整段解析一次 LLM 输出（非流式路径）。"""
    return BehaviorParser(_NullSink(), resolve).parse_behavior(content, action_fallback=action_fallback)


def parse_stream_chunks(stream, total_timeout: float, sink: BehaviorSink, tag: str = "",
                        cancel_check: Optional[Callable[[], bool]] = None,
                        on_chunk=None, on_stream_end=None,
                        action_fallback: bool = True) -> tuple[str, dict]:
    """消费一条流式响应（流式路径），返回 (原始输出文本, tool_calls 表)。"""
    return BehaviorParser(sink).collect_stream(
        stream, total_timeout, tag=tag, cancel_check=cancel_check,
        on_chunk=on_chunk, on_stream_end=on_stream_end, action_fallback=action_fallback)


def clean_arguments(raw) -> str:
    """解析后重新序列化：流式拼接残留会让后续请求被供应商拒绝。"""
    try:
        return json.dumps(json.loads(raw or "{}"), ensure_ascii=False)
    except (json.JSONDecodeError, TypeError):
        # 参数拼坏时只能回空对象让请求可用，但要在日志里留下原文
        logger.warning(f"[Parsing] tool arguments not JSON, dropped: {str(raw)[:200]}")
        return "{}"


def ordered_tool_calls(tool_calls_map: dict) -> list:
    """把流式拼出的调用表按序整理成执行用的列表，参数就地清洗。"""
    calls = []
    for idx in sorted(tool_calls_map.keys()):
        call = tool_calls_map[idx]
        clean = clean_arguments(call.get("arguments"))
        call["arguments"] = clean
        row = {"id": call["id"], "name": call["name"], "arguments": clean}
        if call.get("thought_signature"):
            row["thought_signature"] = call["thought_signature"]
        calls.append(row)
    return calls


def _build_output(acc: dict, speech_streamed: bool) -> BehaviorOutput:
    # 保留分段换行：台词按段播出；没有原文的路径投影逐行还原成 Speech 行
    return BehaviorOutput(
        actions=acc["actions"],
        action_fallback=acc.get("fallback", False),
        speech="\n".join(acc["speech_parts"]) if acc["speech_parts"] else None,
        speech_parts=list(acc["speech_parts"]),
        speech_streamed=speech_streamed,
        summary=acc["summary"][0] if acc["summary"] else None,
        memory_line=acc["memory"][0] if acc["memory"] else None,
        emotion=", ".join(acc["emotion"]) if acc["emotion"] else None,
        mood_deltas=parse_mood_line(acc["mood"][0]) if acc["mood"] else None,
        vitals_deltas=parse_vitals_line(acc["vitals"][0]) if acc["vitals"] else None,
    )


def _attach_raw(output: BehaviorOutput, raw: str) -> BehaviorOutput:
    """把响应原文挂到输出；没有解析出字段的正文由调用方记为 failed_turn，不进历史。"""
    if raw and output.has_fields():
        output.raw = raw
    return output


def _log_stream_done(tag: str, elapsed: float, finish_reason, stream_usage) -> None:
    usage_log = f", finish_reason: {finish_reason}"
    if stream_usage:
        usage_log += (f", tokens: prompt={stream_usage.prompt_tokens}, "
                      f"completion={stream_usage.completion_tokens}, "
                      f"total={stream_usage.total_tokens}")
    logger.info(f"[{datetime.now().strftime('%H:%M:%S')}] [Behavior] "
                f"stream completed in {elapsed:.2f}s ({tag}){usage_log}")
