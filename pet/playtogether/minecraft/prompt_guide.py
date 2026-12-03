"""Minecraft 的提示文本：系统提示块、op 清单、事件分块标题与心愿文案。"""

# 注入位置紧跟人格段；逐轮不变，可被 prompt 缓存命中
_GUIDE = """[Minecraft]
- 游戏内操作均在 `script` 中调 op 完成；`script_result` 取最近一次提交的脚本的结果，失败原文在正文里，`cancel` 急停。脚本在途时再提交 `script` 会被拒，等它跑完直接调 `script_result`，它最多等 30 秒，超时先返回进度。想知道坐标、血量、背包、附近有什么，看每轮附带的场景描述，或写一小段 `await bot.state()` 的探测脚本。
- 方块与物品一律用游戏 id（如 `sand`、`oak_log`、`crafting_table`），将主人说的中文名自行转为 id。
- 坐标/环境不明时，先跑一小段只读探测脚本再决定下一步。
- 想看周围的地形、建筑、洞穴用 `view`，返回第一人称方块轮廓图，body 里有颜色与方块名的对照图例。
- 仅当状态 `commands` 可用时，可 `await bot.command({text: '/...'})` 执行白名单指令（带 `@` 选择器与 `fill`/`kill` 会被拒，勿绕试）。
- 家、矿洞入口、村庄等固定地点可记为 `event` 记忆；血低、天黑、满包、遇怪或主人走远时主动说一句。"""

# 脚本规范：模型写 script 前先读这一段，示例都按真实沙箱与返回值写
_SCRIPT_GUIDE = """[脚本规范]
沙箱仅提供 `bot`、`log()`、`sleep(ms)`；整段顺序执行，默认上限 120s（长任务分段，勿死循环）。
- `await bot.<op名>(参数)` 阻塞等待完成并返回 `→` 后的结构；将循环、判断与传参合并在单次 `script` 内完成。
- 任一步失败会抛异常并停在原地，前序步骤已在游戏里生效；失败回执会列出已完成步骤与当前状态，续写时勿重跑已完成动作。需容错的步骤用 `try/catch` 包裹并 `log()` 原因。
- 参数透传约定：坐标类 op 接 `position`，方块/物品类认 `name` / `item` / `block`。
- 调用写法都收：`bot.goto({x, y, z})`、`bot.goto(100, 64, -200)`、`bot.goto([100, 64, -200])`
  与 `bot.goto(state.position)` 等价；其余 op 也可按 op 清单里的参数顺序直接写值，
  如 `bot.equip('iron_sword')`、`bot.find_block('stone', 32)`。
- 用 `log()` 记关键进度，末尾用 `return` 返回结果（字符串或对象）。

示例一（找树并循环采集）：
```js
const tree = await bot.find_block({ name: 'oak_log', maxDistance: 32 });
if (!tree.found) return '附近没有树';
await bot.goto(tree.position);
let got = 0;
for (let i = 0; i < 3; i += 1) {
  const near = await bot.find_block({ name: 'oak_log', maxDistance: 8 });
  if (!near.found) break;
  await bot.dig(near.position);
  got += 1;
}
log(`采集完成: ${got}`);
return `挖了 ${got} 块木头`;
```

示例二（配方、收集与合成）：
```js
const plan = await bot.recipe({ item: 'wooden_pickaxe', count: 1 });
log(plan.headline);
const logs = await bot.collect({ block: 'oak_log', count: 4, maxDistance: 32 });
if (logs.count < 4) return `木头不足: ${logs.count}`;
const made = await bot.craft({ item: 'wooden_pickaxe', count: 1 });
return `合成 ${made.count} 把 ${made.item}`;
```

示例三（找玩家、等掉落、捡取并回血）：
```js
const now = await bot.state({});
const owner = now.players_online.find((p) => p.position); // 元素含 name, position
if (!owner) return '看不到主人位置';
await bot.goto(owner.position);
await bot.wait({ until: [{ type: 'drop', maxDistance: 6 }], timeoutMs: 20000 });
const got = await bot.pickup({});
log(`捡到 ${got.items.map((i) => `${i.name}×${i.count}`).join('、')}`);
if (now.food < 18) {
  await bot.eat({});
  await bot.wait({ until: [{ path: 'health', op: 'gte', value: 16 }] });
}
const after = await bot.state({});
return `血量 ${now.health}→${after.health}，背包 ${after.inventory.length} 格`;
```

示例四（多条件等待脱困）：
```js
const done = await bot.wait({
  until: [
    { type: 'clear', maxDistance: 8 },
    { type: 'daytime', value: true },
  ],
  timeoutMs: 60000,
});
return `等到了：${done.met.join('、')}`;
```"""


