"""Minecraft 适配器：观察字段、节奏与收场判定。本模块零 Qt，不描述界面。"""

import logging
import math

from pet.playtogether.adapter import PlaytogetherAdapter
from pet.playtogether.minecraft.login import auth_directory, has_cache
from pet.playtogether.minecraft.prompt_guide import feeling_note, guide_text, wish_text
from pet.playtogether.minecraft.tools import attach_tools as install_tools
from pet.playtogether.minecraft.tools import detach_tools as uninstall_tools

logger = logging.getLogger(__name__)

PLAYTOGETHER_ID = "minecraft"
PLAYTOGETHER_NAME = "Minecraft"

# 连续观察失败多少次算状态不可读
OBSERVE_FAIL_LIMIT = 3

# 同类型急件在这个窗口内只开一轮，其余留到下一轮一起给。
# 桥按 1 秒窗口合并同类挨打，被围殴时仍会每秒一条；被盯上在同一只怪期间不发。
# 主人走近自带滞回与离场计时，这里再挡一道：离开又折返不至于连续开轮。
_URGENT_GAP_MS = {"hurt": 5000, "targeted": 10000, "player_near": 30000, "owner_hurt": 8000}

# 方位：以「东/南/西/北」八向给，模型比原始坐标更容易直接用
_COMPASS = ("东", "东南", "南", "西南", "西", "西北", "北", "东北")

# 自驱判断用的方块名：原木、床
_LOG_NAMES = ("oak_log", "birch_log", "spruce_log", "jungle_log",
              "acacia_log", "dark_oak_log", "mangrove_log", "cherry_log")
_PICKAXE_NAMES = ("wooden_pickaxe", "stone_pickaxe", "iron_pickaxe",
                  "golden_pickaxe", "diamond_pickaxe", "netherite_pickaxe")
# 能种下去的东西：种子与块茎作物
_SEED_NAMES = ("wheat_seeds", "beetroot_seeds", "melon_seeds", "pumpkin_seeds",
               "carrot", "potato")
# 动物的繁殖食物，与桥侧 breed op 的默认一致
_ANIMAL_FOOD = {"cow": "wheat", "sheep": "wheat", "chicken": "wheat_seeds",
                "rabbit": "carrot", "horse": "golden_apple",
                "donkey": "golden_apple", "llama": "wheat"}
_BED_NAMES = tuple(f"{color}_bed" for color in (
    "white", "orange", "magenta", "light_blue", "yellow", "lime", "pink", "gray",
    "light_gray", "cyan", "purple", "blue", "brown", "green", "red", "black"))

# 背包共 36 格（主背包加快捷栏），用到 32 格算接近满，腾回 28 格算整理完
_INVENTORY_FULL_AT = 32
_INVENTORY_CLEAR_AT = 28


