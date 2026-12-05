'use strict';

/** op 注册表：名称、参数、返回结构、超时与用途；实现是 ./ops/ 下继承 Op 的类。
 *  scriptable 为 false 的 op 不进脚本沙箱，也不进脚本 op 目录；缺省为 true。 */

// 返回结构的常用形状：脚本里按这些字段取值，不必猜
const POS = '{x,y,z}';
const R_POS = `{found, item, position:${POS}}`;
const R_ACT = `{item, count, position:${POS}}`;

const { requireBot } = require('./util');
const {
  StateOp, PlayersOp, LookOp, LookAtOp, ScoreboardOp, ReadSignOp,
  FindBlockOp, SurveyOp, ChatOp, CommandOp, CancelOp, EnvSnapshotOp,
  GotoOp, GotoBlockOp, ExploreOp, FollowOp, StopFollowOp,
  DigOp, PlaceOp, CollectOp, FillOp, DigAreaOp, PlaceManyOp, PillarOp, PickupOp, EquipOp,
  TossOp, ContainerOp,
  CraftOp, SmeltOp, RecipeOp,
  TillOp, PlantOp, SowOp, HarvestOp, BonemealOp, BreedOp,
  SleepOp, FishOp, EatOp, AttackOp, GiveToPlayerOp, SneakOp, JumpOp, WaitOp,
  ScriptOp, VoxelSnapshotOp,
} = require('./ops/index');

