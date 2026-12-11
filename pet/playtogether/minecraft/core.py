"""Minecraft 适配器：观察字段、节奏与收场判定。本模块零 Qt，不描述界面。"""

import logging
import math
import threading

from pet.playtogether.adapter import PlaytogetherAdapter
from pet.playtogether.minecraft.emergencies import EmergencyBoard
from pet.playtogether.minecraft.login import auth_directory, has_cache
from pet.playtogether.minecraft.minecraft_prompt import (
    feeling_note, guide_text, turn_steps as _turn_steps)
from pet.playtogether.playtogether_prompts import block
from pet.playtogether.minecraft.tools import attach_tools as install_tools
from pet.playtogether.minecraft.tools import detach_tools as uninstall_tools

logger = logging.getLogger(__name__)

PLAYTOGETHER_ID = "minecraft"
PLAYTOGETHER_NAME = "Minecraft"

# 桥没给快照时场景行里写的标记
SNAPSHOT_UNAVAILABLE = "环境快照不可用"

# 连续观察失败多少次算状态不可读
OBSERVE_FAIL_LIMIT = 3

# 同类型急件在这个窗口内只开一轮，其余留到下一轮一起给。
# 桥按 1 秒窗口合并同类挨打，被围殴时仍会每秒一条；被盯上在同一只怪期间不发。
# 主人走近自带滞回与离场计时，这里再挡一道：离开又折返不至于连续开轮。
_URGENT_GAP_MS = {"hurt": 5000, "targeted": 10000, "player_near": 30000, "owner_hurt": 8000}

# 后台快照的轮询间隔与单次超时：推进定时器最短 2 秒，这里取同量级保证读数新鲜
SNAPSHOT_INTERVAL_S = 2.0
SNAPSHOT_TIMEOUT_S = 5.0


def _flatten(snap: dict) -> dict:
    """把环境快照还原成节奏判定用的平铺字段；没有数据时各字段为空。"""
    if not snap:
        return {}
    agent = snap.get("agent") or {}
    world = snap.get("world") or {}
    extras = snap.get("extras") or {}
    inventory_block = snap.get("inventory") or {}
    inventory = []
    for item in inventory_block.get("items") or []:
        for slot in item.get("slots") or []:
            inventory.append({"name": item.get("name"),
                              "count": item.get("count"), "slot": slot})
    hostiles = [
        {"name": entity.get("name"), "distance": entity.get("distance")}
        for entity in (snap.get("entities") or []) if entity.get("isHostile")
    ]
    held = inventory_block.get("held_item") or {}
    armor = inventory_block.get("armor") or {}
    return {
        "position": agent.get("position"),
        "health": agent.get("health"),
        "food": agent.get("food"),
        "inventory": inventory,
        "time": {
            "timeOfDay": (world.get("time") or {}).get("timeOfDay"),
            "daytime": (world.get("time") or {}).get("isDay"),
        },
        "danger": {
            "inLava": agent.get("isInLava"),
            "inWater": agent.get("isInWater"),
            "oxygen": agent.get("oxygenLevel"),
            "hostiles": hostiles,
            "nearest_hostile": hostiles[0] if hostiles else None,
            "hand": held.get("name"),
            "armor": [slot.get("name") for slot in armor.values()
                      if slot and slot.get("name")],
        },
        "effects": extras.get("effects"),
        "boss_bars": extras.get("boss_bars"),
        "chat": extras.get("chat"),
        "commands": extras.get("commands"),
        "entities": snap.get("entities") or [],
        "players_online": [entity for entity in snap.get("entities") or []
                           if entity.get("type") == "player"],
    }

