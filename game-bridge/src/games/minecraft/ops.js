'use strict';

/** op 声明表与分发：一张表决定协议上报、参数校验与执行方式。 */

const { requireBot } = require('./util');
const actions = require('./actions');
const navigation = require('./navigation');

// 一次计划最多几步；与运行时层的默认值一致，校验在运行时层做
const STEP_OPS = new Set([
  'state', 'goto', 'dig', 'place', 'equip', 'attack', 'find_block', 'players',
  'look', 'chat', 'collect', 'goto_block', 'craft', 'smelt', 'container', 'sleep',
  'fish', 'eat', 'toss', 'read_sign', 'scoreboard', 'follow', 'stop_follow', 'recipe',
  'till', 'plant', 'harvest', 'breed', 'fill', 'survey', 'pillar', 'give_to_player',
]);

function planProblem(steps) {
  for (let index = 0; index < steps.length; index += 1) {
    const step = steps[index];
    if (!step || typeof step !== 'object') return `第 ${index + 1} 步不是对象`;
    const name = String(step.op || '');
    if (!STEP_OPS.has(name)) return `第 ${index + 1} 步的 op 不支持：${name || '空'}`;
    if (step.args != null && typeof step.args !== 'object') {
      return `第 ${index + 1} 步的 args 不是对象`;
    }
  }
  return '';
}

