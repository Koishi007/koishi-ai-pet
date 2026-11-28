"""会话内核：`Run`、`Hold`、单推进点 `pump()`。阶段 2 实现。"""


class GameSession:
    """实时陪玩会话，与会话同生命周期。阶段 2 实现 run / hold / pump。"""

    def has_active_session(self) -> bool:
        return False
