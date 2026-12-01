"""Minecraft 的提示文本：系统提示块、op 清单、事件分块标题与心愿文案。"""

# 注入位置紧跟人格段；逐轮不变，可被 prompt 缓存命中
_GUIDE = """[Minecraft]
- 所有操作都写在 script 里：聊天、攻击、移动、挖方块、放置方块等都在脚本内调 op
- 另外三个工具只做配套：state 看场面，script_status 看脚本进度，cancel 急停
- 脚本写法见下面的[脚本规范]，op 清单在后面
- 方块与物品名一律写游戏 id（sand、oak_log、crafting_table），主人说中文名时自己换成 id
- 坐标与环境不确定时，先写一小段只查不动的脚本，看到结果再写下一步
- 脚本在跑的时候想知道进度就调 script_status，不要重复下发同一个脚本
- 有 OP 权限时可以 await bot.command({text: '/seed'}) 执行服务器指令（白名单内），
  结果以服务器回执为准；带 @ 的选择器与 fill / kill 会被拒绝，别绕着试。状态里的 `commands`
  写明能不能用
- 家、矿洞入口、村庄这类固定地点值得记：写成一条事件记忆，下次直接去，不用重新找
- 血少、天快黑、背包快满、身边有怪、主人走远了，都主动说一句"""

# 脚本规范：模型写 script 前先读这一段，示例都按真实沙箱与返回值写
_SCRIPT_GUIDE = """[脚本规范]
script 收一段 JS，整段在沙箱里跑一次。可用的只有三样：bot、log()、sleep(毫秒)。

调用 op：
- await bot.<op名>(参数) 调任意 op，返回值就是 op 清单里 → 后面那个结构
- 内联调用会等这一步真正做完才返回；一整段脚本按顺序执行
- 任何一步失败都会抛异常并中断整段，所以关键步骤前先判断返回值
- 一步失败后整段停在原地，前面成功的步骤身体已经做过：失败回执会列出「已经做完的步骤」
  与「现在的状态」，接着这些往下写，不要把已完成的动作重跑一遍
- 想跳过个别失败继续做，自己用 try / catch 包住那一步，把原因 log() 出来
- 上一个 op 的结果可以直接喂给下一个：收坐标的 op 认 position，
  收方块名的 op 认 name / item / block

写法要求：
- 一次调用跑完整逻辑：循环、条件、中间结果都用 JS 自己算，别拆成多次 script
- 要知道做了什么就用 log() 记一行，成功与失败的回执都会带上最后几行
- 最后用 return 交回结果：字符串直接可读，对象会转成 JSON
- 整段默认 120 秒上限；长任务分段做，别写死循环
- 语法或运行时错误会给出错行号与那一行原文；op 名写错会提示改用下划线名字

示例一：找到并走过去挖三块木头，最后报数量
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
return `挖了 ${got} 块木头`;
```

示例二：血量低就先吃，再决定要不要回血
```js
const now = await bot.state({});
if (now.health < 12) {
  const ate = await bot.eat({});
  log(`吃了 ${ate.item}，饥饿 ${ate.food}`);
}
const back = await bot.state({});
return `血量 ${back.health}/20，背包 ${back.inventory.length} 种`;
```

示例三：把背包里的东西递给主人
```js
const who = 'KoiLull';
const bag = await bot.state({});
const bread = bag.inventory.find((it) => it.name === 'bread');
if (!bread) return '没有面包可以给';
const out = await bot.give_to_player({ name: who, item: 'bread', count: 2 });
return `给了 ${out.count} 个，自己还剩 ${out.remaining}`;
```

示例四：先收集材料再合成，缺什么说什么
```js
const plan = await bot.recipe({ item: 'wooden_pickaxe', count: 1 });
log(plan.headline);
const logs = await bot.collect({ block: 'oak_log', count: 4, maxDistance: 32 });
if (logs.count < 4) return `只采到 ${logs.count} 块木头，不够做镐子`;
const made = await bot.craft({ item: 'wooden_pickaxe', count: 1 });
return `做了 ${made.count} 把 ${made.item}`;
```

示例五：主人说「过来，我给你点吃的」——走过去、等东西出现、捡起来、吃、确认回血
```js
const who = 'KoiLull';
const now = await bot.state({});
const owner = now.players_online.find((p) => p.name === who);
if (!owner || !owner.position) return `看不到 ${who} 在哪，先跟他说一声`;
await bot.goto(owner.position);                     // 主人位置来自 state，goto 只收坐标
await bot.wait({ until: [{ type: 'drop', maxDistance: 6 }], timeoutMs: 20000 });
const got = await bot.pickup({});
log(`捡到 ${got.items.map((i) => `${i.name}×${i.count}`).join('、')}`);
if (now.food >= 18) return '已经吃饱了，先收着';
await bot.eat({});
await bot.wait({ until: [{ path: 'health', op: 'gte', value: 16 }] });
const after = await bot.state({});
return `血量 ${now.health}→${after.health}`;
```

示例七：等几个条件中任意一个成立——被围住时等脱困，或者等到天亮
```js
const done = await bot.wait({
  until: [
    { type: 'clear', maxDistance: 8 },        // 8 格内没有敌对生物
    { type: 'daytime', value: true },         // 或者天亮了
  ],
  timeoutMs: 60000,
});
return `等到了：${done.met.join('、')}`;
```

示例七：绕着一片地方挖矿，中途背包满了就回去存
```js
let mined = 0;
let rounds = 0;
while (rounds < 6) {
  rounds += 1;
  const ore = await bot.find_block({ name: 'iron_ore', maxDistance: 24 });
  if (!ore.found) break;
  await bot.goto(ore.position);
  await bot.dig(ore.position);
  mined += 1;
  const bag = await bot.state({});
  if (bag.inventory.length > 32) {
    log('背包快满了，先回去放东西');
    break;
  }
}
return `这一趟挖了 ${mined} 个铁矿，背包 ${(await bot.state({})).inventory.length} 格在用`;
```"""