const OPS = {
  state: {
    async: false, timeout: 5, args: {}, needsBot: false,
    desc: '状态快照：坐标、血量、饥饿、背包、附近实体、最近聊天',
    run: actions.state,
  },
  goto: {
    async: true, timeout: 10,
    args: { x: 'number', y: 'number', z: 'number', range: 'number?' },
    desc: '寻路到坐标，受理即返回，完成推 task_done',
    job: navigation.goto,
  },
  dig: {
    async: true, timeout: 10,
    args: { x: 'number', y: 'number', z: 'number' },
    desc: '挖掉指定坐标的方块，受理即返回',
    job: actions.dig,
  },
  place: {
    async: true, timeout: 10,
    args: { x: 'number', y: 'number', z: 'number', item: 'string' },
    desc: '在指定坐标放置背包里的物品',
    job: actions.place,
  },
  equip: {
    async: false, timeout: 8,
    args: { item: 'string' },
    desc: '把背包里的物品装备到手上',
    run: actions.equip,
  },
  attack: {
    async: true, timeout: 10,
    args: { name: 'string' },
    desc: '攻击最近的同名实体',
    job: actions.attack,
  },
  find_block: {
    async: false, timeout: 8,
    args: { name: 'string', maxDistance: 'number?' },
    desc: '查找最近的指定方块，返回坐标',
    run: actions.findBlock,
  },
  survey: {
    async: false, timeout: 10,
    args: { radius: 'number?', step: 'number?' },
    desc: '广域粗看周围地带：按步长采样，给主要方块、水、岩浆、树、矿、农田的概况。'
        + '不知道自己在一片什么地方、附近找不到要的资源时用它，radius 默认 48',
    run: actions.survey,
  },
  players: {
    async: false, timeout: 5, args: {},
    desc: '列出服务器内在线玩家',
    run: actions.players,
  },
  look: {
    async: false, timeout: 5,
    args: { yaw: 'number', pitch: 'number' },
    desc: '转向指定角度',
    run: actions.look,
  },
  task: {
    async: false, timeout: 5, args: {}, needsBot: false,
    desc: '查询当前动作与进度',
    run: actions.task,
  },
  cancel: {
    async: false, timeout: 5, args: {}, needsBot: false,
    desc: '取消当前动作与排队动作',
    run: actions.cancel,
  },
  plan: {
    async: true, timeout: 15,
    args: { steps: 'array' },
    desc: '一次下发多个动作按顺序执行，最多 32 步。steps 是数组，每项 '
        + '{"op": 动作名, "args": {...}}，动作名取自本清单；某一步失败或被打断就停，'
        + '结束后推一条 task_done 带每步结果。连着做几件事就用它，别一步一步来',
    start(ctx, args) {
      const steps = Array.isArray((args || {}).steps) ? args.steps : [];
      const problem = ctx.tasks.checkPlan(steps);
      if (problem) return { ok: false, code: 'bad_plan', reason: problem };
      const missing = requireBot(ctx);
      if (missing) return missing;
      return ctx.tasks.enqueuePlan(steps);
    },
  },
  chat: {
    async: false, timeout: 5,
    args: { text: 'string' },
    desc: '发一句游戏内聊天',
    run: actions.chat,
  },
  command: {
    async: true, timeout: 10,
    args: { text: 'string' },
    desc: '以自己身份执行服务器指令（需要 OP，且配置里打开 allow_commands）：'
        + '白名单有 give / tp / time / weather / summon / locate / effect / enchant / '
        + 'setblock / list / seed；带 @ 的选择器与 fill / kill / gamerule 一律拒绝。'
        + '回执里带服务器的原话，失败会写明原因',
    job: actions.command,
  },
  collect: {
    async: true, timeout: 30,
    args: { block: 'string', count: 'number?', maxDistance: 'number?' },
    desc: '采集指定方块若干个：自己找最近的、走过去、挖掉、捡起，一次调用完成一整串',
    job: actions.collect,
  },
  goto_block: {
    async: true, timeout: 30,
    args: { block: 'string', maxDistance: 'number?' },
    desc: '走到最近的指定方块旁边，省去先查坐标再寻路两次调用',
    job: navigation.gotoBlock,
  },
  craft: {
    async: true, timeout: 20,
    args: { item: 'string', count: 'number?' },
    desc: '合成指定物品若干个：自动选配方、走到工作台（需要时）再合成',
    job: actions.craft,
  },
  smelt: {
    async: true, timeout: 30,
    args: { item: 'string', count: 'number?', fuel: 'string?' },
    desc: '熔炼：找最近的熔炉，放入物品与燃料，等出料后取回',
    job: actions.smelt,
  },
  container: {
    async: true, timeout: 15,
    args: { x: 'number', y: 'number', z: 'number', take: 'string?', put: 'string?' },
    desc: '打开指定坐标的箱子：列出内容，可按名字取出或存入物品',
    job: actions.container,
  },
  sleep: {
    async: true, timeout: 25, args: {},
    desc: '找最近的床并睡下，跳过夜晚；白天或没有床会失败',
    job: actions.sleep,
  },
  fish: {
    async: true, timeout: 20, args: {},
    desc: '手持鱼竿钓鱼一次，钓到或超时即返回',
    job: actions.fish,
  },
  toss: {
    async: false, timeout: 8,
    args: { item: 'string', count: 'number?' },
    desc: '把背包里的物品丢到脚下：给主人东西、清背包都用它，count 省略即全丢',
    run: actions.toss,
  },
  eat: {
    async: true, timeout: 10, args: {},
    desc: '吃背包里的食物恢复饥饿值',
    job: actions.eat,
  },
  read_sign: {
    async: false, timeout: 8,
    args: { x: 'number', y: 'number', z: 'number' },
    desc: '读指定坐标告示牌上的文字，用于看路标、提示与坐标留言',
    run: actions.readSign,
  },
  scoreboard: {
    async: false, timeout: 5, args: {},
    desc: '读服务器计分板：当前显示的目标与各行分数，多人服常用来显示任务或排行',
    run: actions.scoreboard,
  },
  follow: {
    async: true, timeout: 10,
    args: { name: 'string', range: 'number?' },
    desc: '持续跟随某个玩家：一直跟着走，直到 cancel 或对方离开视野。range 默认 3 格，' 
        + '越小贴得越近；跟随期间别的动作会排在它后面，换动作前先 stop_follow',
    check: navigation.checkFollow,
    job: navigation.follow,
  },
  stop_follow: {
    async: false, timeout: 5, args: {}, needsBot: false,
    desc: '停止跟随，停在原地',
    run: actions.stopFollow,
  },
  recipe: {
    async: false, timeout: 8,
    args: { item: 'string', count: 'number?' },
    desc: '查合成树：做这件东西需要哪些原料、各多少，含中间产物与工作台要求；不知道先从什么做起时先问它',
    run: actions.recipe,
  },
  till: {
    async: true, timeout: 15, args: {},
    desc: '把 4 格内的草方块或土开垦成耕地，需要手持锄头',
    job: actions.till,
  },
  plant: {
    async: true, timeout: 15,
    args: { item: 'string' },
    desc: '在 4 格内的耕地上种下种子或作物：wheat_seeds、carrot、potato、beetroot_seeds',
    job: actions.plant,
  },
  harvest: {
    async: true, timeout: 30,
    args: { crop: 'string?', maxDistance: 'number?' },
    desc: '收割附近成熟的作物，会自己走过去挖；crop 省略就收小麦、胡萝卜、土豆、甜菜根',
    job: actions.harvest,
  },
  breed: {
    async: true, timeout: 15,
    args: { animal: 'string?', item: 'string?' },
    desc: '喂两只同类动物促成繁殖：默认 cow 配 wheat；鸡用 wheat_seeds、猪用 carrot',
    job: actions.breed,
  },
  fill: {
    async: true, timeout: 30,
    args: { x1: 'number', y1: 'number', z1: 'number', x2: 'number', y2: 'number',
            z2: 'number', item: 'string' },
    desc: '把一片长方体区域里的空气用背包方块填上，一次最多 32 格，先走到区域边上',
    job: actions.fill,
  },
  pillar: {
    async: true, timeout: 20,
    args: { count: 'number?', item: 'string?' },
    desc: '垫脚上升：边跳边往脚下放方块，默认 3 格、最多 16 格。'
        + '用于从深坑里出来，或被围住时架高逃生；头顶不能有阻挡',
    job: actions.pillar,
  },
  give_to_player: {
    async: true, timeout: 30,
    args: { name: 'string', item: 'string', count: 'number?' },
    desc: '把背包里的东西递给玩家：走到 1.5 格内、朝向对方丢在脚边，让对方自动拾取；'
        + 'count 省略就全给',
    job: actions.giveToPlayer,
  },
};

