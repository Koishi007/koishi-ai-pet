"""内置元工具：随桌宠出厂、始终可用，不走插件加载器。"""

from pet.config import config
from pet.tools.meta import food, game, recall, terminal, tool_search


def register_all(registry) -> None:
    """按配置开关注册全部元工具。"""
    tool_search.register(registry)
    if config.FOOD_ENABLED:
        food.register(registry)
    game.register(registry)
    recall.register(registry)
    if config.TERMINAL_ENABLED:
        terminal.register(registry)