def catalog_text(catalog) -> str:
    """脚本里可调的 op 清单：参数带 ? 为可选，返回结构用 → 标出，scriptable 为 false 的不列。"""
    lines = []
    for op in catalog or []:
        name = str(op.get("name") or "").strip()
        if not name or op.get("scriptable") is False:
            continue
        args = ", ".join(f"{key}:{kind}" for key, kind in (op.get("args") or {}).items())
        returns = str(op.get("returns") or "").strip()
        desc = str(op.get("desc") or "").strip()
        head = f"- {name}({args})"
        if returns:
            head += f" → {returns}"
        lines.append(f"{head} {desc}".rstrip())
    if not lines:
        return ""
    head = "可用 op（await bot.<名>(参数)，? 为可选，→ 为返回结构）："
    return "\n".join([head, *lines])


def guide_text(catalog=None) -> str:
    """本游戏的提示块：规则、脚本规范，再附上桥上报的 op 清单。"""
    ops = catalog_text(catalog)
    body = f"{_GUIDE}\n\n{_SCRIPT_GUIDE}"
    return f"{body}\n\n{ops}" if ops else body


# 每类输入在 user 段的分块标题与到达时的做法；不在表里的类型用通用标题
_EVENT_HINTS = {
    "chat": ("主人在说", "先回应主人，游戏动作稍后继续"),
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
    "player_near": ("主人靠近", "可主动打招呼或询问接下来的安排"),
    "owner_hurt": ("主人受击", "立即支援或引开敌怪"),
    "bridge_error": ("控制故障", "改用其他方式绕开故障能力，必要时告知主人"),
    "totem_pop": ("图腾触发", "先脱离危险，再做后续打算"),
    "whisper": ("主人私聊", "优先回应私聊"),
    "player_joined": ("玩家上线", "留意来者是否为主人"),
    "player_left": ("玩家离线", "若为主人离开，记下状态后可继续当前事务"),
    "weather": ("天气变化", "注意雨灭明火与雷暴刷怪，按需避险"),
    "teleport": ("已被传送", "原路线与目标失效，先观察周围再重规划"),
    "durability": ("工具低耐久", "若仍需作业，先更换或合成新工具"),
    "dusk": ("即将天黑", "收尾当前动作，准备前往庇护所"),
}


def event_hint(type_id: str) -> tuple[str, str]:
    """该类型在 user 段里的分块标题与应对方向；未登记的类型用通用标题。"""
    return _EVENT_HINTS.get(type_id, ("", ""))


# 自驱心愿的文案：心愿在计算期间只带 key 与参数，组装时用这张表换成句子
_WISH_TEXTS = {
    "escape": "先脱离环境危险：岩浆里浇灭、水里浮上去",
    "heal_near": "血低且附近有 {hostile}：先拉开距离脱身，再进食喝药回血",
    "heal_quiet": "血低：先背靠掩体站稳，再进食喝药回血",
    "feed": "肚子饿了，找点吃的，背包有熟食直接吃",
    "shelter_bed": "天黑了，找空地放床睡觉",
    "shelter_hide": "天黑了，先找地方躲好或挖洞过夜",
    "workbench": "木头够了，合工作台再合木镐",
    "wood_near": "附近有树，去砍几棵",
    "wood_far": "附近无树，往远处找林子",
    "pickaxe": "做把镐子以挖掘石头和矿",
    "harvest": "收割熟作物：{listed}",
    "plant": "把 {seed} 种到空耕地里",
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