class MinecraftAdapter(PlaytogetherAdapter):
    """Minecraft 的游戏语义；节奏参数读该游戏私有配置。"""

    playtogether_id = PLAYTOGETHER_ID
    tool_group = PLAYTOGETHER_ID

    def __init__(self):
        super().__init__()
        self._emergencies = EmergencyBoard()
        # 最近一次环境观测；写者是后台快照线程，读者是节奏判定
        self._snapshot_data: dict = {}
        self._snapshot_lock = threading.Lock()
        self._snapshot_thread: threading.Thread | None = None
        self._snapshot_stop: threading.Event | None = None

    def attach_tools(self, client) -> None:
        """会话开始：登记 script 与各配套入口。"""
        install_tools(client)

    def detach_tools(self) -> None:
        """会话结束：移除本局登记的方法。"""
        uninstall_tools()

    def connect(self, settings: dict, client) -> None:
        """注入配置与桥客户端，并开始后台取快照。"""
        super().connect(settings, client)
        self._snapshot_data = {}
        self._start_snapshot_loop()

    def disconnect(self) -> None:
        """停掉后台快照并释放客户端。"""
        self._stop_snapshot_loop()
        self._snapshot_data = {}
        super().disconnect()

    def observe(self) -> dict:
        """读桥的环境观测，返回 {headline, body, data}；data 是 env_snapshot 的八块。"""
        try:
            data = (self.client.call("env_snapshot", {"mode": "standard"})
                    if self.client is not None else {})
        except Exception as e:
            logger.warning(f"[minecraft] observe failed: {e}")
            raise
        agent = data.get("agent") or {}
        position = agent.get("position") or {}
        health = agent.get("health")
        food = agent.get("food")
        headline = "状态已读取"
        body_parts = []
        if position:
            headline = f"在 ({position.get('x')}, {position.get('y')}, {position.get('z')})"
            body_parts.append(
                f"坐标 {position.get('x')}, {position.get('y')}, {position.get('z')}")
        if health is not None:
            headline += f"，血量 {round(health)}/20"
            body_parts.append(f"血量 {round(health)}/20")
        if food is not None:
            body_parts.append(f"饥饿 {round(food)}/20")
        vehicle = agent.get("vehicle")
        if vehicle:
            body_parts.append(f"在 {vehicle.get('name') or '载具'} 上")
        return {
            "headline": headline,
            "body": "，".join(body_parts),
            "data": data,
        }

    def scene_text(self, observation: dict) -> str:
        """实时场面注入：环境快照的八块结构；桥没给快照时明确标出不可用。"""
        data = observation.get("data") or {}
        extras = data.get("extras") or {}
        lines = [f"场景：{PLAYTOGETHER_NAME}"]
        if data.get("agent"):
            lines.extend(_snapshot_lines(data))
            lines.extend(_terrain_lines(extras, include_wide=False))
        else:
            lines.append(SNAPSHOT_UNAVAILABLE)
        effects = extras.get("effects") or []
        if effects:
            names = "、".join(
                f"{e.get('name')}{'' if not e.get('amplifier') else '+' + str(e['amplifier'])}"
                for e in effects[:5])
            lines.append(f"药水效果：{names}")
        for bar in (extras.get("boss_bars") or [])[:2]:
            lines.append(f"Boss：{bar.get('title') or '未知'} {bar.get('value')}")
        return "\n".join(lines)

    def feeling_text(self, observation: dict) -> str:
        """数值压线时补一句方向；数值本身在环境快照的自身段。"""
        agent = (observation.get("data") or {}).get("agent") or {}
        parts = []
        health = agent.get("health")
        if health is not None:
            kind = ("health_low" if health <= 6
                    else "health_mid" if health <= 12 else "")
            note = feeling_note(kind)
            if note:
                parts.append(note)
        food = agent.get("food")
        if food is not None:
            kind = ("food_low" if food <= 6
                    else "food_mid" if food <= 12 else "")
            note = feeling_note(kind)
            if note:
                parts.append(note)
        if not parts:
            return ""
        return "你的状态：" + "，".join(parts)

    def system_prompt_insert(self) -> str:
        """本游戏的系统提示块：脚本入口、op 清单与游戏内约定的起点。"""
        catalog = getattr(self.client, "catalog", None) if self.client is not None else None
        return guide_text(catalog)

    def user_prompt(self, dialog: bool = False) -> dict:
        """生存危机块排在触发条目之前，行动步骤接在 user 段末尾。"""
        return {"notice": self._notice_text(), "steps": _turn_steps(dialog)}

    def rhythm(self) -> dict:
        """节奏、挂起与生存危机读的缓存快照；由后台线程刷新，本方法不碰网络。"""
        return self._snapshot()

    def _snapshot(self) -> dict:
        """最近一次环境观测还原成的平铺字段；还没读到返回空。"""
        with self._snapshot_lock:
            data = self._snapshot_data
        return _flatten(data)

    def _fetch_snapshot(self) -> None:
        """后台线程取一次环境观测写进缓存；失败时记空，让挂起说法如实反映。"""
        if self.client is None:
            return
        try:
            data = self.client.call("env_snapshot", {"mode": "standard"},
                                    timeout_s=SNAPSHOT_TIMEOUT_S) or {}
        except Exception as e:
            logger.warning(f"[minecraft] snapshot failed: {e}")
            data = {}
        with self._snapshot_lock:
            self._snapshot_data = data

    def _start_snapshot_loop(self) -> None:
        """按固定间隔后台取快照；重复调用只保留一个线程。"""
        if self._snapshot_thread is not None:
            return
        stop = threading.Event()
        self._snapshot_stop = stop

        def loop():
            while not stop.is_set():
                # 先等一个间隔再取，装配后的首个 tick 不会额外占一次桥调用
                if stop.wait(SNAPSHOT_INTERVAL_S):
                    break
                self._fetch_snapshot()

        self._snapshot_thread = threading.Thread(target=loop, daemon=True)
        self._snapshot_thread.start()

    def _stop_snapshot_loop(self) -> None:
        stop, self._snapshot_stop = self._snapshot_stop, None
        if stop is not None:
            stop.set()
        thread, self._snapshot_thread = self._snapshot_thread, None
        if thread is not None:
            thread.join(timeout=SNAPSHOT_TIMEOUT_S + 1)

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
        """距下次唤醒秒数；有事件待处理时压到最短档，桥上有动作在跑时按轮询间隔。"""
        if rhythm.get("event_pending"):
            return float(self.option("wake_s", 2.0))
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
        """没进世界或血空时不自驱。"""
        return bool(rhythm.get("position")) and (rhythm.get("health") or 0) > 0

    def sync(self, rhythm: dict, now: float) -> list[str]:
        """刷新生存危机表，返回已解除或已过期那些的正文。"""
        return self._emergencies.refresh(rhythm, now)

    def _notice_text(self) -> str:
        """生存危机块；没有危机返回空串。"""
        text = self._emergencies.text()
        if not text:
            return ""
        return block("紧急事项") + "\n" + text + "\n先处理紧急事项，再继续计划。"

    def self_start_prompt(self, rhythm: dict) -> str:
        """自驱轮的注入文本：按当前计划推进，没有计划就先定一份。"""
        return "\n".join([
            f"现在：{self._now_text(rhythm)}",
            "按当前计划推进；没有计划或计划已完成，先查 guidance({topic:'theme'}) 再定一份。",
        ])

    def _now_text(self, rhythm: dict) -> str:
        """自驱轮的现状摘要，只取决策需要的字段。"""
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
        """发言、靠近与受伤的去留：名单只决定叫不叫醒她，不影响玩家进出的上报。"""
        if kind in ("spawn", "disconnected"):
            # 进出世界与掉线是状态上报，能不能动由 hold_note 读状态判
            return None
        if kind not in ("minecraft_chat", "minecraft_whisper", "player_near", "owner_hurt"):
            return kind
        owners = self.option("owner_names", []) or []
        names = [str(n).strip().lower() for n in owners if str(n).strip()]
        if not names:
            return None
        speaker = str(payload.get("from") or "").strip().lower()
        if kind == "minecraft_chat":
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


