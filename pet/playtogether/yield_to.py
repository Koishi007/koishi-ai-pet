"""让位判定：会话期间哪些桌面机制不参与。

判定只有一处，桌面管线与上层都问这里。会话引用由装配入口注入，
本模块不 import 会话内核：`pet.brain.base` 在模块级依赖本模块，
而会话内核要经 `pet.brain` 才能加载，顶层 import 会成环。
"""

_session = None


def bind_session(session) -> None:
    """装配入口注入会话实例。"""
    global _session
    _session = session


def game_active() -> bool:
    """实时陪玩会话是否正在进行。"""
    session = _session
    if session is None:
        return False
    return session.has_active_session()
