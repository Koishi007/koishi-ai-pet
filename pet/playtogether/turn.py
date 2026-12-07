"""单轮计算：拼上下文、带工具调模型、执行工具、解析输出。在工作线程执行，不修改会话状态。"""

import json
import logging
import re
import time

from pet.brain.history import build_history, context_budget
from pet.brain.projection import Budget, Profile, elastic_cap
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

# 元工具：整批调用都是它时不占轮次配额，另设上限防死循环
_META_TOOL_NAMES = frozenset({"plan__create", "plan__update"})
_META_MAX_ROUNDS = 99

_STEER_LEAD = "刚刚又出现了这些情况："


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
    """按类型把条目分块，同类型合成一块，顺序按首次出现。"""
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


def _entry_types(entries: list) -> tuple:
    """本轮条目的类型名，按到达顺序。"""
    return tuple(getattr(entry, "type", "") for entry in entries)


def _player_spoke(entries: list) -> bool:
    """本轮有没有玩家话语；由类型登记表的 `from_owner` 判定。"""
    for type_id in _entry_types(entries):
        try:
            spec = lookup(type_id)
        except KeyError:
            continue
        if spec.from_owner:
            return True
    return False


def _image_parts(images: list) -> list:
    """工具回执的图片：来源逐条写在图前，拼成一条 user 消息。"""
    parts = [{"type": "text", "text": "附图："}]
    for image, source in images:
        parts.append({"type": "text", "text": f"来源：{source}"})
        parts.append({"type": "image", "mime": image.get("mime", "image/png"),
                      "data": image.get("base64", "")})
    return parts


def _entry_images(entries: list) -> list[tuple[dict, str]]:
    """条目带进来的画面，配上它自己的文字当来源说明。"""
    out = []
    for entry in entries:
        text = str(getattr(entry, "text", "") or "").strip()
        for image in getattr(entry, "images", ()) or ():
            out.append((image, text[:60] or "用户发来画面"))
    return out


