"""会话发起与收场：依赖检查、桥拉起、适配器装配。本模块不导入 Qt。"""

import logging
import os
from pathlib import Path

from pet.config import config
from pet.playtogether import get_game_host, get_game_session
from pet.playtogether.bridge import (BridgeError, GameBridgeClient, GameBridgeProcess,
                                     bridge_dir, reap_stale_bridges, CONNECT_TIMEOUT_S)
from pet.playtogether.catalog import find_playtogether, load_game_settings
from pet.playtogether.op_tools import register_ops
from pet.settings import app_dir

logger = logging.getLogger(__name__)


class MissingDependency:
    """一项缺失的依赖。`kind` 取值 node / npm / python，`install` 面向用户的补救说明。"""

    def __init__(self, kind: str, name: str, install: str):
        self.kind = kind
        self.name = name
        self.install = install

    def describe(self) -> str:
        return f"{self.name}（{self.install}）"


def _node_available(node: str) -> bool:
    import shutil

    return shutil.which(node) is not None


def _npm_available() -> bool:
    import shutil

    return shutil.which("npm") is not None


def _missing_node_packages(directory: str, packages: tuple[str, ...]) -> list[str]:
    """按 node_modules 布局判断包是否已安装；桥目录不可用时全部算缺失。"""
    # 不调 require.resolve：本函数在托盘点击时同步执行，起 node 子进程会冻结界面
    if not packages:
        return []
    root = Path(directory) / "node_modules"
    missing = []
    for name in packages:
        manifest = root / name / "package.json"
        if not manifest.is_file():
            missing.append(name)
    return missing


def _missing_python_modules(modules: tuple[str, ...]) -> list[str]:
    import importlib.util

    return [name for name in modules if importlib.util.find_spec(name) is None]


def bridge_directory() -> str:
    """桥目录；配置留空时按包位置解析仓库内 game-bridge/。"""
    return bridge_dir(config.PLAY_BRIDGE_DIR)


def auth_directory() -> str:
    """正版登录缓存目录；与 scripts/login_minecraft.js 写的是同一处。"""
    return str(Path(app_dir()) / "minecraft_auth")


def check_dependencies(entry) -> list[MissingDependency]:
    """校验一款游戏的运行依赖，返回缺失清单；空列表表示可运行。"""
    missing: list[MissingDependency] = []
    if entry.node_packages:
        node = config.PLAY_BRIDGE_NODE
        if not _node_available(node):
            missing.append(MissingDependency(
                "node", "Node.js", "去 nodejs.org 下载 18 以上版本安装，装完重开桌宠"))
        elif not _npm_available():
            missing.append(MissingDependency(
                "npm", "npm", "重装 Node.js 并勾选 npm，装完重开桌宠"))
        else:
            directory = bridge_directory()
            for name in _missing_node_packages(directory, entry.node_packages):
                missing.append(MissingDependency(
                    "package", name, "桥依赖，装好才能连服务器"))
    for name in _missing_python_modules(entry.python_modules):
        missing.append(MissingDependency(
            "python", name, "运行 pip install -r requirements.txt"))
    return missing


def missing_report(missing: list[MissingDependency]) -> str:
    """缺失清单：按补救动作分组，同一条说明只写一次。"""
    groups: dict[str, list[str]] = {}
    for item in missing:
        groups.setdefault(item.install, []).append(item.name)
    lines = []
    for install, names in groups.items():
        lines.append(f"{'、'.join(names)}：{install}")
    return "\n".join(lines)


def can_auto_install(missing: list[MissingDependency]) -> bool:
    """只有桥的 npm 包缺失能自动装；缺 Node.js、npm 本身或 Python 模块都要用户自己装。"""
    return bool(missing) and all(item.kind == "package" for item in missing)


def _bridge_settings(settings: dict) -> dict:
    """交给桥的配置：正版登录补上缓存目录的绝对路径。"""
    payload = dict(settings)
    if payload.get("auth") == "microsoft":
        payload["profiles_folder"] = auth_directory()
    return payload


def _microsoft_login_missing(settings: dict) -> str:
    """正版登录的前置检查，通过时返回空串。"""
    account = (settings.get("auth_account") or "").strip()
    if not account:
        return "正版登录缺少账号名，在面板填「登录账号」后保存"
    cache = Path(auth_directory())
    if not cache.is_dir():
        return f"还没有正版登录，在面板点「登录」完成 {account} 的授权"
    return ""


def start_playtogether(game_id: str):
    """起会话：切窗口、拉起桥、把 op 清单注册成工具。"""
    session = get_game_session()
    if session.has_active_session():
        return {"headline": "已经在一起玩，先结束当前会话"}

    host = get_game_host()
    wiring = getattr(host, "wiring", None) if host is not None else None
    if wiring is None:
        return {"headline": "一起玩运行时未装配，重启客户端后重试",
                "data": {"code": "not_installed"}}

    settings = load_game_settings(game_id)

    adapter = getattr(wiring, "adapter", None)
    if adapter is not None:
        adapter.settings = settings
        session.use_adapter(adapter)

    entry = find_playtogether(game_id)
    if entry is not None:
        missing = check_dependencies(entry)
        if missing:
            return {"headline": missing_report(missing),
                    "data": {"code": "missing_dependency",
                             "missing": [item.describe() for item in missing]}}

    directory = bridge_directory()
    if not os.path.isdir(directory):
        return {"headline": f"控制桥目录不存在：{directory}",
                "data": {"code": "bridge_missing"}}

    if settings.get("auth") == "microsoft":
        missing = _microsoft_login_missing(settings)
        if missing:
            return {"headline": missing, "data": {"code": "auth_required"}}

    begun = wiring.begin()
    if begun.get("headline"):
        return begun

    reap_stale_bridges(directory)
    process = GameBridgeProcess(
        node=config.PLAY_BRIDGE_NODE, directory=directory, game=game_id,
        settings=_bridge_settings(settings),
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
        ops = client.start(timeout_s=CONNECT_TIMEOUT_S)
    except BridgeError as e:
        client.stop()
        process.stop()
        wiring.finish_now("handshake_failed")
        return {"headline": f"连接游戏失败：{e.reason or e.code}",
                "data": {"code": e.code}}

    tool_group = getattr(adapter, "tool_group", "") or game_id
    try:
        register_ops(client, tool_group, ops)
    except KeyError as e:
        client.stop()
        process.stop()
        wiring.finish_now("tool_missing")
        return {"headline": str(e), "data": {"code": "tool_missing"}}

    wiring.mark_started()
    session.attach(game_id=game_id, process=process, client=client)
    return {"headline": f"开始一起玩 {game_id}",
            "data": {"game": game_id, "ops": [op.get("name") for op in ops]}}


def stop_playtogether(game_id: str):
    """结束会话：投递 end 控制条目，由推进点执行。"""
    session = get_game_session()
    if not session.has_active_session():
        return {"headline": "当前没有进行中的一起玩会话"}
    session.push("end", "")
    session.pump()
    return {"headline": f"结束一起玩 {game_id}"}
