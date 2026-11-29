"""实时陪玩运行时。

会话对象经 `get_game_session()` 惰性创建。本模块不导入 `host` 与
`<game>/panel.py`：那两个子模块带 Qt，由 `pet/app.py` 装配处按需导入。
"""

from pet.playtogether import yield_to
from pet.playtogether.session import GameSession

_session = None
_host = None


def get_game_session():
    """取会话单例；首次调用时创建。"""
    global _session
    if _session is None:
        _session = GameSession()
        yield_to.bind_session(_session)
    return _session


def init_game_session(session) -> None:
    """由装配入口注入已接好依赖的会话实例。"""
    global _session
    _session = session
    yield_to.bind_session(session)


def get_game_host():
    """取宿主单例；未装配时为 None。"""
    return _host


def set_game_host(host) -> None:
    global _host
    _host = host


def reset_game_session() -> None:
    """注销会话与宿主单例；会话结束与测试清理用。"""
    global _session, _host
    _session = None
    _host = None
    yield_to.bind_session(None)