/** 协议上报用的声明清单：只有元数据，不带执行体。 */
function declarations() {
  return Object.entries(OPS).map(([name, entry]) => ({
    name,
    async: Boolean(entry.async),
    timeout: entry.timeout,
    args: entry.args,
    desc: entry.desc,
  }));
}

async function runInline(ctx, entry, op, args, task) {
  if (entry.check) {
    const bad = entry.check(ctx, args);
    if (bad) return bad;
  }
  if (entry.job) return entry.job(ctx, args, task || { cancelled: false });
  if (entry.run) return entry.run(ctx, args);
  return { ok: false, code: 'not_inline', reason: `${op} 不能在计划里执行` };
}

/** 一次调用；`options.inline` 为真表示计划内部步骤，当场执行且不发回执。 */
async function call(ctx, op, args, options) {
  const entry = OPS[op];
  if (!entry) return { ok: false, code: 'unknown_op', reason: op };
  const opts = options || {};
  if (opts.inline) return runInline(ctx, entry, op, args, opts.task);
  if (entry.start) return entry.start(ctx, args, opts);
  if (entry.check) {
    const bad = entry.check(ctx, args);
    if (bad) return bad;
  }
  if (entry.needsBot !== false) {
    const missing = requireBot(ctx);
    if (missing) return missing;
  }
  if (!entry.async) return entry.run(ctx, args);
  return ctx.tasks.enqueue(op, args, (task) => entry.job(ctx, args, task));
}

module.exports = { OPS, declarations, call, planProblem, STEP_OPS };
