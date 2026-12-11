"""Minecraft 的提示文本：系统提示块、op 清单、事件分块标题与紧急事项文案。"""

from pet.playtogether.minecraft.guidance import index_text as _guidance_index

_GUIDE = """[Minecraft 游戏说明]
- 游戏内操作一律通过 `script` 工具执行，写一段 JS 脚本让 bot 按顺序完成动作。
- 方块和物品一律使用游戏 id，例如 `sand`、`oak_log`、`crafting_table`，把用户说的中文名换算成对应 id。
- 观察周围立体地形和建筑外观可用 `view` 工具；据点坐标、资源点等重要信息用 `memorize__write` 记下，需要回想时用 `recall` 工具查找。"""

# 脚本规范：模型写 script 前先读这一段，示例都按真实沙箱与返回值写
_SCRIPT_GUIDE = """[脚本规范]
沙箱只有 `bot`、`log()` 和 `sleep(毫秒)`；脚本顺序执行，默认上限 120 秒，`timeout` 最大可设 300 秒。
- `await bot.<op名>(参数)` 阻塞到完成并返回结果；参数可传对象、按签名顺序传值，或把坐标展开为 `(x, y, z)`。
- 任一步失败会抛异常并停在原地，前面已生效的步骤不回滚；可预期的失败用 `try/catch` 接住并写 `log()`。
- 结尾用 `return` 返回结果摘要，循环必须设退出条件。尽量在单段脚本内连贯完成多个关联操作，减少拆分调用。
脚本语法、失败语义和常用模板见 `script` 指引，调 `guidance({topic:'script'})` 查看。"""

# 每轮 user 段末尾的行动步骤：本游戏的动作都用 script 执行，节奏与工具用法写在这里
# 自驱轮：没人说话，先定方向再动手
_SELF_STEPS = """行动步骤：
1. 看清“当前状态”和“你需要关注的信息”，有危险先处理危险。
2. 确认是否有执行中的计划：有则按编号推进，用 `plan__update` 把做完的标为 `completed`、下一步标为 `in_progress`；没有或计划已完成，先查 `guidance({topic:'theme'})`，再按其中的推进线和可选事项用 `plan__create` 立新计划。
3. 不确定具体操作如何执行时，调 `guidance` 查询：不传 `topic` 列清单，传 `topic` 取正文。
4. 调 `script` 工具控制 bot 行动，并通过 `aside` 简短同步正在做的事。"""

# 对话轮：先接话，再回到手上的活
_DIALOG_STEPS = """行动步骤：
1. 看清“当前状态”和“你需要关注的信息”里用户说了什么，有突发危险先处理危险。
2. 用户的话会改变目标时，用 `plan__update` 调整当前计划，或先查 `guidance({topic:'theme'})` 再调 `plan__create` 换一份计划。
3. 不确定具体操作如何执行时，调 `guidance` 查询：不传 `topic` 列清单，传 `topic` 取正文。
4. 调 `script` 工具控制 bot 行动，并通过 `aside` 回应用户并同步动作。"""

_SCENE_STEPS = {"self": _SELF_STEPS, "dialog": _DIALOG_STEPS}


def turn_steps(dialog: bool = False) -> str:
    """按这一轮是对话还是自驱取步骤；玩家话语由类型登记表的 `from_owner` 判。"""
    return _SCENE_STEPS["dialog" if dialog else "self"]


# op 按用途分组，一项给名字、参数、回执字段、用途与一行示例；用法细节在 guidance 各主题里
_OP_GROUPS = (
    ("查询", ("state", "players", "find_blocks", "recipe", "scoreboard", "read_sign")),
    ("移动", ("goto", "goto_block", "explore", "follow", "stop_follow")),
    ("采集", ("dig", "collect", "dig_area", "pickup", "harvest", "fish")),
    ("建造", ("place", "fill", "place_many", "pillar")),
    ("农业", ("till", "plant", "sow", "bonemeal", "breed")),
    ("物品", ("equip", "toss", "container", "craft", "smelt", "enchant", "anvil", "smith",
              "eat", "sleep")),
    ("交互", ("attack", "use", "trades", "trade", "look", "look_at", "chat", "command",
              "give_to_player")),
    ("姿态", ("sneak", "jump", "wait")),
)


def _op_line(op: dict) -> str:
    """`name(签名) -> 回执结构：简短用途`，下一行是可直接照抄的调用示例。"""
    name = op.get("name")
    sig = str(op.get("signature") or "")
    ret = str(op.get("ret") or "")
    brief = str(op.get("brief") or "").strip()
    example = str(op.get("example") or "").strip()
    line = f"{name}({sig})"
    if ret:
        line += f" -> {ret}"
    if brief:
        line += f"：{brief}"
    if example:
        line += f"\n    - 示例：{example}"
    return line