const OPS = {
  state: {
    op: StateOp, timeout: 5, args: {}, needsBot: false,
    desc: '脚本查询：字段可直接传给其它 op，position 传 goto/look_at，'
        + 'entities[].name 传 attack/follow，inventory[].name 传 equip/craft/toss，'
        + 'players_online[].position 传 goto；empty_slots 为 0 表示背包已满',
    returns: '{position:{x,y,z}, health, food, saturation, oxygenLevel, experience, '
      + 'time:{timeOfDay,isDay}, inventory:[{name,count,slot}], empty_slots, '
      + 'held_item:{name,count}|null, '
      + 'armor:{head,torso,legs,feet}, entities:[{name,kind,distance,position}], '
      + 'players_online:[{name,ping,position,distance}]}',
  },
  env_snapshot: {
    op: EnvSnapshotOp, timeout: 5, args: { mode: 'string?' },
    scriptable: false,
    desc: '环境快照：自身、世界、附近实体、周边方块、背包、交互、导航与风险八块',
    returns: '{meta:{snapshot_id,captured_at,world_tick,dimension,completeness,mode}, '
      + 'agent:{position,velocity,yaw,pitch,onGround,isInWater,isInLava,health,food,'
      + 'saturation,oxygenLevel,experience,gameMode,movement_state,ground_distance}, '
      + 'world:{dimension,time,weather,gameMode,difficulty}, '
      + 'entities:[{id,type,name,position,relative_position,distance,velocity,health,'
      + 'isHostile,threat_level,isAlive,visible}], '
      + 'blocks:{local:{radius,cells:[{offset,ground_y,surface,head_clearance,walkable,hazard}]},'
      + 'nearby:{resources:{logs,ores,water,lava},interactables}}, '
      + 'inventory:{held_item,armor,items,total_empty_slots,full,has_pickaxe,has_weapon,has_food,'
      + 'has_torch,has_building_blocks}, '
      + 'interaction:{looking_at,can_interact,can_dig,current_window,target_dig_block}, '
      + 'navigation:{status,goal,path:{available,active,remaining_nodes,next_position},'
      + 'can_move_forward,can_jump,can_swim}, '
      + 'hazards:{hazards:[{type,severity,source,distance}],safe_to_move,safe_to_combat}, '
      + 'extras:{effects,boss_bars,chat,farm,wide,commands}}',
  },
  goto: {
    op: GotoOp, timeout: 10,
    args: { x: 'number', y: 'number', z: 'number', range: 'number?', timeoutMs: 'number?' },
    desc: '寻路到坐标，await 到走完',
    returns: "{position:{x,y,z}}",
  },
  dig: {
    op: DigOp, timeout: 10,
    args: { x: 'number', y: 'number', z: 'number' },
    desc: '挖掉指定坐标的方块，await 到挖完',
    returns: "{item, position}",
  },
  place: {
    op: PlaceOp, timeout: 15,
    args: { x: 'number', y: 'number', z: 'number', item: 'string', rel: 'boolean?' },
    desc: '在指定坐标放置背包里的物品，会自己走到够得着的位置；目标格放不下时换最近的空位；'
        + 'rel 为真时坐标相对自己',
    returns: "{item, position}",
  },
  equip: {
    op: EquipOp, timeout: 8,
    args: { item: 'string' },
    desc: '把背包里的物品装备到手上',
    returns: "{item}",
  },
  attack: {
    op: AttackOp, timeout: 10,
    args: { name: 'string' },
    desc: '攻击最近的同名实体',
    returns: "{target, position}",
  },
  find_block: {
    op: FindBlockOp, timeout: 8,
    args: { name: 'string', maxDistance: 'number?' },
    desc: '查找最近的指定方块，返回坐标；结果直接喂给 goto/dig',
    returns: "{found, item, position}",
  },
  survey: {
    op: SurveyOp, timeout: 10,
    args: { radius: 'number?', step: 'number?' },
    desc: '广域粗看周围地带：主要方块、水、岩浆、树、矿与农田的概况；radius 默认 48',
    returns: "{shape:{top:[{name,count}], ores:[{name,count}], trees, water, lava, crops, farmland, air_ratio}}",
  },
  voxel_snapshot: {
    op: VoxelSnapshotOp, timeout: 10,
    args: { radius: 'number?', height: 'number?' },
    // 返回体素 base64 体积大，只由 Python 端 view 的 handler 调用并渲染成图
    scriptable: false,
    desc: '采样 bot 周围方块区域为体素数组，供渲染第一人称视图',
    returns: '{origin:{x,y,z}, size:{x,y,z}, palette:[名字], voxels:base64, '
      + 'camera:{position:{x,y,z}, view:{x,y,z}}}',
  },
  players: {
    op: PlayersOp, timeout: 5, args: {},
    desc: '列出服务器内在线玩家',
    returns: "{count, players:[名字]}",
  },
  look: {
    op: LookOp, timeout: 5,
    args: { yaw: 'number', pitch: 'number' },
    desc: '转向指定角度',
    returns: "{}",
  },
  look_at: {
    op: LookAtOp, timeout: 5,
    args: { name: 'string?', x: 'number?', y: 'number?', z: 'number?' },
    desc: '转头看向某个玩家或生物（name），或某个坐标点；三个数字按 x/y/z 传也认',
    returns: "{}",
  },
  cancel: {
    op: CancelOp, timeout: 5, args: {}, needsBot: false,
    scriptable: false,
    desc: '中止正在跑的脚本，只在怀疑脚本卡死时用',
    returns: "{}",
  },
  script: {
    op: ScriptOp, timeout: 300,
    args: { code: 'string', timeout: 'number?' },
    scriptable: false,
    desc: '写一段 JS 按顺序做几件事，跑完才回执：await bot.<op名>(参数) 拿返回值，log() 记日志，sleep(毫秒) 等待，return 的值进回执。参数可传对象、按 args 顺序写值，或把坐标摊开：bot.goto({x,y,z})、bot.goto(100,64,-200)。例：const hit = await bot.find_block({name:"stone"}); if (!hit.found) return "附近没石头"; await bot.goto(hit.position); for (let i = 0; i < 10; i += 1) await bot.dig(hit.position); return "挖了 10 个石头"。默认 120 秒上限，timeout 可改，最长 300 秒',
    returns: "{result, logs:[string]}",
  },
  chat: {
    op: ChatOp, timeout: 5,
    args: { text: 'string' },
    desc: '发一句游戏内聊天',
    returns: "{}",
  },
  command: {
    op: CommandOp, timeout: 10,
    args: { text: 'string' },
    desc: '以自己身份执行服务器指令（需 OP，且配置里打开 allow_commands）：白名单 give / tp / time / weather / summon / locate / effect / enchant / setblock / list / seed；带 @ 的选择器与 fill / kill / gamerule 会被拒',
    returns: "{command, reply, replies:[string]}",
  },
  collect: {
    op: CollectOp, timeout: 30,
    args: { block: 'string', count: 'number?', maxDistance: 'number?', timeoutMs: 'number?' },
    desc: '采集指定方块若干个：自己找、走过去、挖掉、捡起',
    returns: "{item, count, requested}",
  },
  goto_block: {
    op: GotoBlockOp, timeout: 30,
    args: { block: 'string', maxDistance: 'number?', timeoutMs: 'number?' },
    desc: '走到最近的指定方块旁边',
    returns: "{item, position}",
  },
  explore: {
    op: ExploreOp, timeout: 15,
    args: { distance: 'number?', direction: 'number?' },
    desc: '朝一个方向走一段看看：distance 默认 64、最多 128，direction 是角度（0 东、90 南），省略就随机；走不到会说明停在哪',
    returns: "{travelled, position, bearing}",
  },
  craft: {
    op: CraftOp, timeout: 20,
    args: { item: 'string', count: 'number?' },
    desc: '合成指定物品若干个：自动选配方、走到工作台（需要时）再合成',
    returns: "{item, count}",
  },
  smelt: {
    op: SmeltOp, timeout: 30,
    args: { item: 'string', count: 'number?', fuel: 'string?' },
    desc: '熔炼：找最近的熔炉，放入物品与燃料，等出料后取回',
    returns: "{item, position, items:[{name,count,slot}]}",
  },
  container: {
    op: ContainerOp, timeout: 15,
    args: { x: 'number', y: 'number', z: 'number', take: 'string?', put: 'string?' },
    desc: '打开指定坐标的箱子：列出内容；take、put 可传逗号分隔的多个物品名',
    returns: "{position, items:[{name,count}], taken, stored}",
  },
  sleep: {
    op: SleepOp, timeout: 25, args: {},
    desc: '找最近的床并睡下，跳过夜晚；白天或没有床会失败',
    returns: "{position}",
  },
  fish: {
    op: FishOp, timeout: 20, args: {},
    desc: '手持鱼竿钓鱼一次，钓到或超时即返回',
    returns: "{item, count}",
  },
  toss: {
    op: TossOp, timeout: 8,
    args: { item: 'string', count: 'number?' },
    desc: '把背包里的物品丢到脚下，给对方东西或清背包都用它；count 省略即全丢',
    returns: "{item, count}",
  },
  eat: {
    op: EatOp, timeout: 10, args: {},
    desc: '吃背包里的食物恢复饥饿值',
    returns: "{item, food}",
  },
  read_sign: {
    op: ReadSignOp, timeout: 8,
    args: { x: 'number', y: 'number', z: 'number' },
    desc: '读指定坐标告示牌上的文字',
    returns: "{position, lines:[string]}",
  },
  scoreboard: {
    op: ScoreboardOp, timeout: 5, args: {},
    desc: '读服务器计分板：当前目标与各行分数',
    returns: "{sidebar:[{name,value}], rows:[{board,name,value}]}",
  },
  follow: {
    op: FollowOp, timeout: 10,
    args: { name: 'string', range: 'number?' },
    desc: '持续跟随某个玩家，直到 stop_follow 或对方离开视野；range 默认 3 格，越小贴得越近',
    returns: "{target, position}",
  },
  stop_follow: {
    op: StopFollowOp, timeout: 5, args: {}, needsBot: false,
    desc: '停止跟随，停在原地',
    returns: "{target, position}",
  },
  recipe: {
    op: RecipeOp, timeout: 8,
    args: { item: 'string', count: 'number?' },
    desc: '查合成树：做这件东西要哪些原料、各多少，含中间产物与工作台要求',
    returns: "{tree}",
  },
  till: {
    op: TillOp, timeout: 15, args: {},
    desc: '把 4 格内的草方块或土开垦成耕地，需要手持锄头',
    returns: "{position}",
  },
  plant: {
    op: PlantOp, timeout: 15,
    args: { item: 'string' },
    desc: '在 4 格内的耕地上种下种子或作物：wheat_seeds、carrot、potato、beetroot_seeds',
    returns: "{item, position}",
  },
  sow: {
    op: SowOp, timeout: 30,
    args: { seed: 'string?', maxDistance: 'number?' },
    desc: '找一块能开垦的地：走过去锄开再种下种子；seed 省略就用背包里任意种子',
    returns: "{item, position}",
  },
  harvest: {
    op: HarvestOp, timeout: 30,
    args: { crop: 'string?', maxDistance: 'number?' },
    desc: '收割附近成熟的作物，会自己走过去挖；crop 省略就收小麦、胡萝卜、土豆、甜菜根',
    returns: "{item, count}",
  },
  bonemeal: {
    op: BonemealOp, timeout: 15,
    args: { count: 'number?' },
    desc: '用骨粉催熟 8 格内没熟的作物，一株催完换下一株；count 是骨粉上限，默认 3',
    returns: "{count, used, grown}",
  },
  breed: {
    op: BreedOp, timeout: 15,
    args: { animal: 'string?', item: 'string?' },
    desc: '喂两只同类动物促成繁殖：默认 cow 配 wheat；鸡用 wheat_seeds、猪用 carrot',
    returns: "{target, item, count}",
  },
  fill: {
    op: FillOp, timeout: 30,
    args: { x1: 'number', y1: 'number', z1: 'number', x2: 'number', y2: 'number',
            z2: 'number', item: 'string', hollow: 'boolean?', rel: 'boolean?' },
    desc: '用背包方块填一片长方体，一次最多 32 格；hollow 只放外壳，用来砌墙和屋顶；'
        + 'rel 为真时坐标相对自己',
    returns: "{item, count, placed, skipped}",
  },
  dig_area: {
    op: DigAreaOp, timeout: 40,
    args: { x1: 'number', y1: 'number', z1: 'number', x2: 'number', y2: 'number',
            z2: 'number', rel: 'boolean?' },
    desc: '清空一片长方体：拆掉旧墙、挖出房间、开门窗洞都用它，一次最多 32 格；rel 为真时坐标相对自己',
    returns: "{dug, skipped, volume, failed:[{x,y,z,reason}]}",
  },
  place_many: {
    op: PlaceManyOp, timeout: 40,
    args: { item: 'string', points: 'array', rel: 'boolean?' },
    desc: '按一串坐标放同一件方块：形状自己算好一次交给它，一次最多 24 格；rel 为真时坐标相对自己',
    returns: "{item, placed, skipped, failed:[{x,y,z,reason}]}",
  },
  pillar: {
    op: PillarOp, timeout: 20,
    args: { count: 'number?', item: 'string?' },
    desc: '垫脚上升：边跳边往脚下放方块，默认 3 格、最多 16 格；头顶不能有阻挡',
    returns: "{item, count, placed, height}",
  },
  pickup: {
    op: PickupOp, timeout: 20,
    args: { item: 'string?', maxDistance: 'number?' },
    desc: '捡地上的掉落物：自己走到物品上拾取；item 省略就捡最近的，maxDistance 默认 16 格',
    returns: "{item, count, picked, items:[{name,count}]}",
  },
  give_to_player: {
    op: GiveToPlayerOp, timeout: 30,
    args: { name: 'string', item: 'string', count: 'number?' },
    desc: '把背包里的东西递给玩家：走到 1.5 格内丢在他脚边；count 省略就全给',
    returns: "{target, item, count, remaining}",
  },
  sneak: {
    op: SneakOp, timeout: 15,
    args: { count: 'number?' },
    desc: '原地蹲下再站起若干次，用来打招呼或回应；count 默认 3，最多 10',
    returns: "{count, position}",
  },
  jump: {
    op: JumpOp, timeout: 15,
    args: { count: 'number?' },
    desc: '原地跳若干次，用来庆祝或引起注意；count 默认 3，最多 10',
    returns: "{count, position}",
  },
  wait: {
    op: WaitOp, timeout: 25,
    args: { until: 'array', mode: 'string?', timeoutMs: 'number?', intervalMs: 'number?' },
    desc: '等条件成立再往下走：until 是要等的条件，任一成立即返回（mode:"all" 则要全部）；'
        + '默认 15000 毫秒超时、200 毫秒轮询。条件两种写法：'
        + '枚举 {type:"health",min:16}、{type:"food",min:14}、{type:"item",name,count}、'
        + '{type:"drop",name?,maxDistance?}、{type:"player",name,maxDistance?}、'
        + '{type:"hostile",name?,maxDistance?}、{type:"clear",maxDistance?}、'
        + '{type:"daytime",value:true}、{type:"effect",name}；'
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

// 参数名的通用范围：坐标、数量这类越界值当场挡掉，别让它在游戏里静默失效
const ARG_LIMITS = {
  x: [-30000000, 30000000], y: [-64, 320], z: [-30000000, 30000000],
  x1: [-30000000, 30000000], y1: [-64, 320], z1: [-30000000, 30000000],
  x2: [-30000000, 30000000], y2: [-64, 320], z2: [-30000000, 30000000],
  count: [1, 1000], range: [0, 64], maxDistance: [1, 128],
  radius: [1, 64], height: [1, 64], step: [1, 32], timeoutMs: [1, 600000],
};

/** 调 op 前的参数校验：不认识的键与越界的数字都报出来，模型才好改。 */
function validateArgs(name, args) {
  const entry = OPS[name];
  if (!entry) return null;
  const declared = Object.keys(entry.args || {});
  const given = Object.keys(args || {});
  const unknown = given.filter((key) => key !== 'aside' && !declared.includes(key));
  if (unknown.length) {
    return { ok: false, code: 'bad_args',
      reason: `${name} 没有参数 ${unknown.join('、')}；可用参数：${declared.join('、') || '无'}` };
  }
  for (const [key, value] of Object.entries(args || {})) {
    const limit = ARG_LIMITS[key];
    if (!limit || typeof value !== 'number') continue;
    if (value < limit[0] || value > limit[1]) {
      return { ok: false, code: 'bad_args',
        reason: `${name} 的 ${key} 超出范围：${limit[0]} 到 ${limit[1]}，收到 ${value}` };
    }
  }
  return null;
}

/** 按名字造一个 op 实例；名字未登记返回 null。 */
function createOp(name, ctx, args, options) {
  const entry = OPS[name];
  if (!entry) return null;
  const opts = options || {};
  // 脚本里的单步不设时限，整段由 script 的预算管；直接调用按表里的 timeout
  const timeoutMs = opts.timeoutMs !== undefined ? opts.timeoutMs : 0;
  const instance = new entry.op(name, ctx, args, {
    ...opts,
    timeoutMs,
    needsBot: entry.needsBot !== false,
    createOp,
  });
  return instance;
}

/** 一次调用：当场执行并返回结果。 */
async function call(ctx, op, args, options) {
  const opts = options || {};
  const entry = OPS[op];
  const instance = createOp(op, ctx, args, {
    ...opts,
    timeoutMs: opts.timeoutMs !== undefined
      ? opts.timeoutMs
      : ((entry && entry.timeout ? entry.timeout : 0) * 1000),
  });
  if (!instance) return { ok: false, code: 'unknown_op', reason: op };
  if (instance.needsBot) {
    const missing = requireBot(ctx);
    if (missing) return missing;
  }
  const invalid = validateArgs(op, opts.args || args);
  if (invalid) return invalid;
  const bad = instance.validate ? instance.validate() : null;
  if (bad) return bad;
  await instance.run();
  return instance.toResult();
}

module.exports = { OPS, catalog, createOp, call, validateArgs };