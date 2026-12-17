"""钓鱼：fishing 动作掷骰判定收获，鱼篓表记录每日钓获。"""

import logging
import random
import sqlite3
import threading
import time
from datetime import date
from typing import Optional

from pet.action.outcome import register
from pet.db import get_conn, get_db_path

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
            get_basket().record(name, rarity)
            logger.info(f"[Fishing] 判定：钓到 {name}（{rarity}），特效 {self._effect}")
        return format_result(result)

    def effect(self) -> str | None:
        return self._effect


class FishBasket:
    """鱼篓记录表：一条收获一行，汇总时按鱼名计数。"""

    def __init__(self, db_path: Optional[str] = None):
        self._conn = get_conn(db_path or get_db_path(), timeout=5.0)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("""
                CREATE TABLE IF NOT EXISTS fish_basket (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    fish_name   TEXT NOT NULL,
                    rarity      TEXT NOT NULL,
                    caught_date TEXT NOT NULL,
                    caught_at   REAL NOT NULL
                )
            """)
            self._conn.commit()

    def record(self, fish_name: str, rarity: str,
               caught_date: Optional[str] = None) -> None:
        """记一条收获；写失败只记日志，不影响钓鱼本身。"""
        try:
            with self._lock:
                self._conn.execute(
                    "INSERT INTO fish_basket (fish_name, rarity, caught_date, caught_at)"
                    " VALUES (?, ?, ?, ?)",
                    (fish_name, rarity,
                     caught_date or date.today().isoformat(), time.time()))
                self._conn.commit()
        except sqlite3.Error as e:
            logger.warning(f"[FishBasket] record failed: {e}")

    def today_summary(self, today: Optional[str] = None) -> list[tuple[str, int]]:
        """今天钓到的鱼按鱼名计数，顺序为首次钓到的先后。"""
        try:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT fish_name, COUNT(*) FROM fish_basket"
                    " WHERE caught_date = ? GROUP BY fish_name"
                    " ORDER BY MIN(id)",
                    (today or date.today().isoformat(),)).fetchall()
            return [(name, count) for name, count in rows]
        except sqlite3.Error as e:
            logger.warning(f"[FishBasket] summary failed: {e}")
            return []

    def today_line(self, today: Optional[str] = None) -> str:
        """鱼篓状态行；今天没钓到时返回空串，调用方省略。"""
        summary = self.today_summary(today)
        if not summary:
            return ""
        items = "、".join(f"{name}×{count}" if count > 1 else name
                          for name, count in summary)
        return f"鱼篓里有：{items}（今天钓的）"


_basket: Optional[FishBasket] = None


def get_basket() -> FishBasket:
    """进程内单例，钓鱼记录与提示词注入共用。"""
    global _basket
    if _basket is None:
        _basket = FishBasket()
    return _basket


_fishing = _FishingOutcome()


register("fishing", _fishing.text, once=False, effect=_fishing.effect)
