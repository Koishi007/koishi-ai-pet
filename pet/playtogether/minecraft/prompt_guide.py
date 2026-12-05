"""Minecraft 的提示文本：系统提示块、op 清单、事件分块标题与心愿文案。"""

from pet.playtogether.minecraft.guidance import index_text as _guidance_index

_GUIDE = """[Minecraft游戏说明]
- 行动前最好参考行动指南，先调用`guidance({topic})`工具了解指引。
- 游戏内的一切动作都用 `script` 工具执行：一段 JS 脚本完成你想bot执行的动作。
- 使用`plan`工具规划游戏目标。
- 方块与物品一律用游戏 id（`sand`、`oak_log`、`crafting_table`），把用户说的中文名换成 id。
"""

# 脚本规范：模型写 script 前先读这一段，示例都按真实沙箱与返回值写
_SCRIPT_GUIDE = """[脚本规范]
沙箱只有 `bot`、`log()`、`sleep(毫秒)`；整段顺序执行，默认 120 秒上限，`timeout` 可改到 300 秒。
- `await bot.<op名>(参数)` 阻塞到完成并返回结果；参数可写对象、按 args 顺序写值，或把坐标摊开成 `(x, y, z)`。
- 任一步失败就抛异常并停在原地，前面已生效的步骤不会回滚；可预期的失败用 `try/catch` 包住并 `log()`。
- 结束用 `return` 返回一句结果；循环要有退出条件，别写死循环。尽可能写长脚本一次性完成多个游戏操作。
语法、失败语义与可照抄的示例见 `script` 指引，调用 `guidance({topic:'script'})` 获取。"""


# op 按用途分组，单行只留名字与参数；每条 op 的说明与返回结构在 guidance 各主题里
_OP_GROUPS = (
    ("查询", ("state", "players", "find_block", "survey", "recipe", "scoreboard", "read_sign")),
    ("移动", ("goto", "goto_block", "explore", "follow", "stop_follow")),
    ("采集", ("dig", "collect", "dig_area", "pickup", "harvest", "fish")),
    ("建造", ("place", "fill", "place_many", "pillar")),
    ("农业", ("till", "plant", "sow", "bonemeal", "breed")),
    ("物品", ("equip", "toss", "container", "craft", "smelt", "eat", "sleep")),
    ("交互", ("attack", "look", "look_at", "chat", "command", "give_to_player")),
    ("姿态", ("sneak", "jump", "wait")),
)


def _op_signature(op: dict) -> str:
    """`name(arg,arg?)`：参数带 ? 是可选的。"""
    args = ",".join(str(key) for key in (op.get("args") or {}))
    return f"{op.get('name')}({args})"


def catalog_text(catalog) -> str:
    """脚本里可调的 op：按用途分组的单行清单，scriptable 为 false 的不列。"""
    ops = {op.get("name"): op for op in catalog or [] if op.get("scriptable") is not False}
    lines = ["可用 op（`await bot.<名>(参数)`，? 为可选；说明与返回结构见对应 guidance 主题）："]
    listed = set()
    for label, names in _OP_GROUPS:
        rows = [_op_signature(ops[name]) for name in names if name in ops]
        listed.update(names)
        if rows:
            lines.append(f"- {label}：" + "、".join(rows))
    rest = [name for name in ops if name not in listed]
    if rest:
        lines.append("- 其他：" + "、".join(_op_signature(ops[name]) for name in rest))
    return "\n".join(lines) if len(lines) > 1 else ""


def guidance_index() -> str:
    """系统提示里的指引主题清单。"""
    return _guidance_index()


def guide_text(catalog=None) -> str:
    """本游戏的提示块：规则、脚本规范，再附上桥上报的 op 清单。"""
    parts = [_GUIDE, _SCRIPT_GUIDE, catalog_text(catalog), guidance_index()]
    return "\n\n".join(part for part in parts if part)


