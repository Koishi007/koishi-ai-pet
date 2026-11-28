"""让位判定：会话期间哪些桌面机制不参与。

上层与桌面管线都经这里问「现在是不是在陪玩」，判定只有一处，
将来会话状态发生变化时不必改十处调用点。
"""

from pet.playtogether import get_game_session


def game_active() -> bool:
    """实时陪玩会话是否正在进行。"""
    return get_game_session().has_active_session()
