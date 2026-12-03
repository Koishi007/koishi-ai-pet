'use strict';

/** op 注册表：名称、参数、返回结构、超时与用途；实现是 ./ops/ 下继承 Op 的类。
 *  scriptable 为 false 的 op 不进脚本沙箱，也不进脚本 op 目录；缺省为 true。 */

// 返回结构的常用形状：脚本里按这些字段取值，不必猜
const POS = '{x,y,z}';
const R_POS = `{found, item, position:${POS}}`;
const R_ACT = `{item, count, position:${POS}}`;

const { requireBot } = require('./util');
const {
  StateOp, TaskOp, ScriptResultOp, PlayersOp, LookOp, LookAtOp, ScoreboardOp, ReadSignOp,
  FindBlockOp, SurveyOp, ChatOp, CommandOp, CancelOp,
  GotoOp, GotoBlockOp, ExploreOp, FollowOp, StopFollowOp,
  DigOp, PlaceOp, CollectOp, FillOp, PillarOp, PickupOp, EquipOp, TossOp, ContainerOp,
  CraftOp, SmeltOp, RecipeOp,
  TillOp, PlantOp, HarvestOp, BonemealOp, BreedOp,
  SleepOp, FishOp, EatOp, AttackOp, GiveToPlayerOp, SneakOp, JumpOp, WaitOp,
  ScriptOp, VoxelSnapshotOp,
} = require('./ops/index');