def _bearing(origin: dict, target: dict) -> str:
    """目标相对原点的方位与高差；缺坐标时返回空串。"""
    if not isinstance(origin, dict) or not isinstance(target, dict):
        return ""
    start = target.get("position") or {}
    dx = start.get("x")
    dz = start.get("z")
    if origin.get("x") is None or dx is None or dz is None:
        return ""
    east = dx - origin["x"]
    south = dz - origin["z"]
    if abs(east) < 1 and abs(south) < 1:
        return "原地"
    # 屏幕坐标 z 向下为南，方位角按顺时针从东起算
    angle = (math.degrees(math.atan2(south, east)) + 360) % 360
    label = _COMPASS[int((angle + 22.5) // 45) % 8]
    parts = [label]
    dy = start.get("y")
    if dy is not None and origin.get("y") is not None:
        delta = round(dy - origin["y"])
        if delta >= 2:
            parts.append("上方")
        elif delta <= -2:
            parts.append("下方")
    return "".join(parts)


class MinecraftAdapter(PlaytogetherAdapter):
    """Minecraft 的游戏语义；节奏参数读该游戏私有配置。"""

    playtogether_id = PLAYTOGETHER_ID
    tool_group = PLAYTOGETHER_ID

    def attach_tools(self, client) -> None:
        """会话开始：登记 script 与三个配套入口。"""
        install_tools(client)

    def detach_tools(self) -> None:
        """会话结束：移除本局登记的方法。"""
        uninstall_tools()

    def observe(self) -> dict:
        """读桥的状态缓存，返回 {headline, body, data}。"""
        try:
            data = self.client.call("state", {}) if self.client is not None else {}
        except Exception as e:
            logger.warning(f"[minecraft] observe failed: {e}")
            raise
        position = data.get("position") or {}
        health = data.get("health")
        food = data.get("food")
        headline = data.get("headline") or "状态已读取"
        body_parts = []
        if position:
            body_parts.append(
                f"坐标 {position.get('x')}, {position.get('y')}, {position.get('z')}")
        if health is not None:
            body_parts.append(f"血量 {round(health)}/20")
        if food is not None:
            body_parts.append(f"饥饿 {round(food)}/20")
        task = data.get("task")
        if task:
            body_parts.append(f"正在 {task.get('op')}（{task.get('state')}）")
        return {
            "headline": headline,
            "body": "，".join(body_parts),
            "data": data,
        }

    def scene_text(self, observation: dict) -> str:
        """实时场面注入：关键数值拼成一段文本，供 user 段使用。"""
        data = observation.get("data") or {}
        lines = [f"场景：{PLAYTOGETHER_NAME}"]
        position = data.get("position") or {}
        if position:
            lines.append(
                f"坐标 ({position.get('x')}, {position.get('y')}, {position.get('z')})")
        if data.get("health") is not None:
            lines.append(f"血量 {round(data['health'])}/20")
        if data.get("food") is not None:
            lines.append(f"饥饿 {round(data['food'])}/20")
        time = data.get("time")
        if time:
            lines.append("白天" if time.get("daytime") else "夜晚")
        experience = data.get("experience")
        if experience and experience.get("level"):
            lines.append(f"经验等级 {experience['level']}")
        effects = data.get("effects") or []
        if effects:
            names = "、".join(
                f"{e.get('name')}{'' if not e.get('amplifier') else '+' + str(e['amplifier'])}"
                for e in effects[:5])
            lines.append(f"状态：{names}")
        bars = data.get("boss_bars") or []
        for bar in bars[:2]:
            lines.append(f"Boss：{bar.get('title') or '未知'} {bar.get('value')}")
        danger = data.get("danger") or {}
        if danger.get("inLava"):
            lines.append("脚下是岩浆")
        elif danger.get("inWater"):
            lines.append(f"在水里，氧气 {danger.get('oxygen')}")
        nearest = danger.get("nearest_hostile") or {}
        if nearest.get("name"):
            lines.append(f"最近的敌对生物：{nearest['name']}（{nearest.get('distance')} 格）")
        if danger.get("armor") or danger.get("hand"):
            gear = "、".join(filter(None, [danger.get("hand")] + (danger.get("armor") or [])))
            lines.append(f"身上的装备：{gear}")
        farm = data.get("farm") or {}
        mature = farm.get("mature") or []
        if mature:
            listed = "、".join(f"{item.get('name')}×{item.get('count')}" for item in mature)
            lines.append(f"成熟作物：{listed}")
        if farm.get("empty_farmland"):
            lines.append(f"空耕地 {farm['empty_farmland']} 块")
        animals = farm.get("animals") or []
        if animals:
            listed = "、".join(f"{item.get('name')}×{item.get('count')}" for item in animals)
            lines.append(f"附近动物：{listed}")
        wide = data.get("wide") or {}
        top = [item.get("name") for item in (wide.get("top") or [])[:3] if item.get("name")]
        if top:
            extras = []
            if wide.get("trees"):
                extras.append(f"树 {wide['trees']} 处")
            if wide.get("water"):
                extras.append("有水")
            if wide.get("lava"):
                extras.append("有岩浆")
            if wide.get("ores"):
                extras.append("有矿")
            suffix = f"（{'，'.join(extras)}）" if extras else ""
            lines.append(f"周围地带：{'、'.join(top)}{suffix}")
        task = data.get("task")
        if task:
            lines.append(f"正在 {task.get('op')}（{task.get('state')}）")
        else:
            lines.append("当前没有进行中的动作")
        entities = data.get("entities") or []
        if entities:
            names = "、".join(
                f"{e.get('name')}({_bearing(position, e)}({e.get('distance')}格))"
                for e in entities[:5])
            lines.append(f"附近：{names}")
        players = [p for p in (data.get("players_online") or []) if p.get("distance") is not None]
        if players:
            near = "、".join(
                f"{p['name']}({_bearing(position, p)}({p['distance']}格))"
                for p in players[:5])
            lines.append(f"服务器里的人：{near}")
        inventory = data.get("inventory") or []
        if inventory:
            items = "、".join(f"{i.get('name')}×{i.get('count')}" for i in inventory[:8])
            lines.append(f"背包：{items}")
        return "\n".join(lines)

    def feeling_text(self, observation: dict) -> str:
        """血量与饱食度连同该注意的方向：数值给准确值，括注只在压线时出现。"""
        data = observation.get("data") or {}
        parts = []
        health = data.get("health")
        if health is not None:
            kind = ("health_low" if health <= 6
                    else "health_mid" if health <= 12 else "")
            note = feeling_note(kind)
            parts.append(f"血量 {round(health)}/20" + (f"（{note}）" if note else ""))
        food = data.get("food")
        if food is not None:
            kind = ("food_low" if food <= 6
                    else "food_mid" if food <= 12 else "")
            note = feeling_note(kind)
            parts.append(f"饱食度 {round(food)}/20" + (f"（{note}）" if note else ""))
        if not parts:
            return ""
        return "你的状态：" + "，".join(parts)

    def prompt_guide(self) -> str:
        """本游戏的系统提示块：脚本入口、op 清单与游戏内约定的起点。"""
        catalog = getattr(self.client, "catalog", None) if self.client is not None else None
        return guide_text(catalog)

    def bridge_settings(self, settings: dict) -> dict:
        """交给桥的配置：节流窗口补默认值，正版登录补缓存目录。"""
        payload = dict(settings)
        payload.setdefault("event_merge_ms", 2000)
        payload.setdefault("event_urgent_ms", 1000)
        if payload.get("auth") == "microsoft":
            payload["profiles_folder"] = auth_directory()
        return payload

    def preflight(self, settings: dict) -> dict | None:
        """正版登录的前置检查：没填账号或没登录过都不能起。"""
        if settings.get("auth") != "microsoft":
            return None
        account = (settings.get("auth_account") or "").strip()
        if not account:
            return {"headline": "正版登录缺少账号名，在面板填「登录账号」后保存",
                    "data": {"code": "auth_required"}}
        if not has_cache(auth_directory()):
            return {"headline": f"还没有正版登录，在面板点「登录」完成 {account} 的授权",
                    "data": {"code": "auth_required"}}
        return None

    def next_delay(self, rhythm: dict) -> float:
        """距下次唤醒秒数；`task_done` 事件到达会把它压到最短档。"""
        if rhythm.get("event_pending"):
            return float(self.option("wake_s", 2.0))
        task = rhythm.get("task") or {}
        if task.get("state") == "running":
            return float(self.option("task_poll_s", 8.0))
        return float(self.option("idle_s", 20.0))

    def urgent_gap_ms(self, type_id: str) -> int:
        """挨打与被盯上两类高频急件错开重入，其余类型不设窗口。"""
        return _URGENT_GAP_MS.get(type_id, 0)

    def self_start_interval(self, rhythm: dict) -> float:
        """没人找她时的自驱间隔：白天 30 秒、夜晚 20 秒；关掉开关就是 0。"""
        if not self.option("self_start_enabled", True):
            return 0.0
        if (rhythm.get("time") or {}).get("daytime") is False:
            return float(self.option("self_start_night_interval_s", 20.0))
        return float(self.option("self_start_interval_s", 30.0))

    def self_start_max_interval(self) -> float:
        """连续自驱时间隔翻倍的封顶秒数，避免挂机时一直高频调用。"""
        return float(self.option("self_start_max_interval_s", 120.0))

    def self_start_ready(self, rhythm: dict) -> bool:
        """没进世界、血空、或者桥上有动作在跑时都不自驱：等 task_done 叫醒。"""
        if not rhythm.get("position") or not (rhythm.get("health") or 0) > 0:
            return False
        return (rhythm.get("task") or {}).get("state") != "running"

    def self_start_wishes(self, rhythm: dict) -> list[dict]:
        """按危险、需求、资源、兜底的顺序提议心愿；同一 key 由会话去重。

        文案键与参数放在 `text_key` / `params`，句子在注入时由 `wish_text()` 取。
        """
        inventory = self._inventory(rhythm)
        danger = rhythm.get("danger") or {}
        health = rhythm.get("health")
        food = rhythm.get("food")
        wishes = []
        if danger.get("inLava") or (danger.get("inWater")
                                    and (danger.get("oxygen") or 20) <= 6):
            wishes.append({"key": "escape", "kind": "survive",
                           "text_key": "escape", "params": {},
                           "priority": 0, "ttl_s": 120})
        if health is not None and health <= 8:
            close = [item for item in danger.get("hostiles") or []
                     if (item.get("distance") or 0) <= 8]
            if close:
                wishes.append({"key": "heal", "kind": "survive",
                               "text_key": "heal_near",
                               "params": {"hostile": close[0].get("name") or "怪物"},
                               "priority": 1, "ttl_s": 180})
            else:
                wishes.append({"key": "heal", "kind": "survive",
                               "text_key": "heal_quiet", "params": {},
                               "priority": 1, "ttl_s": 180})
        elif food is not None and food <= 8:
            wishes.append({"key": "feed", "kind": "survive",
                           "text_key": "feed", "params": {},
                           "priority": 2, "ttl_s": 240})
        if (rhythm.get("time") or {}).get("daytime") is False:
            wishes.append({"key": "shelter", "kind": "survive",
                           "text_key": ("shelter_bed"
                                        if any(inventory.get(name) for name in _BED_NAMES)
                                        else "shelter_hide"),
                           "params": {}, "priority": 3, "ttl_s": 900})
        wood = sum(inventory.get(name, 0) for name in _LOG_NAMES)
        if wood >= 4 and not inventory.get("crafting_table"):
            wishes.append({"key": "workbench", "kind": "build",
                           "text_key": "workbench", "params": {},
                           "priority": 6, "ttl_s": 900})
        wide = rhythm.get("wide") or {}
        if not wood:
            # 周围有没有树决定这句是「去砍」还是「先去找林子」
            wishes.append({"key": "wood", "kind": "collect",
                           "text_key": "wood_near" if wide.get("trees") else "wood_far",
                           "params": {}, "priority": 7, "ttl_s": 600})
        if not any(inventory.get(name) for name in _PICKAXE_NAMES):
            wishes.append({"key": "pickaxe", "kind": "build",
                           "text_key": "pickaxe", "params": {},
                           "priority": 8, "ttl_s": 900})
        farm = rhythm.get("farm") or {}
        mature = [item for item in farm.get("mature") or [] if int(item.get("count") or 0) > 0]
        if mature:
            listed = "、".join(f"{item['name']}×{item['count']}" for item in mature)
            wishes.append({"key": "harvest", "kind": "farm",
                           "text_key": "harvest", "params": {"listed": listed},
                           "priority": 4, "ttl_s": 600})
        seeds = [name for name in _SEED_NAMES if inventory.get(name)]
        empty = int(farm.get("empty_farmland") or 0)
        if seeds and empty > 0:
            wishes.append({"key": "plant", "kind": "farm",
                           "text_key": "plant", "params": {"seed": seeds[0]},
                           "priority": 5, "ttl_s": 600})
        elif seeds and not int(farm.get("farmland") or 0) \
                and any(name.endswith("_hoe") for name in inventory):
            wishes.append({"key": "farm", "kind": "farm",
                           "text_key": "farm", "params": {},
                           "priority": 9, "ttl_s": 900})
        pairs = [item for item in farm.get("animals") or [] if int(item.get("count") or 0) >= 2]
        if pairs:
            animal = pairs[0]["name"]
            animal_food = _ANIMAL_FOOD.get(animal, "wheat")
            if inventory.get(animal_food):
                wishes.append({"key": "breed", "kind": "farm",
                               "text_key": "breed",
                               "params": {"animal": animal, "food": animal_food},
                               "priority": 10, "ttl_s": 600})
        slots = len(rhythm.get("inventory") or [])
        if slots >= _INVENTORY_FULL_AT:
            wishes.append({"key": "stash", "kind": "idle",
                           "text_key": "stash", "params": {"slots": slots},
                           "priority": 11, "ttl_s": 600})
        wishes.append({"key": "wander", "kind": "idle",
                       "text_key": "wander", "params": {},
                       "priority": 12, "ttl_s": 300})
        wishes.sort(key=lambda item: item["priority"])
        return wishes

    def wish_text(self, item: dict) -> str:
        """把一条心愿的文案键与参数换成句子；未登记的键返回空串。"""
        return wish_text(str(item.get("text_key") or ""), item.get("params"))

    def wish_done(self, wish, rhythm: dict) -> bool:
        """按 key 判定这条心愿是不是已经达成。"""
        inventory = self._inventory(rhythm)
        danger = rhythm.get("danger") or {}
        farm = rhythm.get("farm") or {}
        key = getattr(wish, "key", "")
        if key == "escape":
            return not danger.get("inLava") and not (
                danger.get("inWater") and (danger.get("oxygen") or 20) <= 6)
        if key == "heal":
            return (rhythm.get("health") or 0) >= 14
        if key == "feed":
            return (rhythm.get("food") or 0) >= 14
        if key == "shelter":
            return (rhythm.get("time") or {}).get("daytime") is not False
        if key == "workbench":
            return bool(inventory.get("crafting_table"))
        if key == "wood":
            return sum(inventory.get(name, 0) for name in _LOG_NAMES) >= 8
        if key == "pickaxe":
            return any(inventory.get(name) for name in _PICKAXE_NAMES)
        if key == "harvest":
            return not any(int(item.get("count") or 0) > 0
                           for item in farm.get("mature") or [])
        if key == "plant":
            return int(farm.get("empty_farmland") or 0) == 0
        if key == "farm":
            return int(farm.get("farmland") or 0) > 0
        if key == "stash":
            return len(rhythm.get("inventory") or []) <= _INVENTORY_CLEAR_AT
        return False

    def self_start_prompt(self, rhythm: dict, wish) -> str:
        """把这一轮挑中的心愿写成注入文本；没有心愿就不开轮。"""
        if wish is None:
            return ""
        text = str(getattr(wish, "text", "") or "").strip()
        if not text:
            return ""
        return "\n".join([
            "这一轮的心愿：",
            f"现在：{self._now_text(rhythm)}",
            f"先做：{text}",
        ])

    def _inventory(self, rhythm: dict) -> dict:
        """背包按名字计数；自驱判定都读它。"""
        return {item.get("name"): int(item.get("count") or 0)
                for item in rhythm.get("inventory") or []}

    def _now_text(self, rhythm: dict) -> str:
        """自驱轮的现状摘要：只取影响「现在该做什么」的字段。"""
        parts = []
        time = rhythm.get("time") or {}
        if time:
            parts.append("白天" if time.get("daytime") else "夜晚")
        if rhythm.get("health") is not None:
            parts.append(f"血量 {round(rhythm['health'])}/20")
        if rhythm.get("food") is not None:
            parts.append(f"饥饿 {round(rhythm['food'])}/20")
        inventory = rhythm.get("inventory") or []
        if inventory:
            parts.append(f"背包 {len(inventory)} 种")
        danger = rhythm.get("danger") or {}
        nearest = danger.get("nearest_hostile") or {}
        if nearest.get("name"):
            parts.append(f"{nearest['name']} 在 {nearest.get('distance')} 格")
        nearby = rhythm.get("entities") or []
        if nearby:
            parts.append(f"附近 {len(nearby)} 个东西")
        players = [p for p in rhythm.get("players_online") or []
                   if p.get("distance") is not None]
        if players:
            parts.append("有人在旁边")
        return "，".join(parts) or "什么都不知道"

    def hear_filter(self, kind: str, payload: dict) -> str | None:
        """发言、靠近与受伤的去留：名单为空时全放行，非空时只认主人。"""
        if kind in ("spawn", "disconnected"):
            # 进出世界与掉线是状态上报，能不能动由 hold_note 读状态判
            return None
        if kind not in ("chat", "whisper", "player_near", "owner_hurt"):
            return kind
        owners = self.option("owner_names", []) or []
        names = [str(n).strip().lower() for n in owners if str(n).strip()]
        speaker = str(payload.get("from") or "").strip().lower()
        if not names:
            return kind
        if kind == "chat":
            if speaker in names or payload.get("addressed"):
                return kind
            return "chat overheard"
        return kind if speaker in names else None

    def hold_note(self, rhythm: dict | None) -> str:
        """按上报状态说现在为什么动不了；空串即能动。"""
        if rhythm is None:
            return "读不到游戏状态，等重连"
        if not rhythm.get("position"):
            return "还没进世界"
        health = rhythm.get("health")
        if health is not None and health <= 0:
            return "倒地不起，等重生"
        return ""

    def terminal(self, rhythm: dict) -> str | None:
        """返回非空即收场，字符串是原因。"""
        if rhythm.get("bridge_gone"):
            return "控制面消失"
        if rhythm.get("reconnect_exhausted"):
            return "与游戏断开"
        if int(rhythm.get("observe_failures") or 0) >= OBSERVE_FAIL_LIMIT:
            return "状态不可读"
        return None
