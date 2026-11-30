'use strict';

/** op 注册表：名称、参数、超时与用途；实现是 ./ops/ 下继承 Op 的类。 */

const { requireBot } = require('./util');
const {
  StateOp, TaskOp, ScriptStatusOp, PlayersOp, LookOp, ScoreboardOp, ReadSignOp,
  FindBlockOp, SurveyOp, ChatOp, CommandOp, CancelOp,
  GotoOp, GotoBlockOp, ExploreOp, FollowOp, StopFollowOp,
  DigOp, PlaceOp, CollectOp, FillOp, PillarOp, PickupOp, EquipOp, TossOp, ContainerOp,
  CraftOp, SmeltOp, RecipeOp,
  TillOp, PlantOp, HarvestOp, BonemealOp, BreedOp,
  SleepOp, FishOp, EatOp, AttackOp, GiveToPlayerOp, SneakOp, JumpOp,
  ScriptOp,
} = require('./ops/index');

// 直接暴露给模型的入口：游戏内操作一律写进 script，其余三个是脚本的配套
// （看场面、看脚本进度、急停）。剩余 op 只在 script 里可调，见 declarations()
const VISIBLE_OPS = new Set(['script', 'script_status', 'state', 'cancel']);

const OPS = {
  state: {
    op: StateOp, async: false, timeout: 5, args: {}, needsBot: false,
    desc: '状态快照：坐标、血量、饥饿、背包、附近实体、最近聊天',
  },
  goto: {
    op: GotoOp, async: true, timeout: 10,
    args: { x: 'number', y: 'number', z: 'number', range: 'number?' },
    desc: '寻路到坐标，受理即返回，完成推 task_done',
  },
  dig: {
    op: DigOp, async: true, timeout: 10,
    args: { x: 'number', y: 'number', z: 'number' },
    desc: '挖掉指定坐标的方块，受理即返回',
  },
  place: {
    op: PlaceOp, async: true, timeout: 10,
    args: { x: 'number', y: 'number', z: 'number', item: 'string' },
    desc: '在指定坐标放置背包里的物品',
  },
  equip: {
    op: EquipOp, async: false, timeout: 8,
    args: { item: 'string' },
    desc: '把背包里的物品装备到手上',
  },
  attack: {
    op: AttackOp, async: true, timeout: 10,
    args: { name: 'string' },
    desc: '攻击最近的同名实体',
  },
  find_block: {
    op: FindBlockOp, async: false, timeout: 8,
    args: { name: 'string', maxDistance: 'number?' },
    desc: '查找最近的指定方块，返回坐标',
  },
  survey: {
    op: SurveyOp, async: false, timeout: 10,
    args: { radius: 'number?', step: 'number?' },
    desc: '广域粗看周围地带：按步长采样，给主要方块、水、岩浆、树、矿、农田的概况。'
        + '不知道自己在一片什么地方、附近找不到要的资源时用它，radius 默认 48',
  },
  players: {
    op: PlayersOp, async: false, timeout: 5, args: {},
    desc: '列出服务器内在线玩家',
  },
  look: {
    op: LookOp, async: false, timeout: 5,
    args: { yaw: 'number', pitch: 'number' },
    desc: '转向指定角度',
  },
  task: {
    op: TaskOp, async: false, timeout: 5, args: {}, needsBot: false,
    desc: '查询当前动作与进度',
  },
  cancel: {
    op: CancelOp, async: false, timeout: 5, args: {}, needsBot: false,
    desc: '取消当前动作与排队动作',
  },
  script: {
    op: ScriptOp, async: true, timeout: 30,
    args: { code: 'string', timeout: 'number?' },
    desc: '写一段 JS 按顺序做几件事，一次调用跑完整逻辑。可用 bot.<op名>(参数) 调任意动作，'
        + 'await 拿返回值；log() 记一行日志，sleep(毫秒) 等一会儿，return 的值会进回执。'
        + '例：const hit = await bot.find_block({name:"stone"}); '
        + 'if (!hit.found) return "附近没石头"; await bot.goto({x:hit.position.x, y:hit.position.y, z:hit.position.z}); '
        + 'for (let i = 0; i < 10; i += 1) await bot.dig({x:hit.position.x, y:hit.position.y, z:hit.position.z}); '
        + 'return "挖了 10 个石头"。默认最多跑 120 秒，可用 timeout 改',
  },
  script_status: {
    op: ScriptStatusOp, async: false, timeout: 5, args: {}, needsBot: false,
    desc: '查脚本进度：每一步 op 的调用结果、脚本在不在跑、已跑多久。只读，不影响执行',
  },
  chat: {
    op: ChatOp, async: false, timeout: 5,
    args: { text: 'string' },
    desc: '发一句游戏内聊天',
  },
  command: {
    op: CommandOp, async: false, timeout: 10,
    args: { text: 'string' },
    desc: '以自己身份执行服务器指令（需要 OP，且配置里打开 allow_commands）：'
        + '白名单有 give / tp / time / weather / summon / locate / effect / enchant / '
        + 'setblock / list / seed；带 @ 的选择器与 fill / kill / gamerule 一律拒绝。'
        + '找结构用 /locate structure #minecraft:village 这类写法，'
        + '找地形用 /locate biome minecraft:plains。同步返回服务器原话，失败会写明原因',
  },
  collect: {
    op: CollectOp, async: true, timeout: 30,
    args: { block: 'string', count: 'number?', maxDistance: 'number?' },
    desc: '采集指定方块若干个：自己找最近的、走过去、挖掉、捡起，一次调用完成一整串',
  },
  goto_block: {
    op: GotoBlockOp, async: true, timeout: 30,
    args: { block: 'string', maxDistance: 'number?' },
    desc: '走到最近的指定方块旁边，省去先查坐标再寻路两次调用',
  },
  explore: {
    op: ExploreOp, async: true, timeout: 15,
    args: { distance: 'number?', direction: 'number?' },
    desc: '朝一个方向走一段，去没去过的地方看看：distance 默认 64、最多 128，'
        + 'direction 是角度（0 东、90 南），省略就随机挑方向；走不到会说明停在哪、走了多远',
  },
  craft: {
    op: CraftOp, async: true, timeout: 20,
    args: { item: 'string', count: 'number?' },
    desc: '合成指定物品若干个：自动选配方、走到工作台（需要时）再合成',
  },
  smelt: {
    op: SmeltOp, async: true, timeout: 30,
    args: { item: 'string', count: 'number?', fuel: 'string?' },
    desc: '熔炼：找最近的熔炉，放入物品与燃料，等出料后取回',
  },
  container: {
    op: ContainerOp, async: true, timeout: 15,
    args: { x: 'number', y: 'number', z: 'number', take: 'string?', put: 'string?' },
    desc: '打开指定坐标的箱子：列出内容，可按名字取出或存入物品',
  },
  sleep: {
    op: SleepOp, async: true, timeout: 25, args: {},
    desc: '找最近的床并睡下，跳过夜晚；白天或没有床会失败',
  },
  fish: {
    op: FishOp, async: true, timeout: 20, args: {},
    desc: '手持鱼竿钓鱼一次，钓到或超时即返回',
  },
  toss: {
    op: TossOp, async: false, timeout: 8,
    args: { item: 'string', count: 'number?' },
    desc: '把背包里的物品丢到脚下：给主人东西、清背包都用它，count 省略即全丢',
  },
  eat: {
    op: EatOp, async: true, timeout: 10, args: {},
    desc: '吃背包里的食物恢复饥饿值',
  },
  read_sign: {
    op: ReadSignOp, async: false, timeout: 8,
    args: { x: 'number', y: 'number', z: 'number' },
    desc: '读指定坐标告示牌上的文字，用于看路标、提示与坐标留言',
  },
  scoreboard: {
    op: ScoreboardOp, async: false, timeout: 5, args: {},
    desc: '读服务器计分板：当前显示的目标与各行分数，多人服常用来显示任务或排行',
  },
  follow: {
    op: FollowOp, async: true, timeout: 10,
    args: { name: 'string', range: 'number?' },
    desc: '持续跟随某个玩家：一直跟着走，直到 cancel 或对方离开视野。range 默认 3 格，'
        + '越小贴得越近；跟随期间别的动作会排在它后面，换动作前先 stop_follow',
  },
  stop_follow: {
    op: StopFollowOp, async: false, timeout: 5, args: {}, needsBot: false,
    desc: '停止跟随，停在原地',
  },
  recipe: {
    op: RecipeOp, async: false, timeout: 8,
    args: { item: 'string', count: 'number?' },
    desc: '查合成树：做这件东西需要哪些原料、各多少，含中间产物与工作台要求；不知道先从什么做起时先问它',
  },
  till: {
    op: TillOp, async: true, timeout: 15, args: {},
    desc: '把 4 格内的草方块或土开垦成耕地，需要手持锄头',
  },
  plant: {
    op: PlantOp, async: true, timeout: 15,
    args: { item: 'string' },
    desc: '在 4 格内的耕地上种下种子或作物：wheat_seeds、carrot、potato、beetroot_seeds',
  },
  harvest: {
    op: HarvestOp, async: true, timeout: 30,
    args: { crop: 'string?', maxDistance: 'number?' },
    desc: '收割附近成熟的作物，会自己走过去挖；crop 省略就收小麦、胡萝卜、土豆、甜菜根',
  },
  bonemeal: {
    op: BonemealOp, async: true, timeout: 15,
    args: { count: 'number?' },
    desc: '用骨粉催熟 8 格内没熟的作物：一株催熟后换下一株，count 是骨粉上限，默认 3',
  },
  breed: {
    op: BreedOp, async: true, timeout: 15,
    args: { animal: 'string?', item: 'string?' },
    desc: '喂两只同类动物促成繁殖：默认 cow 配 wheat；鸡用 wheat_seeds、猪用 carrot',
  },
  fill: {
    op: FillOp, async: true, timeout: 30,
    args: { x1: 'number', y1: 'number', z1: 'number', x2: 'number', y2: 'number',
            z2: 'number', item: 'string' },
    desc: '把一片长方体区域里的空气用背包方块填上，一次最多 32 格，先走到区域边上',
  },
  pillar: {
    op: PillarOp, async: true, timeout: 20,
    args: { count: 'number?', item: 'string?' },
    desc: '垫脚上升：边跳边往脚下放方块，默认 3 格、最多 16 格。'
        + '用于从深坑里出来，或被围住时架高逃生；头顶不能有阻挡',
  },
  pickup: {
    op: PickupOp, async: true, timeout: 20,
    args: { item: 'string?', maxDistance: 'number?' },
    desc: '捡地上的掉落物：自己走到物品上拾取，捡到才算数；item 指定物品名，'
        + '省略就捡最近的，maxDistance 默认 16 格',
  },
  give_to_player: {
    op: GiveToPlayerOp, async: true, timeout: 30,
    args: { name: 'string', item: 'string', count: 'number?' },
    desc: '把背包里的东西递给玩家：走到 1.5 格内、朝向对方丢在脚边，让对方自动拾取；'
        + 'count 省略就全给',
  },
  sneak: {
    op: SneakOp, async: true, timeout: 15,
    args: { count: 'number?' },
    desc: '原地蹲下再站起若干次：打招呼、示好、回应夸奖时用；count 默认 3，最多 10',
  },
  jump: {
    op: JumpOp, async: true, timeout: 15,
    args: { count: 'number?' },
    desc: '原地跳若干次：庆祝、高兴、想被注意到时用；count 默认 3，最多 10',
  },
};