const OPS = {
  state: {
    op: StateOp, async: false, timeout: 5, args: {}, needsBot: false,
    desc: '状态快照：坐标、血量、饥饿、背包、附近实体、最近聊天',
    returns: '{position:{x,y,z}, health, food, inventory:[{name,count,slot}], '
      + 'entities:[{name,kind,distance,position}], players_online:[{name,ping,position,distance}], '
      + 'danger:{inLava,inWater,oxygen,hostiles,nearest_hostile,hand,armor}, '
      + 'farm:{farmland,empty_farmland,mature,animals}, '
      + 'wide:{top:[{name,count}],ores,trees,water,lava}, '
      + 'time:{timeOfDay,daytime}, effects:[{name,amplifier,duration}], '
      + 'boss_bars:[{title,value}], experience:{level,points}, '
      + 'commands:{enabled,allowed,reason}, task:{op,state,queued}|null}',
  },
  goto: {
    op: GotoOp, async: true, timeout: 10,
    args: { x: 'number', y: 'number', z: 'number', range: 'number?' },
    desc: '寻路到坐标，受理即返回，完成推 task_done',
    returns: "{position:{x,y,z}}",
  },
  dig: {
    op: DigOp, async: true, timeout: 10,
    args: { x: 'number', y: 'number', z: 'number' },
    desc: '挖掉指定坐标的方块，受理即返回',
    returns: "{item, position}",
  },
  place: {
    op: PlaceOp, async: true, timeout: 10,
    args: { x: 'number', y: 'number', z: 'number', item: 'string' },
    desc: '在指定坐标放置背包里的物品',
    returns: "{item, position}",
  },
  equip: {
    op: EquipOp, async: false, timeout: 8,
    args: { item: 'string' },
    desc: '把背包里的物品装备到手上',
    returns: "{item}",
  },
  attack: {
    op: AttackOp, async: true, timeout: 10,
    args: { name: 'string' },
    desc: '攻击最近的同名实体',
    returns: "{target, position}",
  },
  find_block: {
    op: FindBlockOp, async: false, timeout: 8,
    args: { name: 'string', maxDistance: 'number?' },
    desc: '查找最近的指定方块，返回坐标；结果直接喂给 goto/dig',
    returns: "{found, item, position}",
  },
  survey: {
    op: SurveyOp, async: false, timeout: 10,
    args: { radius: 'number?', step: 'number?' },
    desc: '广域粗看周围地带：按步长采样，给主要方块、水、岩浆、树、矿、农田的概况。'
        + '不知道自己在一片什么地方、附近找不到要的资源时用它，radius 默认 48',
    returns: "{shape:{top:[{name,count}], ores:[{name,count}], trees, water, lava, crops, farmland, air_ratio}}",
  },
  voxel_snapshot: {
    op: VoxelSnapshotOp, async: false, timeout: 10,
    args: { radius: 'number?', height: 'number?' },
    // 返回体素 base64 体积大，只由 Python 端 view 的 handler 调用并渲染成图
    scriptable: false,
    desc: '采样 bot 周围方块区域为体素数组，供渲染第一人称视图',
    returns: '{origin:{x,y,z}, size:{x,y,z}, palette:[名字], voxels:base64, '
      + 'camera:{position:{x,y,z}, view:{x,y,z}}}',
  },
  players: {
    op: PlayersOp, async: false, timeout: 5, args: {},
    desc: '列出服务器内在线玩家',
    returns: "{count, players:[名字]}",
  },
  look: {
    op: LookOp, async: false, timeout: 5,
    args: { yaw: 'number', pitch: 'number' },
    desc: '转向指定角度',
    returns: "{}",
  },
  look_at: {
    op: LookAtOp, async: false, timeout: 5,
    args: { name: 'string?', x: 'number?', y: 'number?', z: 'number?' },
    desc: '转头看向某个玩家或生物（name），或某个坐标点（x/y/z 或上一个 op 的 position）；'
        + '有人说话后看他就用这个',
    returns: "{}",
  },
  task: {
    op: TaskOp, async: false, timeout: 5, args: {}, needsBot: false,
    desc: '查询当前动作与进度',
    returns: "{task:{op,state}|null, queued}",
  },
  cancel: {
    op: CancelOp, async: false, timeout: 5, args: {}, needsBot: false,
    // ctx.tasks.abort 会中止正在跑的脚本本身，脚本里正常结束用 return
    scriptable: false,
    desc: '取消当前动作与排队动作',
    returns: "{}",
  },
  script: {
    op: ScriptOp, async: true, timeout: 30,
    args: { code: 'string', timeout: 'number?' },
    scriptable: false,
    desc: '写一段 JS 按顺序做几件事，一次调用跑完整逻辑。可用 bot.<op名>(参数) 调任意动作，'
        + 'await 拿返回值；log() 记一行日志，sleep(毫秒) 等一会儿，return 的值会进回执。'
        + '参数可传对象、按 args 顺序写值，或把坐标直接摊开：bot.goto({x,y,z})、'
        + 'bot.goto(100,64,-200)、bot.goto([100,64,-200]) 等价。'
        + '例：const hit = await bot.find_block({name:"stone"}); '
        + 'if (!hit.found) return "附近没石头"; await bot.goto(hit.position); '
        + 'for (let i = 0; i < 10; i += 1) await bot.dig(hit.position); '
        + 'return "挖了 10 个石头"。收坐标的 op 都能直接接上一个 op 的 position，'
        + '也能写 {x, y, z}。默认最多跑 120 秒，可用 timeout 改',
    returns: "{result, logs:[string]}",
  },
  script_result: {
    op: ScriptResultOp, async: false, timeout: 32, args: {}, needsBot: false,
    // 读的是 ctx.script 这个槽位；脚本里调等于让它报自己的进度，进度走 log
    scriptable: false,
    desc: '查看最近一次提交的脚本的结果，含每一步明细与失败原文',
    returns: "{script:{state,elapsed_ms,steps}, steps:[string], result, logs, queued}",
  },
  chat: {
    op: ChatOp, async: false, timeout: 5,
    args: { text: 'string' },
    desc: '发一句游戏内聊天',
    returns: "{}",
  },
  command: {
    op: CommandOp, async: false, timeout: 10,
    args: { text: 'string' },
    desc: '以自己身份执行服务器指令（需要 OP，且配置里打开 allow_commands）：'
        + '白名单有 give / tp / time / weather / summon / locate / effect / enchant / '
        + 'setblock / list / seed；带 @ 的选择器与 fill / kill / gamerule 一律拒绝。'
        + '找结构用 /locate structure #minecraft:village 这类写法，'
        + '找地形用 /locate biome minecraft:plains。同步返回服务器原话，失败会写明原因',
    returns: "{command, reply, replies:[string]}",
  },
  collect: {
    op: CollectOp, async: true, timeout: 30,
    args: { block: 'string', count: 'number?', maxDistance: 'number?' },
    desc: '采集指定方块若干个：自己找最近的、走过去、挖掉、捡起，一次调用完成一整串',
    returns: "{item, count, requested}",
  },
  goto_block: {
    op: GotoBlockOp, async: true, timeout: 30,
    args: { block: 'string', maxDistance: 'number?' },
    desc: '走到最近的指定方块旁边，省去先查坐标再寻路两次调用',
    returns: "{item, position}",
  },
  explore: {
    op: ExploreOp, async: true, timeout: 15,
    args: { distance: 'number?', direction: 'number?' },
    desc: '朝一个方向走一段，去没去过的地方看看：distance 默认 64、最多 128，'
        + 'direction 是角度（0 东、90 南），省略就随机挑方向；走不到会说明停在哪、走了多远',
    returns: "{travelled, position, bearing}",
  },
  craft: {
    op: CraftOp, async: true, timeout: 20,
    args: { item: 'string', count: 'number?' },
    desc: '合成指定物品若干个：自动选配方、走到工作台（需要时）再合成',
    returns: "{item, count}",
  },
  smelt: {
    op: SmeltOp, async: true, timeout: 30,
    args: { item: 'string', count: 'number?', fuel: 'string?' },
    desc: '熔炼：找最近的熔炉，放入物品与燃料，等出料后取回',
    returns: "{item, position, items:[{name,count,slot}]}",
  },
  container: {
    op: ContainerOp, async: true, timeout: 15,
    args: { x: 'number', y: 'number', z: 'number', take: 'string?', put: 'string?' },
    desc: '打开指定坐标的箱子：列出内容，可按名字取出或存入物品',
    returns: "{position, items:[{name,count}], taken, stored}",
  },
  sleep: {
    op: SleepOp, async: true, timeout: 25, args: {},
    desc: '找最近的床并睡下，跳过夜晚；白天或没有床会失败',
    returns: "{position}",
  },
  fish: {
    op: FishOp, async: true, timeout: 20, args: {},
    desc: '手持鱼竿钓鱼一次，钓到或超时即返回',
    returns: "{item, count}",
  },
  toss: {
    op: TossOp, async: false, timeout: 8,
    args: { item: 'string', count: 'number?' },
    desc: '把背包里的物品丢到脚下：给主人东西、清背包都用它，count 省略即全丢',
    returns: "{item, count}",
  },
  eat: {
    op: EatOp, async: true, timeout: 10, args: {},
    desc: '吃背包里的食物恢复饥饿值',
    returns: "{item, food}",
  },
  read_sign: {
    op: ReadSignOp, async: false, timeout: 8,
    args: { x: 'number', y: 'number', z: 'number' },
    desc: '读指定坐标告示牌上的文字，用于看路标、提示与坐标留言',
    returns: "{position, lines:[string]}",
  },
  scoreboard: {
    op: ScoreboardOp, async: false, timeout: 5, args: {},
    desc: '读服务器计分板：当前显示的目标与各行分数，多人服常用来显示任务或排行',
    returns: "{sidebar:[{name,value}], rows:[{board,name,value}]}",
  },
  follow: {
    op: FollowOp, async: true, timeout: 10,
    args: { name: 'string', range: 'number?' },
    desc: '持续跟随某个玩家：一直跟着走，直到 cancel 或对方离开视野。range 默认 3 格，'
        + '越小贴得越近；跟随期间别的动作会排在它后面，换动作前先 stop_follow',
    returns: "{target, position}",
  },
  stop_follow: {
    op: StopFollowOp, async: false, timeout: 5, args: {}, needsBot: false,
    desc: '停止跟随，停在原地',
    returns: "{target, position}",
  },
  recipe: {
    op: RecipeOp, async: false, timeout: 8,
    args: { item: 'string', count: 'number?' },
    desc: '查合成树：做这件东西需要哪些原料、各多少，含中间产物与工作台要求；不知道先从什么做起时先问它',
    returns: "{tree}",
  },
  till: {
    op: TillOp, async: true, timeout: 15, args: {},
    desc: '把 4 格内的草方块或土开垦成耕地，需要手持锄头',
    returns: "{position}",
  },
  plant: {
    op: PlantOp, async: true, timeout: 15,
    args: { item: 'string' },
    desc: '在 4 格内的耕地上种下种子或作物：wheat_seeds、carrot、potato、beetroot_seeds',
    returns: "{item, position}",
  },
  harvest: {
    op: HarvestOp, async: true, timeout: 30,
    args: { crop: 'string?', maxDistance: 'number?' },
    desc: '收割附近成熟的作物，会自己走过去挖；crop 省略就收小麦、胡萝卜、土豆、甜菜根',
    returns: "{item, count}",
  },
  bonemeal: {
    op: BonemealOp, async: true, timeout: 15,
    args: { count: 'number?' },
    desc: '用骨粉催熟 8 格内没熟的作物：一株催熟后换下一株，count 是骨粉上限，默认 3',
    returns: "{count, used, grown}",
  },
  breed: {
    op: BreedOp, async: true, timeout: 15,
    args: { animal: 'string?', item: 'string?' },
    desc: '喂两只同类动物促成繁殖：默认 cow 配 wheat；鸡用 wheat_seeds、猪用 carrot',
    returns: "{target, item, count}",
  },
  fill: {
    op: FillOp, async: true, timeout: 30,
    args: { x1: 'number', y1: 'number', z1: 'number', x2: 'number', y2: 'number',
            z2: 'number', item: 'string' },
    desc: '把一片长方体区域里的空气用背包方块填上，一次最多 32 格，先走到区域边上',
    returns: "{item, count, placed, skipped}",
  },
  pillar: {
    op: PillarOp, async: true, timeout: 20,
    args: { count: 'number?', item: 'string?' },
    desc: '垫脚上升：边跳边往脚下放方块，默认 3 格、最多 16 格。'
        + '用于从深坑里出来，或被围住时架高逃生；头顶不能有阻挡',
    returns: "{item, count, placed, height}",
  },
  pickup: {
    op: PickupOp, async: true, timeout: 20,
    args: { item: 'string?', maxDistance: 'number?' },
    desc: '捡地上的掉落物：自己走到物品上拾取，捡到才算数；item 指定物品名，'
        + '省略就捡最近的，maxDistance 默认 16 格',
    returns: "{item, count, picked, items:[{name,count}]}",
  },
  give_to_player: {
    op: GiveToPlayerOp, async: true, timeout: 30,
    args: { name: 'string', item: 'string', count: 'number?' },
    desc: '把背包里的东西递给玩家：走到 1.5 格内、朝向对方丢在脚边，让对方自动拾取；'
        + 'count 省略就全给',
    returns: "{target, item, count, remaining}",
  },
  sneak: {
    op: SneakOp, async: true, timeout: 15,
    args: { count: 'number?' },
    desc: '原地蹲下再站起若干次：打招呼、示好、回应夸奖时用；count 默认 3，最多 10',
    returns: "{count, position}",
  },
  jump: {
    op: JumpOp, async: true, timeout: 15,
    args: { count: 'number?' },
    desc: '原地跳若干次：庆祝、高兴、想被注意到时用；count 默认 3，最多 10',
    returns: "{count, position}",
  },
  wait: {
    op: WaitOp, async: false, timeout: 25,
    args: { until: 'array', mode: 'string?', timeoutMs: 'number?', intervalMs: 'number?' },
    desc: '等条件成立再往下走：until 是要等的条件，任一成立即返回（mode:"all" 则要全部）；'
        + '默认 15000 毫秒超时、200 毫秒轮询。条件两种写法：'
        + '枚举 {type:"health",min:16}、{type:"food",min:14}、{type:"item",name,count}、'
        + '{type:"drop",name?,maxDistance?}、{type:"player",name,maxDistance?}、'
        + '{type:"hostile",name?,maxDistance?}、{type:"clear",maxDistance?}、'
        + '{type:"daytime",value:true}、{type:"effect",name}、{type:"idle"}；'
        + '表达式 {path:"health",op:"gte",value:16}，path 可用 '
        + 'health/food/oxygen/time.daytime/drops.count/players.count/hostiles.count、'
        + 'inventory.<名字>、players.<名字>.distance，op 可用 gte/lte/gt/lt/eq/ne',
    returns: "{met:[string], wanted, health, food, position}",
  },
};