def catalog_text(catalog) -> str:
    """脚本里可调的 op 清单：参数带 ? 为可选，返回结构用 → 标出，script 自身不列。"""
    lines = []
    for op in catalog or []:
        name = str(op.get("name") or "").strip()
        if not name or name == "script":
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
    head = ("可用的 op（脚本里用 await bot.<名>(参数) 调用，带 ? 的参数可省略，"
            "→ 后面是返回结构）：")
    return "\n".join([head, *lines])


def guide_text(catalog=None) -> str:
    """本游戏的提示块：规则、脚本规范，再附上桥上报的 op 清单。"""
    ops = catalog_text(catalog)
    body = f"{_GUIDE}\n\n{_SCRIPT_GUIDE}"
    return f"{body}\n\n{ops}" if ops else body


# 每类输入在 user 段的分块标题与到达时的做法；不在表里的类型用通用标题
_EVENT_HINTS = {
    "chat": ("主人在说", "主人等着回应，先接话，动作可以稍后继续"),
    "chat overheard": ("旁边的人在聊", "旁人闲聊，用得上就留意，不必每句都接"),
    "hurt": ("你受伤了", "先看是谁打的、还危不危险；血少就躲开或吃东西回血"),
    "targeted": ("有东西盯上你了", "已经被盯上，先应对再继续手上的事"),
    "death": ("你死了", "东西可能掉了；重生后先确认位置与背包，再决定去哪捡回来"),
    "respawn": ("你重生了", "重新确认周围环境，按原计划继续或者重新定目标"),
    "inventory": ("背包变了", "对照手上的活看看材料够不够"),
    "advancement": ("达成进度", "顺口提一句就好"),
    "reaction": ("已经触发的本能反应", "身体已经自己处置过，每条收尾写了做了什么；判断要不要接着处理"),
    "hurt_source": ("谁打的你", "知道对手是谁后决定还手、躲开还是继续逃"),
    "daytime": ("天时变了", "天黑了就考虑找地方过夜，天亮了可以继续干活"),
    "player_near": ("主人过来了", "主人在身边，可以主动招呼一句或问问要做什么"),
    "owner_hurt": ("主人被打了", "主人有危险，立刻过去帮忙或先引开怪"),
    "bridge_error": ("游戏控制出故障了", "某项能力用不了，避开依赖它的做法，必要时跟主人说一声"),
    "totem_pop": ("刚才差点死掉", "图腾替你挡了一次，先脱离危险再说别的"),
    "whisper": ("主人私聊你", "私聊通常是急事，先回应主人"),
    "player_joined": ("有人进服了", "新来的人可能是主人，留意一下"),
    "player_left": ("有人离开了", "离开的是主人时，手上可以继续但要记着这件事"),
    "weather": ("天气变了", "下雨会浇灭火把、雷暴会刷怪，考虑要不要避一避"),
    "teleport": ("被传送了", "之前记的路与目标都作废，重新看清周围再定方向"),
    "durability": ("工具快坏了", "还有要挖的东西就先换个工具或做把新的"),
    "dusk": ("天要黑了", "手上这摊活收个尾，准备回庇护所"),
}


def event_hint(type_id: str) -> tuple[str, str]:
    """该类型在 user 段里的分块标题与应对方向；未登记的类型用通用标题。"""
    return _EVENT_HINTS.get(type_id, ("", ""))


# 自驱心愿的文案：心愿在计算期间只带 key 与参数，组装时用这张表换成句子
_WISH_TEXTS = {
    "escape": "先脱离环境危险：岩浆里浇灭、水里浮上去",
    "heal_near": "血不多了，{hostile} 就在附近：先跑开拉开距离，脱身了再吃东西喝药",
    "heal_quiet": "血不多了，找个背靠墙的地方站住，再吃东西、喝药",
    "feed": "肚子饿了，找点吃的，背包里有熟食就直接吃",
    "shelter_bed": "天黑了，找个空地放床睡一觉",
    "shelter_hide": "天黑了，先找地方躲好，或者挖个洞过夜",
    "workbench": "木头够了，合个工作台再合木镐",
    "wood_near": "附近有树，去砍几棵",
    "wood_far": "这一带看不到树，往远处走走找林子",
    "pickaxe": "做一把镐子，有了它才能挖石头和矿",
    "harvest": "把熟了的作物收了：{listed}",
    "plant": "把 {seed} 种到空着的耕地里",
    "farm": "找块土开垦成耕地，把种子种下去",
    "breed": "喂两只 {animal} 让它们繁殖（用 {food}）",
    "stash": "背包快满了（{slots} 格在用）：找个箱子把不常用的存进去，没有箱子就丢掉用不上的东西",
    "wander": "四处走走：附近转遍了就用 explore 朝没去过的方向走一段，顺手钓鱼、采花、看看有什么",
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