class PlaytogetherTurn:
    """游戏会话的一次调用。`complete` 返回带 `content` 与 `tool_calls` 的结果。"""

    def __init__(self, complete, playtogether_name: str, guide=None, tools=None, observe=None,
                 history=None, record_tool_events=None, memory=None,
                 narrate=None, speak_aside=None, max_rounds: int | None = None,
                 now=None, owns=None, note=None, vision=None, steer=None, plan=None,
                 user_prompt=None):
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
        self._note_hook = note
        self._vision = vision or (lambda: False)
        self._steer = steer
        self._plan = plan
        self._user_prompt = user_prompt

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
        state = "\n\n".join(part for part in (self._scene(), self._plan_text()) if part)
        blocks = [prompts.section(prompts.STATE_TITLE) + prompts.STATE_NOTE
                  + ("\n" + state if state else "")]
        game = self._game_prompt(entries)
        why = [prompts.section(prompts.WHY_TITLE)]
        if game["notice"]:
            why.append(game["notice"])
        for label, hint, texts in _block_of(entries, self._now()):
            why.append(prompts.block(label) + "\n" + "\n".join(texts))
            if hint:
                why.append(hint)
        if note:
            why.append(note)
        if len(why) > 1:
            blocks.append("\n\n".join(why))
        current = "\n\n".join(blocks)
        if game["steps"]:
            current = current + "\n\n" + game["steps"]
        return [
            *self._merge_system(self._history(skip)),
            {"role": "user", "content": self._user_content(current, _entry_images(entries))},
        ]

    def _game_prompt(self, entries: list) -> dict:
        """本局 user 段的游戏侧内容：危机提示与行动步骤；取不到按空处理。"""
        if self._user_prompt is None:
            return {"notice": "", "steps": ""}
        try:
            prompt = self._user_prompt(_player_spoke(entries)) or {}
        except Exception as e:
            logger.warning(f"[PlaytogetherTurn] user_prompt failed: {e}")
            return {"notice": "", "steps": ""}
        return {"notice": str(prompt.get("notice") or "").strip(),
                "steps": str(prompt.get("steps") or "").strip()}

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

    def _plan_text(self) -> str:
        if self._plan is None:
            return ""
        try:
            return self._plan() or ""
        except Exception as e:
            logger.warning(f"[PlaytogetherTurn] plan failed: {e}")
            return ""

    def _converse(self, messages: list, token: object | None = None) -> PlaytogetherSessionOutput:
        """调模型；请求工具时先播台词再执行工具，令牌失效即收手。"""
        tools = self._tools()
        content = ""
        calls: list = []
        rounds = self.max_rounds
        budget = LoopBudget(max_rounds=rounds)
        budget.apply_floor(messages)
        budget.set_schema_tokens(tools)
        repeat = RepeatGuard()
        meta_rounds = 0
        # 请求次数是工具轮次加一：最后一轮只取结论，不再执行工具
        while True:
            if token is not None and not self._is_current(token):
                logger.info("[PlaytogetherTurn] call cancelled, stop before model call")
                return parse(content)
            # 压力判定在请求之前
            if budget.pressure_hit(messages):
                logger.warning(
                    f"[PlaytogetherTurn] stop by pressure after {budget.rounds_done} rounds")
                return parse(content)
            messages = self._with_steering(messages, token)
            content, calls = self._complete(messages, tools=tools or None)
            if not calls:
                return parse(content)
            if token is not None and not self._is_current(token):
                logger.info("[PlaytogetherTurn] call cancelled, drop pending tool calls")
                return parse(content)
            all_meta = all(call.get("name") in _META_TOOL_NAMES for call in calls)
            if not all_meta and budget.rounds_exhausted():
                logger.warning(
                    f"[PlaytogetherTurn] reached MAX_TOOL_ROUNDS={rounds} "
                    f"(pruned={budget.pruned})")
                return parse(content)
            # 工具调用那一轮的正文先播出去
            output = parse(content)
            if output.summary:
                # 工具轮的 Summary 不进结果也不进历史，留一条记录便于观察收敛
                logger.debug("[PlaytogetherTurn] 工具轮带了 Summary，已忽略：%s",
                             output.summary[:40])
            self._narrate(output)
            messages = self._with_tool_round(messages, content, calls, budget, token)
            if all_meta:
                meta_rounds += 1
                if meta_rounds >= _META_MAX_ROUNDS:
                    logger.warning(
                        f"[PlaytogetherTurn] reached META_MAX_ROUNDS={_META_MAX_ROUNDS}")
                    return parse(content)
            else:
                budget.note_round()
            for call in calls:
                note = repeat.observe(call.get("name", ""), call.get("arguments"))
                if note:
                    messages = [*messages, {"role": "user", "content": note}]

    def _with_steering(self, messages: list, token: object | None = None) -> list:
        """把在途到达的急件插进当前对话；没有插话钩子时原样返回。"""
        if self._steer is None:
            return messages
        try:
            entries = self._steer(token)
        except Exception as e:
            logger.warning(f"[PlaytogetherTurn] steering failed: {e}")
            return messages
        text = self._steer_text(entries) if entries else ""
        if not text:
            return messages
        return [*messages, {"role": "user",
                            "content": self._user_content(text, _entry_images(entries))}]

    def _steer_text(self, entries: list) -> str:
        """插话正文：沿用触发段的标签与提示。"""
        parts = []
        for label, hint, texts in _block_of(entries, self._now()):
            part = prompts.block(label) + "\n" + "\n".join(texts)
            parts.append(part + ("\n" + hint if hint else ""))
        if not parts:
            return ""
        return _STEER_LEAD + "\n\n" + "\n\n".join(parts)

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

    def _picture_messages(self, images: list[tuple[dict, str]]) -> list[dict]:
        """工具轮次的附图消息：图片不能挂在 tool 消息上，另起一条 user 消息带走。"""
        if not images:
            return []
        if not self._vision():
            return [{"role": "user", "content": "不支持图片输入，图片未发送"}]
        return [{"role": "user", "content": _image_parts(images)}]

    def _user_content(self, text: str, images: list[tuple[dict, str]]) -> str | list:
        """user 段的正文与图片：图片归它自己那一块，和正文排在同一条消息里。"""
        if not images:
            return text
        if not self._vision():
            return text + "\n\n不支持图片输入，图片未发送"
        return [{"type": "text", "text": text},
                *({"type": "image", "mime": image.get("mime", "image/png"),
                   "data": image.get("base64", "")} for image, _source in images)]

    def _with_tool_round(self, messages: list, content: str, calls: list, budget=None,
                         token: object | None = None) -> list:
        """执行一批工具，把调用与结果按协议追加成消息，超长结果按预算裁剪。"""
        assistant = {"role": "assistant", "tool_calls": [
            {"id": call["id"], "name": call["name"], "arguments": call["arguments"]}
            for call in calls]}
        if content.strip():
            assistant["content"] = content
        out = [*messages, assistant]
        recorder = _Recorder(self._record_tool_events)
        batches = execute_tool_batch(calls, ToolExecutor(), recorder,
                                     speak_aside=self._speak_aside)
        images = []
        for call, batch in zip(calls, batches):
            self._note_tool(call, batch, token)
            text = budget.prune_tool_text(batch.text) if budget is not None else batch.text
            out.append({"role": "tool", "tool_call_id": call["id"], "content": text})
            for image in batch.result.meta.get("images") or []:
                images.append((image, image.get("caption") or call["name"]))
        if images:
            out.extend(self._picture_messages(images))
        return out

    def _note_tool(self, call: dict, batch, token: object | None = None) -> None:
        """把这次工具调用翻成一行记录；令牌随记录交下去，落笔时才判这一轮是否还作数。"""
        hook = self._note_hook
        if hook is None:
            return
        try:
            hook(describe_tool_call(call, batch), token)
        except Exception as e:
            logger.warning(f"[PlaytogetherTurn] note tool failed: {e}")


