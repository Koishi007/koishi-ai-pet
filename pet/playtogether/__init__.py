"""一起玩运行时；带 Qt 的 `qt_host` 与 `<game>/panel.py` 由 `pet/app.py` 按需导入。"""

from pet.playtogether import desktop_yield
from pet.playtogether.session import PlaytogetherSession
from pet.tools.context import TOOL_CTX

_session = None
_host = None


def get_playtogether_session(adapter=None):
    """取会话单例；首次调用时创建，`adapter` 决定该局的配额与节奏。"""
    global _session
    if _session is None:
        _session = PlaytogetherSession(adapter=adapter)
        desktop_yield.bind_session(_session)
    elif adapter is not None:
        _session.use_adapter(adapter)
    return _session


def init_playtogether_session(session) -> None:
    """由装配入口注入已接好依赖的会话实例。"""
    global _session
    _session = session
    desktop_yield.bind_session(session)


def current_playtogether_session():
    """取已装配的会话；未装配返回 None，不创建实例。"""
    return _session


def get_playtogether_host():
    """取宿主单例；未装配时为 None。"""
    return _host


def set_playtogether_host(host) -> None:
    global _host
    _host = host


def reset_playtogether_session() -> None:
    """注销会话与宿主单例；会话结束与测试清理用。"""
    global _session, _host
    _session = None
    _host = None
    desktop_yield.bind_session(None)


TOOL_CTX.register_provider("playtogether", current_playtogether_session)