/** 协议上报用的声明清单：只报直接暴露的入口，其余 op 藏在 script 里。 */
function declarations() {
  return Object.entries(OPS)
    .filter(([name]) => VISIBLE_OPS.has(name))
    .map(([name, entry]) => ({
      name,
      async: Boolean(entry.async),
      timeout: entry.timeout,
      args: entry.args,
      desc: entry.desc,
    }));
}

/** 全量 op 清单：脚本里可调的每个 op 的名称、参数与用途，供模型逐轮查阅。 */
function catalog() {
  return Object.entries(OPS).map(([name, entry]) => ({
    name,
    args: entry.args || {},
    desc: entry.desc || '',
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
  return new entry.op(name, ctx, args, {
    ...opts,
    timeoutMs,
    needsBot: entry.needsBot !== false,
    createOp,
  });
}

/** 一次调用；`options.inline` 为真表示脚本内部步骤，当场执行且不排队。 */
async function call(ctx, op, args, options) {
  const opts = options || {};
  const instance = createOp(op, ctx, args, opts);
  if (!instance) return { ok: false, code: 'unknown_op', reason: op };
  if (opts.inline) {
    await instance.run();
    return instance.toResult();
  }
  if (instance.needsBot) {
    const missing = requireBot(ctx);
    if (missing) return missing;
  }
  const bad = instance.validate ? instance.validate() : null;
  if (bad) return bad;
  if (!OPS[op].async) {
    await instance.run();
    return instance.toResult();
  }
  return ctx.tasks.enqueue(instance);
}

module.exports = { OPS, declarations, catalog, createOp, call, VISIBLE_OPS };