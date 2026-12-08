"""会话发起与收场：依赖检查、桥拉起、适配器装配。本模块不导入 Qt。"""

import logging
import os
from pathlib import Path

from pet.config import config
from pet.playtogether import get_playtogether_host, get_playtogether_session
from pet.playtogether.bridge import (BridgeError, PlaytogetherBridgeClient, PlaytogetherBridgeProcess,
                                     bridge_dir, reap_stale_bridges, CONNECT_TIMEOUT_S)
from pet.playtogether.playtogether_catalog import find_playtogether, load_playtogether_settings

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


def _stale_turn_reply(session):
    """会话结束后拦下模型回合的 start 调用。"""
    token = session.current_turn_token()
    if token is not None and not session.token_current(token):
        return {"headline": "这一轮已经结束，不再改动一起玩会话",
                "data": {"code": "stale_turn"}}
    return None


def start_playtogether(playtogether_id: str, from_turn: bool = False):
    """起会话：切窗口、拉起桥、把 op 清单注册成工具；`from_turn` 为真时校验回合是否仍有效。"""
    session = get_playtogether_session()
    if from_turn:
        stale = _stale_turn_reply(session)
        if stale is not None:
            return stale
    if session.has_active_session():
        return {"headline": "已经在一起玩，先结束当前会话"}

    host = get_playtogether_host()
    wiring = getattr(host, "wiring", None) if host is not None else None
    if wiring is None:
        return {"headline": "一起玩运行时未装配，重启客户端后重试",
                "data": {"code": "not_installed"}}

    entry = find_playtogether(playtogether_id)
    if entry is None or entry.adapter_factory is None:
        return {"headline": f"没有登记这款游戏：{playtogether_id}",
                "data": {"code": "playtogether_unknown"}}

    settings = load_playtogether_settings(playtogether_id)
    adapter = entry.adapter_factory()
    adapter.settings = settings
    session.use_adapter(adapter)
    wiring.use_adapter(adapter)

    missing = check_dependencies(entry)
    if missing:
        return {"headline": missing_report(missing),
                "data": {"code": "missing_dependency",
                         "missing": [item.describe() for item in missing]}}

    directory = bridge_directory()
    if not os.path.isdir(directory):
        return {"headline": f"控制桥目录不存在：{directory}",
                "data": {"code": "bridge_missing"}}

    blocked = adapter.preflight(settings)
    if blocked is not None:
        return blocked

    begun = wiring.begin()
    if begun.get("headline"):
        return begun

    reap_stale_bridges(directory)
    process = PlaytogetherBridgeProcess(
        node=config.PLAY_BRIDGE_NODE, directory=directory, playtogether=playtogether_id,
        settings=adapter.bridge_settings(settings))
    try:
        ready = process.start()
    except BridgeError as e:
        wiring.finish_now("start_failed")
        return {"headline": f"控制桥启动失败：{e.reason or e.code}",
                "data": {"code": e.code}}

    client = PlaytogetherBridgeClient(ready["port"], process.token)
    try:
        catalog = client.start(timeout_s=CONNECT_TIMEOUT_S)
    except BridgeError as e:
        client.stop()
        process.stop()
        wiring.finish_now("handshake_failed")
        return {"headline": f"连接游戏失败：{e.reason or e.code}",
                "data": {"code": e.code}}

    try:
        adapter.attach_tools(client)
    except KeyError as e:
        client.stop()
        process.stop()
        wiring.finish_now("tool_missing")
        return {"headline": str(e), "data": {"code": "tool_missing"}}

    wiring.mark_started()
    try:
        session.attach(playtogether_id=playtogether_id, process=process, client=client)
    except Exception as e:
        # attach 失败已自行回收连接；这里补收场，避免摘要器与会话窗口停在半启动状态
        logger.warning(f"[playtogether] attach failed: {e}")
        wiring.finish_now("attach_failed")
        return {"headline": f"会话启动失败：{e}", "data": {"code": "attach_failed"}}
    return {"headline": f"开始一起玩 {entry.label}",
            "data": {"playtogether": playtogether_id, "ops": [op.get("name") for op in catalog]}}


def stop_playtogether(playtogether_id: str):
    """结束会话：投递 end 控制条目，由推进点执行。"""
    session = get_playtogether_session()
    if not session.has_active_session():
        return {"headline": "当前没有进行中的一起玩会话"}
    session.push("end", "")
    session.pump()
    entry = find_playtogether(playtogether_id)
    return {"headline": f"结束一起玩 {entry.label if entry is not None else playtogether_id}"}