def describe_tool_call(call: dict, batch) -> str:
    """把一次工具调用翻成一行记录；游戏工具按 script 的 code 列出 op 名与成败。"""
    name = _short_name(call.get("name", ""))
    ok = bool(getattr(getattr(batch, "result", None), "ok", False))
    mark = "成功" if ok else "失败"
    detail = _tool_detail(call)
    head = f"{name} {mark}"
    if detail:
        head = f"{head}：{detail}"
    if not ok:
        reason = _tool_failure(batch)
        if reason:
            head = f"{head}（{reason}）"
    return head


# 工具名里的分组前缀去掉，面板只显示方法名
def _short_name(name: str) -> str:
    return name.split("__", 1)[-1] if "__" in name else name


def _tool_detail(call: dict) -> str:
    """调用的关键参数摘要；脚本类给出 op 清单，玩家原话与自由文本不记。"""
    try:
        args = json.loads(call.get("arguments") or "{}")
    except (json.JSONDecodeError, TypeError):
        return ""
    if not isinstance(args, dict):
        return ""
    code = args.get("code")
    if isinstance(code, str):
        return _script_ops(code)
    parts = []
    for key in ("action", "block", "target", "name", "command"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(f"{key}={value.strip()[:40]}")
    return "、".join(parts)


# 脚本里调 op 的写法：await bot.<name>(
_OP_CALL = re.compile(r"bot\.([A-Za-z_][\w]*)\s*\(")


def _script_ops(code: str) -> str:
    """从脚本正文里抽出 op 名，按出现顺序去重。"""
    names = list(dict.fromkeys(_OP_CALL.findall(code or "")))
    if not names:
        return "脚本（无 op 调用）"
    shown = "、".join(names[:6])
    more = f" 等 {len(names)} 个" if len(names) > 6 else ""
    return f"脚本 {shown}{more}"


def _tool_failure(batch) -> str:
    """失败原因的一句话摘要。"""
    result = getattr(batch, "result", None)
    message = str(getattr(result, "error_message", "") or "").strip()
    if not message:
        return ""
    first = message.splitlines()[0]
    return first[:80]


class _Recorder:
    """`execute_tool_batch` 需要的最小会话协议：记账，不参与工具发现与旁白。"""
    meta_tool_names = _META_TOOL_NAMES
    meta_tool_max_rounds = _META_MAX_ROUNDS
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
    profile = Profile(name="native", tool_channel="native",
                      replay_args_mode=config.NATIVE_REPLAY_ARGS)
    return build_history(store, session_id, playtogether_budget(adapter, now),
                         profile, skip)


def playtogether_budget(adapter=None, now: float = 0.0) -> Budget:
    """游戏会话的投影配额；条数与 token 来自该游戏私有配置，注入上限按桌面同一口径取弹性上界。"""
    quota = adapter.context_quota() if adapter is not None else {
        "entries": config.PLAYTOGETHER_CONTEXT_ENTRIES,
        "tokens": config.PLAYTOGETHER_CONTEXT_TOKENS}
    return context_budget(elastic_cap(int(quota["entries"])), quota["tokens"], now,
                          config.CONTEXT_HALF_LIFE_S)
