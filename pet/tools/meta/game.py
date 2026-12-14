"""game 元工具：回合制小游戏。"""

from pet.tools.context import TOOL_CTX
from pet.tools.output import HEADLINE_SCHEMA, ToolOutputDefinition


GAME_OUTPUT = {
"type": "object",
"required": ["headline"],
"properties": {
    "headline": HEADLINE_SCHEMA,
    "hint": {"type": "string", "x-role": "hint",
                   "description": "下一步该传什么参数"},
    "ended": {"type": "boolean", "x-role": "data",
              "description": "本局是否结束"},
    "won": {"x-role": "data",
            "description": "胜负：true 获胜，false 失败，null 平局或未分胜负"},
    "data": {"type": "object", "x-role": "data",
             "description": "对局状态与游戏专属字段"},
},
}


def register(registry):
    """注册游戏元工具：回合制游戏，模型通过 game__play 连续调用游玩。"""
    registry.register("game", "游戏：玩回合制小游戏，如猜数字",
                  group="default", meta=True, side_effect=True, serial=True)
    registry.add_method(
        tool_name="game",
        method_name="list",
        description=(
            "列出当前可玩的游戏及规则。想玩游戏时先调用此方法了解可选游戏。"
        ),
        handler=_list,
        output=ToolOutputDefinition(schema=GAME_OUTPUT),
    )
    registry.add_method(
        tool_name="game",
        method_name="init",
        description=(
            "开始（或重新开始）一局游戏：传 game_name 创建新对局。"
            "所有游戏必须先调用 game__init 开启，再通过 game__play 推进；"
            "游戏结束（ended=True）或返回『未开始/已结束』后，需要再次调用 game__init 才能开新局。"
        ),
        handler=_init,
        dynamic_args=_init_args,
        args={
            "game_name": {
                "type": "str",
                "required": True,
                "description": "要初始化/重新初始化的游戏名",
            },
        },
        output=ToolOutputDefinition(schema=GAME_OUTPUT),
    )
    registry.add_method(
        tool_name="game",
        method_name="play",
        description=(
            "玩一回合游戏：需先调用 game__init 开启对局，再传 game_name 和该游戏需要的动作参数"
            "（参数因游戏而异，见 game_name 枚举及参数说明），返回本回合结果。"
            "游戏未结束（ended=False）前必须继续调用 game__play 推进游戏，不要提前输出最终答复；"
            "结束（ended=True）时会自动结算，也可以主动调 game__stop 结束不想玩的游戏。"
            "你可以在一次输出里连续调用多次 game__play，根据每次返回结果继续，直到某次返回 ended=True。"
        ),
        handler=_play,
        dynamic_args=_play_args,
        output=ToolOutputDefinition(schema=GAME_OUTPUT),
    )
    registry.add_method(
        tool_name="game",
        method_name="stop",
        description=(
            "主动结束某个进行中的游戏。游戏自然结束后无需调用。"
        ),
        handler=_stop,
        args={
            "game_name": {
                "type": "str",
                "required": True,
                "description": "要结束的游戏名",
            },
        },
        output=ToolOutputDefinition(schema=GAME_OUTPUT),
    )


def _list() -> dict:
    """game__list 工具实现。"""
    TOOL_CTX.play_action_frame("read", 0)
    game = TOOL_CTX.provider("game")
    if game is None:
        return {"error": "游戏管理不可用"}
    return game.list_games()

def _play(game_name: str, **params) -> dict:
    """game__play 工具实现。"""
    game = TOOL_CTX.provider("game")
    if game is None:
        return {"error": "游戏管理不可用"}
    return game.play(game_name, **params)

def _init(game_name: str) -> dict:
    """game__init 工具实现。"""
    TOOL_CTX.play_action_frame("operate", 0)
    game = TOOL_CTX.provider("game")
    if game is None:
        return {"error": "游戏管理不可用"}
    return game.init(game_name)

def _stop(game_name: str) -> dict:
    """game__stop 工具实现。"""
    TOOL_CTX.play_action_frame("operate", 0)
    game = TOOL_CTX.provider("game")
    if game is None:
        return {"error": "游戏管理不可用"}
    return game.stop(game_name)


def _play_args() -> dict:
    """game__play 的动态参数 schema，由当前游戏决定。"""
    game = TOOL_CTX.provider("game")
    return game.play_args_schema() if game is not None else {}


def _init_args() -> dict:
    """game__init 的动态参数 schema，game_name 枚举为当前游戏名单。"""
    game = TOOL_CTX.provider("game")
    if game is None:
        return {}
    return {
        "game_name": {
            "type": "str",
            "required": True,
            "description": "要初始化/重新初始化的游戏名",
            "enum": game.names(),
        },
    }
