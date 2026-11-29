"""会话发起与收场：开关检查、桥拉起、适配器装配。

命令方法与面板都经这里起会话，不各自拼装。桥与模型的接线在
`pet/app.py` 的装配处注入，本模块不导入 Qt。
"""

import json
import logging
import os
from pathlib import Path

from pet.config import config
from pet.playtogether import get_game_host, get_game_session
from pet.playtogether.game_bridge import BridgeError, GameBridgeClient, GameBridgeProcess, bridge_dir
from pet.playtogether.op_tools import register_ops

logger = logging.getLogger(__name__)


class GameStartError(Exception):
    """起会话被拒绝；`reason` 面向用户，说明拒绝原因与怎么改。"""

    def __init__(self, code: str, reason: str):
        super().__init__(reason)
        self.code = code
        self.reason = reason


class GameEntry:
    """一款可陪玩的游戏：标识、显示名、面板工厂。"""

    def __init__(self, game_id: str, label: str, panel_factory):
        self.game_id = game_id
        self.label = label
        self.panel_factory = panel_factory


_GAMES: dict[str, GameEntry] = {}


def register_game(game_id: str, label: str, panel_factory=None) -> None:
    """登记一款游戏；托盘菜单据此列出子项。重复登记覆盖。"""
    _GAMES[game_id] = GameEntry(game_id, label, panel_factory)


def registered_games() -> list[GameEntry]:
    """已登记的游戏，按标识排序。"""
    return [_GAMES[key] for key in sorted(_GAMES)]


def load_game_settings(game_id: str) -> dict:
    """读子包的私有配置；没有 config.json 时用 example 的默认值。"""
    directory = Path(__file__).resolve().parent / game_id
    example = directory / "config.example.json"
    for candidate in (directory / "config.json", example):
        if candidate.is_file():
            try:
                return json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as e:
                logger.warning(f"[playtogether] {candidate.name} 读取失败: {e}")
    return {}


def check_can_start(game_id: str) -> dict:
    """检查两层开关，返回该游戏的私有配置。任一为假都拒绝并说明原因。"""
    if not config.PLAY_ENABLED:
        raise GameStartError("disabled", "实时陪玩未启用，先在游戏面板打开「启用陪玩」")
    settings = load_game_settings(game_id)
    if not settings.get("enabled"):
        raise GameStartError("disabled", f"{game_id} 接入未启用，先在面板里勾选启用")
    return settings


def bridge_directory() -> str:
    """桥目录；配置留空时按包位置解析仓库内 game-bridge/。"""
    return bridge_dir(config.PLAY_BRIDGE_DIR)


def start_game(game_id: str):
    """起会话：检查开关、切窗口、拉起桥、把 op 清单注册成工具。"""
    session = get_game_session()
    if session.has_active_session():
        return {"headline": "已经在陪玩中，先结束当前会话"}

    host = get_game_host()
    wiring = getattr(host, "wiring", None) if host is not None else None
    if wiring is None:
        return {"headline": "陪玩运行时未装配，重启客户端后重试",
                "data": {"code": "not_installed"}}

    try:
        settings = check_can_start(game_id)
    except GameStartError as e:
        return {"headline": e.reason, "data": {"code": e.code}}

    directory = bridge_directory()
    if not os.path.isdir(directory):
        return {"headline": f"控制桥目录不存在：{directory}",
                "data": {"code": "bridge_missing"}}

    begun = wiring.begin()
    if begun.get("headline"):
        return begun

    process = GameBridgeProcess(
        node=config.PLAY_BRIDGE_NODE, directory=directory, game=game_id,
        settings=settings,
        windows={"event_merge_ms": settings.get("event_merge_ms", 2000),
                 "event_urgent_ms": settings.get("event_urgent_ms", 1000)})
    try:
        ready = process.start()
    except BridgeError as e:
        wiring.finish_now("start_failed")
        return {"headline": f"控制桥启动失败：{e.reason or e.code}",
                "data": {"code": e.code}}

    client = GameBridgeClient(ready["port"], process.token)
    try:
        ops = client.start()
    except BridgeError as e:
        client.stop()
        process.stop()
        wiring.finish_now("handshake_failed")
        return {"headline": f"控制桥握手失败：{e.code}",
                "data": {"code": e.code}}

    try:
        register_ops(client, game_id, ops)
    except KeyError as e:
        client.stop()
        process.stop()
        wiring.finish_now("tool_missing")
        return {"headline": str(e), "data": {"code": "tool_missing"}}

    wiring.mark_started()
    session.attach(game_id=game_id, process=process, client=client)
    return {"headline": f"开始陪玩 {game_id}",
            "data": {"game": game_id, "ops": [op.get("name") for op in ops]}}


def stop_game(game_id: str):
    """结束会话：投递 end 控制条目，由推进点执行。"""
    session = get_game_session()
    if not session.has_active_session():
        return {"headline": "当前没有进行中的陪玩会话"}
    session.push("end", "")
    session.pump()
    return {"headline": f"结束陪玩 {game_id}"}