/** 全量 op 清单：脚本里可调的每个 op 的名称、参数、返回结构与用途，供模型逐轮查阅。 */
function catalog() {
  return Object.entries(OPS).map(([name, entry]) => ({
    name,
    args: entry.args || {},
    returns: entry.returns || '',
    desc: entry.desc || '',
    scriptable: entry.scriptable !== false,
    timeout: entry.timeout || 0,
  }));
}

/** 按名字造一个 op 实例；名字未登记返回 null。 */
function createOp(name, ctx, args, options) {
  const entry = OPS[name];
  if (!entry) return null;
  const opts = options || {};
  const timeoutMs = opts.timeoutMs !== undefined
    ? opts.timeoutMs
    : (entry.async ? 0 : (entry.timeout || 0) * 1000);
  const instance = new entry.op(name, ctx, args, {
    ...opts,
    timeoutMs,
    needsBot: entry.needsBot !== false,
    createOp,
  });
  return instance;
}

/** 一次调用；`options.inline` 为真表示脚本内部步骤，当场执行且不排队。 */
async function call(ctx, op, args, options) {
  const opts = options || {};
  const instance = createOp(op, ctx, args, opts);
  if (!instance) return { ok: false, code: 'unknown_op', reason: op };
  if (instance.needsBot) {
    const missing = requireBot(ctx);
    if (missing) return missing;
  }
  const bad = instance.validate ? instance.validate() : null;
  if (bad) return bad;
  if (opts.inline) {
    await instance.run();
    return instance.toResult();
  }
  if (!OPS[op].async) {
    await instance.run();
    return instance.toResult();
  }
  return ctx.tasks.enqueue(instance);
}

module.exports = { OPS, catalog, createOp, call };