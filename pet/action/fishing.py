"""钓鱼判定：fishing 动作掷一次骰子，决定收获、文案与特效名。"""

import logging
import random

from pet.action.outcome import register

logger = logging.getLogger(__name__)

# 单次钓鱼的命中概率
CATCH_RATE = 0.60

# 稀有度权重：命中后按此比例抽稀有度
_RARITY_WEIGHTS: dict[str, int] = {"common": 70, "rare": 25, "legendary": 5}

# 稀有度 → (前置形容, 后置补语)
_RARITY_WORDING: dict[str, tuple[str, str]] = {
    "common":    ("",       "，没什么特别的"),
    "rare":      ("少见的", "！"),
    "legendary": ("罕见的", "！这是一个值得记住的时刻！"),
}

# 30 种鱼：15 常见 / 10 稀少 / 5 罕见
FISH_TABLE: dict[str, tuple[str, ...]] = {
    "common": (
        "鲫鱼", "鲤鱼", "草鱼", "鲢鱼", "鳙鱼",
        "青鱼", "鲶鱼", "鳊鱼", "白条", "麦穗鱼",
        "泥鳅", "黄颡鱼", "鳑鲏", "罗非鱼", "鲮鱼",
    ),
    "rare": (
        "鲈鱼", "鳜鱼", "黑鱼", "鲳鱼", "黄花鱼",
        "带鱼", "鲷鱼", "鳗鱼", "河豚", "锦鲤",
    ),
    "legendary": (
        "金龙鱼", "巨骨舌鱼", "蓝鳍金枪鱼", "翻车鱼", "腔棘鱼",
    ),
}


def roll_catch() -> tuple[str, str] | None:
    """掷一次钓鱼结果：返回 (鱼名, 稀有度)；没钓到返回 None。"""
    if random.random() >= CATCH_RATE:
        return None
    rarities = list(FISH_TABLE)
    weights = [_RARITY_WEIGHTS[r] for r in rarities]
    rarity = random.choices(rarities, weights=weights, k=1)[0]
    return random.choice(FISH_TABLE[rarity]), rarity


def format_result(result: tuple[str, str] | None) -> str:
    """把判定结果翻译成注入用的一句话。"""
    if result is None:
        return "你守着鱼竿等了半天，什么也没钓上来"
    name, rarity = result
    prefix, suffix = _RARITY_WORDING[rarity]
    return f"你钓到了一条{prefix}{name}{suffix}"


class _FishingOutcome:
    """fishing 的动作产出：一次掷骰同时决定文案与特效，两者必须出自同一结果。"""

    def __init__(self):
        self._effect: str | None = None  # 命中时应播放的粒子特效名

    def text(self) -> str:
        result = roll_catch()
        self._effect = "fish" if result is not None else None
        if result is None:
            logger.info(f"[Fishing] 判定：未钓到（命中率 {CATCH_RATE:.0%}）")
        else:
            name, rarity = result
            logger.info(f"[Fishing] 判定：钓到 {name}（{rarity}），特效 {self._effect}")
        return format_result(result)

    def effect(self) -> str | None:
        return self._effect


_fishing = _FishingOutcome()


register("fishing", _fishing.text, once=False, effect=_fishing.effect)
