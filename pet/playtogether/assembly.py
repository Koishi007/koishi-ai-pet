"""装配：把会话内核接到桌宠的说话通道、事件日志与 LLM 网关。

`pet/app.py` 在 Qt 对象建好后调用 `install()`，接线只在这一处。
内核与会话模块不依赖 Qt，也不反向 import 上层。
"""

import logging
import threading

from pet.brain.budget import output_budget
from pet.playtogether import get_game_session, set_game_host, yield_to
from pet.playtogether.context import SessionFinisher, enter_session, leave_session
from pet.playtogether.minecraft import core, register as register_minecraft

logger = logging.getLogger(__name__)


class PlaytogetherWiring:
    """会话与桌宠之间的接线。

    说话走 `apply_speech_and_emotion`，不走 `TOOL_CTX.speech`：那里无条件发信号，
    拦不住会话结束之后才到的台词。
    """

    def __init__(self, agent):
        self._agent = agent
        self._game_session_id = ""
        self._finisher = None

    def install(self, host) -> None:
        """把依赖注入会话，并注册工具、命令与游戏输入类型。"""
        register_minecraft()
        yield_to.bind_session(host.session)
        host.session.bind(
            speak=self._speak,
            show_emotion=self._show_emotion,
            finish=self._finish,
            llm=self._call_llm,
            observe=self._observe,
            record=self._record_turn,
        )
        set_game_host(host)

    def begin(self) -> dict:
        """起会话前切到游戏会话窗口，并记下起点供摘要跳过条件使用。

        返回空 headline 表示可以继续启动桥；非空则说明被拒绝，调用方直接返回它。
        """
        store = self._agent.behavior.events
        if store is None or not store.available:
            return {"headline": "事件日志不可用，无法开始陪玩",
                    "data": {"code": "store_unavailable"}}
        if self._game_session_id:
            return {"headline": "已经在陪玩中，先结束当前会话",
                    "data": {"code": "already_active"}}
        self._game_session_id = enter_session(store)
        game_session_id = self._game_session_id
        return {"headline": "", "data": {"session_id": game_session_id}}

    def mark_started(self) -> None:
        """桥就绪后记下摘要起点。"""
        if not self._game_session_id:
            return
        self._finisher = SessionFinisher(
            store=self._agent.behavior.events, gateway=self._gateway(),
            run_in_background=self._run_in_background)
        self._finisher.mark_started(self._game_session_id)

    def finish_now(self, reason: str) -> None:
        """启动失败：切回桌面会话，不写摘要。"""
        self._finisher = None
        self._game_session_id = ""
        store = self._agent.behavior.events
        if store is None or not store.available:
            return
        try:
            leave_session(store)
        except Exception as e:
            logger.warning(f"[playtogether] leave session failed ({reason}): {e}")

    def _speak(self, text: str) -> None:
        self._agent.apply_speech_and_emotion(text)

    def _show_emotion(self, name: str) -> None:
        self._agent.apply_speech_and_emotion("", emotion=name)

    def _finish(self, reason: str) -> None:
        """会话结束：切回桌面会话并在后台补摘要。"""
        finisher, self._finisher = self._finisher, None
        self._game_session_id = ""
        if finisher is None:
            return
        try:
            finisher.finish(reason)
        except Exception as e:
            logger.warning(f"[playtogether] finish failed: {e}")

    def _observe(self) -> dict:
        """当前场面：观察与注入文本一并给出；桥不可用时为空。"""
        client = get_game_session().client
        if client is None:
            return {"headline": "未连接", "body": "", "data": {}, "scene": ""}
        observation = core.observe(client)
        observation["scene"] = core.scene_text(observation)
        return observation

    def _record_turn(self, output) -> None:
        """把本轮输出写进当前会话的事件日志。"""
        store = self._agent.behavior.events
        if store is None or not store.available:
            return
        store.append("assistant_turn", output.assistant_fields())

    def _call_llm(self, messages: list, tools: list | None) -> str:
        """一次模型调用；失败按异常抛给会话层，由它走重试与停牌。"""
        reply = self._gateway().complete(
            messages, max_tokens=output_budget("playtogether", has_tools=bool(tools)),
            tools=tools)
        return getattr(reply, "content", "") or ""

    def _gateway(self):
        return self._agent.behavior.llm

    def _run_in_background(self, callable_) -> None:
        """摘要调用含网络请求，放 daemon 线程，与既有记忆写入同一做法。"""
        threading.Thread(target=callable_, daemon=True).start()


def install(agent, host) -> PlaytogetherWiring:
    """装配入口：接线并注入宿主。"""
    wiring = PlaytogetherWiring(agent)
    host.wiring = wiring
    wiring.install(host)
    return wiring
