"""让位判定：会话期间哪些桌面机制不参与。会话引用由装配入口注入。"""

_session = None


def bind_session(session) -> None:
    """装配入口注入会话实例。"""
    global _session
    _session = session


def session_active() -> bool:
    """一起玩会话是否正在进行。"""
    session = _session
    if session is None:
        return False
    return session.has_active_session()
