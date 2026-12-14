"""food 元工具：桌面觅食。"""

from pet.tools.context import TOOL_CTX
from pet.tools.output import HEADLINE_SCHEMA, ToolOutputDefinition


FOOD_OUTPUT = {
"type": "object",
"required": ["headline"],
"properties": {
    "headline": HEADLINE_SCHEMA,
    "data": {"type": "object", "x-role": "data",
             "description": "食物位置与相对宠物的偏移"},
},
}


def register(registry):
    """注册觅食工具（FOOD_ENABLED=True 时调用）。"""
    registry.register("food", "觅食：在桌面上生成食物，或查询食物状态与距离",
                  group="default", meta=True, side_effect=True)
    registry.add_method(
        tool_name="food",
        method_name="spawn",
        description=(
            "在肚子饿了的时候调用，在桌面随机位置生成食物，"
            "返回需要移动的水平距离 dx、方向 direction 和建议跳高 bounce_height；"
            "用 walk/drive 接近、bounce 原地跳起来吃，走到附近自动开吃；已有食物时不重复生成。"
        ),
        handler=_spawn,
        output=ToolOutputDefinition(schema=FOOD_OUTPUT),
        args={
            "food_type": {
                "type": "str",
                "required": False,
                "description": "想要的食物类型；不填则随机",
                "enum": ["蛋糕", "饭团", "苹果", "拉面", "鸡腿", "甜甜圈", "披萨", "草莓", "饺子", "寿司"],
            }
        },
    )
    registry.add_method(
        tool_name="food",
        method_name="status",
        description=(
            "查询当前食物状态：实时偏移 dx/dy/bounce_height、是否到达、剩余过期时间；"
            "无食物则确认是否需要生成。"
        ),
        handler=_status,
        output=ToolOutputDefinition(schema=FOOD_OUTPUT),
    )

def _spawn(food_type: str = None) -> dict:
    """food__spawn 工具实现（懒 import，避免注册表依赖行为层）。"""
    TOOL_CTX.play_action_frame("operate", 0)
    from pet.food.food import FOOD
    return FOOD.spawn(food_type)

def _status() -> dict:
    """food__status 工具实现。"""
    TOOL_CTX.play_action_frame("read", 0)
    from pet.food.food import FOOD
    return FOOD.status()