def catalog_text(catalog) -> str:
    """脚本里可调的 op：按用途分组，一项给签名、回执、用途与示例；scriptable 为 false 的不列。"""
    ops = {op.get("name"): op for op in catalog or [] if op.get("scriptable") is not False}
    lines = ["可用 op：`await bot.<名>(参数)`。",
             "签名读法：只写名字的是数字，`str`、`bool`、`obj`、`arr` 为其他类型，"
             "末尾 `?` 表示可选，同类参数合并写成 `str:name,item`；"
             "参数超过三个的 op 用对象传，位置顺序不可靠；"
             "`->` 后为完整回执结构，`{}` 与 `[]` 里是字段和元素形态；"
             "`示例：` 是可直接照抄的调用写法，把 x、y、z 与 x1..z2 换成实际数值。",
             "超时：任何 op 都能带 `timeoutMs`（毫秒，1～600000）覆盖默认时限。"]
    listed = set()
    for label, names in _OP_GROUPS:
        rows = [_op_line(ops[name]) for name in names if name in ops]
        listed.update(names)
        if rows:
            lines.append(f"- {label}：")
            lines.extend(f"  - {row}" for row in rows)
    rest = [name for name in ops if name not in listed]
    if rest:
        lines.append("- 其他：")
        lines.extend(f"  - {_op_line(ops[name])}" for name in rest)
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
    "minecraft_chat": ("用户在说", "先回应用户，再继续游戏动作"),
    "chat overheard": ("旁人闲聊", "按需留意，不必每句回复"),
    "hurt": ("你受伤了", "先确认伤害来源和威胁，血低先撤离或进食回血"),
    "targeted": ("被盯上了", "先应对威胁，再继续原任务"),
    "death": ("你死了", "重生后先看位置和背包，再决定是否回去捡掉落物"),
    "respawn": ("你重生了", "先观察周围环境，再决定继续原计划或重定目标"),
    "inventory": ("背包变了", "对照当前任务核对材料是否足够"),
    "advancement": ("达成进度", "顺口提一句就好"),
    "reaction": ("已触发本能反应", "身体已自动处置，按每条收尾结果决定是否善后"),
    "hurt_source": ("伤害来源", "据此决定反击、规避或撤离"),
    "daytime": ("昼夜变化", "天黑留意避险或过夜，天亮继续外勤"),
    "player_near": ("用户靠近", "可主动打招呼或询问接下来的安排"),
    "owner_hurt": ("用户受击", "立即支援或引开敌怪"),
    "bridge_error": ("控制故障", "改用其他方式绕开故障能力，必要时告知用户"),
    "totem_pop": ("图腾触发", "先脱离危险，再做后续打算"),
    "minecraft_whisper": ("用户私聊", "优先回应私聊"),
    "player_joined": ("玩家上线", "留意来者身份"),
    "player_left": ("玩家离线", "若用户离开，记下当前状态后继续手中事务"),
    "weather": ("天气变化", "注意雨灭明火和雷暴刷怪，按需避险"),
    "teleport": ("已被传送", "原路线和目标失效，先观察周围再重规划"),
    "durability": ("工具或护甲低耐久", "先换备用件；护甲见底就换新的，工具见底先换再作业"),
    "dusk": ("即将天黑", "收尾手头动作，准备回据点或过夜"),
}


def event_hint(type_id: str) -> tuple[str, str]:
    """该类型在 user 段里的分块标题与应用户向；未登记的类型用通用标题。"""
    return _EVENT_HINTS.get(type_id, ("", ""))


# 紧急事项的文案：事项在计算期间只带 key 与参数，组装时用这张表换成句子
_EMERGENCY_TEXTS = {
    "escape": "先脱离环境危险：岩浆里浇水灭火，水里先浮上去",
    "heal_near": "血低且附近有 {hostile}：先拉开距离脱身，再喝药，"
                 "或把饱食度吃到 18 以上等自然回血",
    "heal_quiet": "血低：先找安全位置，再喝药，或把饱食度吃到 18 以上等自然回血",
    "feed": "肚子饿了，找点吃的；背包有熟食可直接吃，吃到饱食度 18 以上才会回血",
}

# 状态数值的括注：只在压线时出现，给出该往哪个方向处理
_FEELING_NOTES = {
    "health_low": "很低，先脱离危险再回血",
    "health_mid": "偏低",
    "food_low": "太低，正在掉血，立刻找吃的",
    "food_mid": "偏饿，吃点东西再走",
}


def emergency_text(text_key: str, params: dict | None = None) -> str:
    """把紧急事项的 key 与参数换成给模型看的一句话；未登记或占位缺失返回空串。"""
    template = _EMERGENCY_TEXTS.get(text_key, "")
    if not template:
        return ""
    try:
        return template.format(**(params or {}))
    except (KeyError, IndexError):
        return ""


def feeling_note(kind: str) -> str:
    """状态压线时的一句方向提示；未登记返回空串。"""
    return _FEELING_NOTES.get(kind, "")