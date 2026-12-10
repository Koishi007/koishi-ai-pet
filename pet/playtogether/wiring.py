"""装配：把会话内核接到桌宠的说话通道、事件日志与 LLM 网关；接线只在 `install()` 一处。"""

import logging
import threading
import time

from pet.brain.budget import output_budget
from pet.brain.parsing import ordered_tool_calls, parse_stream_chunks
from pet.config import config
from pet.playtogether import (get_playtogether_host, get_playtogether_session,
                              init_playtogether_session, set_playtogether_host)
from pet.playtogether.activity import KIND_CONNECT, KIND_MODEL, KIND_TOOL
from pet.playtogether.playtogether_catalog import find_playtogether, load_playtogethers
from pet.brain.projection import elastic_cap
from pet.brain.summary import claim, release
from pet.playtogether.session_window import (
    SessionFinisher, enter_session, leave_session, rollup_items, write_rollup,
)
from pet.playtogether.turn import PlaytogetherTurn, history_messages
from pet.tools.context import TOOL_CTX
from pet.tools.registry import PLAYTOGETHER_TOOL_GROUP, TOOL_REGISTRY

logger = logging.getLogger(__name__)

# 会话期间额外下发的分组
PLAYTOGETHER_GROUPS = frozenset({PLAYTOGETHER_TOOL_GROUP})


class _StreamSink:
    """流式解析器要的最小落点：结束原因与未解析样本只记日志，思考正文转调试面板。"""

    def __init__(self, agent=None):
        self._agent = agent

    def note_finish_reason(self, reason):
        logger.debug(f"[playtogether] finish_reason: {reason}")

    def note_progress(self):
        return None

    def note_unparsed(self, sample: str):
        logger.debug(f"[playtogether] unparsed sample: {sample[:80]!r}")

    def note_reasoning(self, text: str, tag: str = "", final: bool = False):
        """思考增量只给调试面板，不进上下文。"""
        signal = getattr(self._agent, "reasoning_logged", None)
        if signal is not None and (text or final):
            signal.emit(tag or "playtogether", text, final)