def _terrain_lines(data: dict, include_wide: bool = True) -> list[str]:
    """农事与广域地带：快照里没有这两组汇总，单独按旧字段补。"""
    lines = []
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
    if not include_wide:
        return lines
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
    return lines


_MOVEMENT_NAMES = {
    "idle": "静止", "walking": "行走", "running": "跑动",
    "jumping": "跳跃", "falling": "下落", "swimming": "游泳", "climbing": "攀爬",
}
_THREAT_NAMES = {"high": "高威胁", "medium": "中威胁", "none": "无威胁"}
_DIMENSION_NAMES = {"overworld": "主世界", "nether": "下界", "the_end": "末地"}


def _worn_text(name: str, durability: dict | None) -> str:
    """物品名带剩余耐久；没有耐久的物品只给名字。"""
    if not durability:
        return name
    return f"{name} {durability.get('left')}/{durability.get('max')}"


def _snapshot_lines(snapshot: dict) -> list[str]:
    """环境快照的八块：自身、世界、实体、周边、背包、交互、导航、风险。"""
    lines = []
    agent = snapshot.get("agent") or {}
    parts = []
    position = agent.get("position") or {}
    if position:
        parts.append(f"坐标 ({position.get('x')}, {position.get('y')}, {position.get('z')})")
    if agent.get("yaw") is not None:
        parts.append(f"朝向 {agent['yaw']}°/{agent.get('pitch')}°")
    if agent.get("health") is not None:
        parts.append(f"血量 {round(agent['health'])}/20")
    if agent.get("food") is not None:
        parts.append(f"饥饿 {round(agent['food'])}/20")
    if agent.get("oxygenLevel") is not None:
        parts.append(f"氧气 {agent['oxygenLevel']}")
    level = (agent.get("experience") or {}).get("level")
    if level:
        parts.append(f"经验 {level} 级")
    if agent.get("movement_state"):
        parts.append(_MOVEMENT_NAMES.get(agent["movement_state"], agent["movement_state"]))
    if agent.get("ground_distance") is not None:
        parts.append(f"离地 {agent['ground_distance']} 格")
    if agent.get("vehicle"):
        vehicle = agent["vehicle"]
        parts.append(f"在 {vehicle.get('name') or '载具'} 上")
    if parts:
        lines.append("自身：" + "，".join(parts))

    world = snapshot.get("world") or {}
    parts = []
    dimension = world.get("dimension")
    if dimension:
        parts.append(_DIMENSION_NAMES.get(dimension, dimension))
    time = world.get("time") or {}
    if time.get("isDay") is not None:
        parts.append("白天" if time["isDay"] else "夜晚")
    weather = world.get("weather") or {}
    if weather.get("thunder"):
        parts.append("雷雨")
    elif weather.get("rain"):
        parts.append("下雨")
    if world.get("gameMode"):
        parts.append(world["gameMode"])
    if world.get("difficulty"):
        parts.append(world["difficulty"])
    if parts:
        lines.append("世界：" + "，".join(parts))

    entities = snapshot.get("entities") or []
    if entities:
        listed = []
        for entity in entities[:12]:
            name = entity.get("display_name") or entity.get("name")
            threat = _THREAT_NAMES.get(entity.get("threat_level"), "")
            tags = f" {threat}" if threat else ""
            if entity.get("targeting_me"):
                tags += "（盯着你）"
            listed.append(f"{name} {entity.get('distance')} 格{tags}")
        lines.append("附近实体：" + "；".join(listed))

    blocks = snapshot.get("blocks") or {}
    local = blocks.get("local") or {}
    rows = local.get("rows") or []
    if rows:
        lines.append(f"地形（@ 是你，北在上，一格一方块，半径 {local.get('radius')}）：")
        lines.extend(f"  {row}" for row in rows)
        if local.get("legend"):
            lines.append(f"  图例：{local['legend']}")
    parts = []
    cells = local.get("cells") or []
    ground = next((cell.get("surface") for cell in cells
                   if cell.get("offset") == [0, 0] and cell.get("surface")), None)
    if ground:
        parts.append(f"脚下 {ground}")
    nearby = blocks.get("nearby") or {}
    resources = nearby.get("resources") or {}
    names = []
    for key in ("logs", "ores"):
        for item in (resources.get(key) or [])[:2]:
            names.append(f"{item.get('name')} {item.get('distance')} 格")
    if names:
        parts.append("资源 " + "、".join(names))
    interactables = nearby.get("interactables") or []
    if interactables:
        parts.append("可交互 " + "、".join(
            item.get("name") for item in interactables[:3] if item.get("name")))
    if parts:
        lines.append("周边：" + "，".join(parts))

    village = (snapshot.get("extras") or {}).get("village") or {}
    center = village.get("center") or {}
    if center:
        spot = f"({center.get('x')}, {center.get('y')}, {center.get('z')})"
        if village.get("inside"):
            lines.append(f"村庄：当前正在村庄，中心 {spot}")
        elif village.get("distance") is not None:
            lines.append(f"村庄：{spot} 有村庄，距离 {village['distance']} 格")
        else:
            lines.append(f"村庄：{spot} 有村庄")

    inventory = snapshot.get("inventory") or {}
    parts = []
    held = inventory.get("held_item") or {}
    if held.get("name"):
        parts.append("主手 " + _worn_text(held["name"], held.get("durability")))
    armor = [_worn_text(slot["name"], slot.get("durability"))
             for slot in (inventory.get("armor") or {}).values()
             if slot and slot.get("name")]
    if armor:
        parts.append("护甲 " + "、".join(armor))
    if inventory.get("full"):
        parts.append("背包已满")
    elif inventory.get("total_empty_slots") is not None:
        parts.append(f"空槽 {inventory['total_empty_slots']}")
    flags = [label for key, label in (
        ("has_pickaxe", "有镐"), ("has_weapon", "有武器"),
        ("has_food", "有食物"), ("has_torch", "有火把")) if inventory.get(key)]
    if flags:
        parts.append("、".join(flags))
    if parts:
        lines.append("背包：" + "，".join(parts))

    interaction = snapshot.get("interaction") or {}
    parts = []
    looking = interaction.get("looking_at") or {}
    if looking.get("name"):
        kind = "方块" if looking.get("type") == "block" else "实体"
        parts.append(f"准星 {kind} {looking['name']}（{looking.get('distance')} 格）")
    if interaction.get("can_dig") is not None:
        parts.append("可挖掘" if interaction["can_dig"] else "不可挖掘")
    if interaction.get("current_window"):
        parts.append(f"界面 {interaction['current_window']}")
    if parts:
        lines.append("交互：" + "，".join(parts))

    navigation = snapshot.get("navigation") or {}
    parts = []
    path = navigation.get("path") or {}
    if path.get("remaining_nodes"):
        parts.append(f"路径 {path['remaining_nodes']} 节点")
    next_position = path.get("next_position") or {}
    if next_position:
        parts.append(f"下一步 ({next_position.get('x')}, {next_position.get('y')}, "
                     f"{next_position.get('z')})")
    if navigation.get("can_move_forward") is not None:
        parts.append("可前进" if navigation["can_move_forward"] else "前方阻塞")
    if parts:
        lines.append("导航：" + "，".join(parts))

    risk = snapshot.get("hazards") or {}
    hazards = risk.get("hazards") or []
    if hazards:
        listed = []
        for item in hazards[:4]:
            label = _HAZARD_NAMES.get(item.get("type"), item.get("type"))
            source = item.get("source") or ""
            distance = item.get("distance")
            tail = f" {distance} 格" if distance is not None else ""
            listed.append(f"{label}{' ' + str(source) if source else ''}{tail}")
        lines.append("风险：" + "；".join(listed))
    if risk.get("safe_to_move") is not None:
        lines.append("可安全移动：" + ("是" if risk["safe_to_move"] else "否"))
    return lines


_HAZARD_NAMES = {
    "lava": "岩浆", "fire": "火焰", "drowning": "溺水", "fall": "坠落",
    "hostile_nearby": "敌对生物", "low_health": "低血量",
    "starvation": "饥饿", "suffocation": "窒息", "damage": "伤害方块",
    "void": "虚空",
}