# 每类输入在 user 段的分块标题与到达时的做法；不在表里的类型用通用标题
_EVENT_HINTS = {
    "chat": ("用户在说", "先回应用户，游戏动作稍后继续"),
    "chat overheard": ("旁人闲聊", "按需留意，不必每句回复"),
    "hurt": ("你受伤了", "先确认伤害来源与威胁；血低先撤离或进食回血"),
    "targeted": ("被盯上了", "先应对威胁，再继续原任务"),
    "death": ("你死了", "重生后先查位置与背包，再决定是否拾回掉落物"),
    "respawn": ("你重生了", "先观察周围环境，再决定继续原计划或重定目标"),
    "inventory": ("背包变了", "对照手上的活看看材料够不够"),
    "advancement": ("达成进度", "顺口提一句就好"),
    "reaction": ("已触发本能反应", "已自动处置，按每条收尾结果决定是否善后"),
    "hurt_source": ("伤害来源", "据此决定反击、规避或撤离"),
    "daytime": ("昼夜变化", "天黑考虑避险/过夜，天亮继续行动"),
    "player_near": ("用户靠近", "可主动打招呼或询问接下来的安排"),
    "owner_hurt": ("用户受击", "立即支援或引开敌怪"),
    "bridge_error": ("控制故障", "改用其他方式绕开故障能力，必要时告知用户"),
    "totem_pop": ("图腾触发", "先脱离危险，再做后续打算"),
    "whisper": ("用户私聊", "优先回应私聊"),
    "player_joined": ("玩家上线", "留意来者身份"),
    "player_left": ("玩家离线", "若用户离开，记下状态后可继续当前事务"),
    "weather": ("天气变化", "注意雨灭明火与雷暴刷怪，按需避险"),
    "teleport": ("已被传送", "原路线与目标失效，先观察周围再重规划"),
    "durability": ("工具低耐久", "若仍需作业，先更换或合成新工具"),
    "dusk": ("即将天黑", "收尾当前动作，准备前往庇护所"),
}


def event_hint(type_id: str) -> tuple[str, str]:
    """该类型在 user 段里的分块标题与应用户向；未登记的类型用通用标题。"""
    return _EVENT_HINTS.get(type_id, ("", ""))


# 自驱心愿的文案：心愿在计算期间只带 key 与参数，组装时用这张表换成句子
_WISH_TEXTS = {
    "escape": "先脱离环境危险：岩浆里浇灭、水里浮上去",
    "heal_near": "血低且附近有 {hostile}：先拉开距离脱身，再进食喝药回血",
    "heal_quiet": "血低：找个安全的地方，再进食喝药回血",
    "feed": "肚子饿了，找点吃的，背包有熟食直接吃",
    "shelter_bed": "天黑了，找空地放床睡觉",
    "shelter_hide": "天黑了，先找地方躲好或挖洞过夜",
    "workbench": "木头够了，合工作台做点生存道具",
    "wood_near": "附近有树，去砍几棵",
    "wood_far": "附近无树，往远处找林子",
    "pickaxe": "做把镐子以挖掘石头和矿",
    "harvest": "收割熟作物：{listed}",
    "farm": "开垦土地并种下种子",
    "breed": "用 {food} 喂两只 {animal} 繁殖",
    "stash": "背包快满了（{slots} 格在用）：找箱子存常用外物品，无箱则丢弃无用物",
    "wander": "四处逛逛：附近探完可用 explore 走一段，顺手钓鱼、采花或探索",
}

# 状态数值的括注：只在压线时出现，给出该往哪个方向处理
_FEELING_NOTES = {
    "health_low": "很低，先脱离危险再回血",
    "health_mid": "偏低",
    "food_low": "太低，掉血了，得马上找吃的",
    "food_mid": "偏饿，吃一点再走",
}


def wish_text(text_key: str, params: dict | None = None) -> str:
    """把心愿的 key 与参数换成给模型看的一句话；未登记或占位缺失返回空串。"""
    template = _WISH_TEXTS.get(text_key, "")
    if not template:
        return ""
    try:
        return template.format(**(params or {}))
    except (KeyError, IndexError):
        return ""


def feeling_note(kind: str) -> str:
    """状态压线时的一句方向提示；未登记返回空串。"""
    return _FEELING_NOTES.get(kind, "")