class PlaytogetherWiring:
    """会话与桌宠之间的接线。"""

    def __init__(self, agent):
        self._agent = agent
        self._playtogether_session_id = ""
        self._finisher = None
        self._adapter = None
        self._to_main = None

    def use_adapter(self, adapter) -> None:
        """会话开始前确定当前游戏的适配器；会话与单轮计算都经它取游戏语义。"""
        self._adapter = adapter

    def install(self, host) -> None:
        """把依赖注入会话，并登记游戏、工具与命令。"""
        load_playtogethers()
        # 宿主自己造的会话必须登记为单例，`get_playtogether_session()` 取到的才是接好依赖的这个
        init_playtogether_session(host.session)
        self._to_main = host.dispatch
        host.session.bind(
            speak=self._speak,
            show_emotion=self._show_emotion,
            finish=self._finish,
            turn=self._turn_for_call,
            record_turn=self._record_turn,
            record_entry=self._record_entry,
            record_completion=TOOL_CTX.complete_async,
            record_chat=self._record_chat,
            run_in_background=self._run_in_background,
            busy=self._report_busy,
        )
        set_playtogether_host(host)

    def _report_busy(self, busy: bool) -> None:
        """会话在途状态交给桌宠的加载粒子；发信号要在主线程，`pump` 可能来自工具线程。"""
        dispatch = self._to_main or (lambda fn: fn())
        dispatch(lambda: self._agent.set_llm_loading(busy))

    def begin(self) -> dict:
        """起会话前切到游戏会话窗口，并记下摘要起点。"""
        store = self._agent.behavior.events
        if store is None or not store.available:
            return {"headline": "事件日志不可用，无法开始一起玩",
                    "data": {"code": "store_unavailable"}}
        if self._playtogether_session_id:
            return {"headline": "已经在一起玩，先结束当前会话",
                    "data": {"code": "already_active"}}
        self._playtogether_session_id = enter_session(store, self._label())
        playtogether_session_id = self._playtogether_session_id
        self._clear_activity()
        self._note(KIND_CONNECT, f"开始会话，游戏是{self._label() or '未知游戏'}")
        return {"headline": "", "data": {"session_id": playtogether_session_id}}

    def _note(self, kind: str, text: str) -> None:
        """记一条活动流水；宿主未装配时静默跳过。"""
        host = get_playtogether_host()
        if host is not None:
            host.session.note(kind, text)

    def _clear_activity(self) -> None:
        """清掉上一局的流水；缓冲归内核持有，面板按版本号跟上。"""
        host = get_playtogether_host()
        if host is not None:
            host.session.clear_activity()

    def _label(self) -> str:
        """当前游戏名，写进会话起止的通知正文。"""
        if self._adapter is None:
            return ""
        entry = find_playtogether(self._adapter.playtogether_id)
        return entry.label if entry is not None else self._adapter.playtogether_id

    def mark_started(self) -> None:
        """桥就绪后记下摘要起点。"""
        if not self._playtogether_session_id:
            return
        self._finisher = SessionFinisher(
            store=self._agent.behavior.events, gateway=self._gateway(),
            run_in_background=self._run_in_background,
            memory_store=self._memory_store())
        self._finisher.set_label(self._label())
        self._finisher.mark_started(self._playtogether_session_id)

    def finish_now(self, reason: str) -> None:
        """启动失败收场：记一行结束，切回桌面会话，不写摘要。"""
        self._finisher = None
        started = bool(self._playtogether_session_id)
        self._playtogether_session_id = ""
        if started:
            self._note(KIND_CONNECT, "结束会话（启动失败）")
        self._leave_desktop(reason)

    def _leave_desktop(self, reason: str) -> None:
        """切回桌面会话窗口；失败只记录，不阻断收场。"""
        store = self._agent.behavior.events
        if store is None or not store.available:
            return
        try:
            leave_session(store, self._label())
        except Exception as e:
            logger.warning(f"[playtogether] leave session failed ({reason}): {e}")

    def _turn_for_call(self, entries, note, skip=(), token=None):
        """按当前适配器现做一轮计算；适配器在会话开始时才确定。token 一并交给回合，供其响应会话取消。"""
        return self._turn()(entries, note, skip, token=token)

    def _turn(self) -> PlaytogetherTurn:
        """一轮的完整计算；工具声明与游戏名按当前游戏的适配器取。"""
        adapter = self._adapter
        return PlaytogetherTurn(
            complete=self._call_llm,
            playtogether_name=self._label(),
            guide=adapter.system_prompt_insert,
            tools=self._tools,
            observe=self._observe_scene,
            history=self._history,
            record_tool_events=self._record_tool_events,
            memory=self._memory_text,
            narrate=self._narrate,
            speak_aside=self._apply_speech,
            owns=lambda token: get_playtogether_session().token_current(token),
            note=self._note_activity,
            vision=lambda: self._agent.behavior.has_vision,
            steer=lambda token: get_playtogether_session().take_steering(token),
            plan=lambda: get_playtogether_session().plan_text(),
            user_prompt=adapter.user_prompt,
        )

    def _note_activity(self, text: str, token: object | None = None) -> None:
        """把一次工具执行记进面板的活动流水；写入经会话落回主线程，令牌失效的行不落笔。"""
        host = get_playtogether_host()
        if host is not None:
            host.session.note(KIND_TOOL, text, token)

    def _narrate(self, output) -> None:
        """工具轮次的中间台词，经会话回主线程播报。"""
        host = get_playtogether_host()
        if host is not None:
            host.session.narrate(output)

    def _memory_text(self) -> str:
        """注入核心记忆与本模式记下的游戏记忆；记忆不可用时返回空串。"""
        store = self._memory_store()
        if store is None:
            return ""
        try:
            return store.retrieve_game_context() or ""
        except Exception as e:
            logger.warning(f"[playtogether] memory recall failed: {e}")
            return ""

    def _memory_store(self):
        """长期记忆库；由装配入口注入，与桌面模式共用同一个实例。"""
        return getattr(self._agent, "memory_store", None)

    def _tools(self) -> list:
        """本轮下发的工具声明：游戏子包的分组加上会话级元工具分组。"""
        if self._adapter.client is None:
            return []
        group = self._adapter.tool_group
        if not group:
            return []
        return TOOL_REGISTRY.to_tool_specs(groups={group, *PLAYTOGETHER_GROUPS})

    def _history(self, skip: tuple = ()) -> list:
        """本会话的历史消息；从事件日志投影，会话切换即换窗口。"""
        return history_messages(
            self._agent.behavior.events, self._playtogether_session_id,
            self._adapter, time.time(), skip)

    def _observe_scene(self) -> str:
        try:
            observation = self._adapter.observe()
        except Exception as e:
            logger.warning(f"[playtogether] observe failed: {e}")
            return ""
        parts = [self._adapter.scene_text(observation),
                 self._adapter.feeling_text(observation)]
        return "\n".join(part for part in parts if part)

    def _speak(self, text: str) -> None:
        # 会话内台词直接交给 agent 播出
        self._apply_speech(text)

    def _apply_speech(self, text: str) -> None:
        self._agent.apply_speech_and_emotion(text)

    def _show_emotion(self, name: str) -> None:
        self._agent.apply_speech_and_emotion("", emotion=name)

    def _finish(self, reason: str) -> None:
        """会话结束：切回桌面会话并在后台补摘要。"""
        finisher, self._finisher = self._finisher, None
        playtogether_session_id, self._playtogether_session_id = self._playtogether_session_id, ""
        self._note(KIND_CONNECT, f"结束会话（{reason or '正常收场'}）")
        if finisher is None:
            # 没有摘要器时也要切回桌面会话
            if playtogether_session_id:
                self.finish_now(reason)
            return
        try:
            finisher.finish(reason)
        except Exception as e:
            logger.warning(f"[playtogether] finish failed: {e}")
            self.finish_now(reason)

    def _record_turn(self, output) -> None:
        """把本轮输出写进当前会话的事件日志，并视条目数触发一次滚动摘要。"""
        summary_line = " ".join(str(getattr(output, "summary", "") or "").split())
        if summary_line:
            self._note(KIND_MODEL, f"决策：{summary_line[:80]}")
        speech_line = " ".join(str(getattr(output, "speech", "") or "").split())
        if speech_line:
            self._note(KIND_MODEL, f"台词：{speech_line[:80]}")
        self._append("assistant_turn", output.assistant_fields())
        self._rollup_if_due()

    def _rollup_if_due(self) -> None:
        """未覆盖对话攒够一段就压成摘要；压掉的原文由 covers 在投影时隐藏。同一段只让一路压。"""
        session_id = self._playtogether_session_id
        if not session_id:
            return
        try:
            quota = self._adapter.context_quota() if self._adapter is not None else {
                "entries": config.PLAYTOGETHER_CONTEXT_ENTRIES}
            keep = int(quota["entries"])
            pending = rollup_items(self._agent.behavior.events, session_id,
                                   keep=keep, trigger=elastic_cap(keep))
        except Exception as e:
            logger.warning(f"[playtogether] rollup check failed: {e}")
            return
        if pending is None:
            return
        lines, covers = pending
        key = f"{session_id}:{covers[0]}"
        if not claim(key):
            return

        def done():
            release(key)

        try:
            queued = write_rollup(self._agent.behavior.events, session_id, lines, covers,
                                  self._gateway(), self._run_in_background, on_done=done)
        except Exception as e:
            logger.warning(f"[playtogether] rollup failed: {e}")
            queued = False
        if not queued:
            done()

    def _record_entry(self, event_type: str, text: str):
        """把入队条目写进事件日志，摘要与投影都从这里读；返回落库的事件。"""
        return self._append(event_type, {"text": text})

    def _record_chat(self, text: str) -> None:
        """玩家话语另写一份对话历史，供聊天历史窗口展示；失败只记录。"""
        store = getattr(self._agent, "conversation_store", None)
        if store is None:
            return
        try:
            store.add("user", text)
        except Exception as e:
            logger.warning(f"[playtogether] record chat failed: {e}")

    def _record_tool_events(self, group_id: str, calls: list, results: list) -> None:
        """工具调用与结果写成同组事件；参数序列化与 artifact 处理沿用桌面实现。"""
        record = getattr(self._agent.behavior, "record_tool_events", None)
        if record is None:
            return
        try:
            record(group_id, calls, results)
        except Exception as e:
            logger.warning(f"[playtogether] record tool events failed: {e}")

    def _append(self, event_type: str, payload: dict):
        store = self._agent.behavior.events
        if store is None or not store.available:
            return None
        try:
            return store.append(event_type, payload)
        except Exception as e:
            logger.warning(f"[playtogether] append {event_type} failed: {e}")
            return None

    def _call_llm(self, messages: list, tools: list | None = None):
        """一次流式补全，返回 (原始文本, 工具调用表)；失败按异常抛给会话层。"""
        stream = self._gateway().stream(
            messages, max_tokens=output_budget("playtogether", has_tools=bool(tools)),
            tools=tools, thinking=None)
        raw, calls = parse_stream_chunks(
            stream, config.LLM_STREAM_TIMEOUT, _StreamSink(self._agent),
            tag="playtogether", action_fallback=False)
        return raw, ordered_tool_calls(calls)

    def _gateway(self):
        return self._agent.behavior.gateway

    def _run_in_background(self, callable_) -> None:
        """模型调用与摘要都含网络请求，放 daemon 线程，与既有记忆写入同一做法。"""
        threading.Thread(target=callable_, daemon=True).start()


def install(agent, host) -> PlaytogetherWiring:
    """装配入口：接线并注入宿主。"""
    wiring = PlaytogetherWiring(agent)
    host.wiring = wiring
    wiring.install(host)
    return wiring
