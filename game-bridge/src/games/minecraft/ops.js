'use strict';

/** op 注册表：名称、参数、返回结构、超时与用途；实现是 ./ops/ 下继承 Op 的类。
 *  scriptable 为 false 的 op 不进脚本沙箱，也不进脚本 op 目录；缺省为 true。 */

const POS = '{x,y,z}';
const R_POS = `{found, item, position:${POS}}`;
const R_ACT = `{item, count, position:${POS}}`;

const { requireBot, LOW_OXYGEN, loneValue, explainError } = require('./util');
const { compile } = require('./wait');
const {
  StateOp, PlayersOp, LookOp, LookAtOp, ScoreboardOp, ReadSignOp,
  FindBlocksOp, InspectOp, ScanAreaOp, ChatOp, CommandOp, CancelOp, EnvSnapshotOp,
  GotoOp, GotoBlockOp, ExploreOp, FollowOp, StopFollowOp, MountOp, DismountOp,
  DigOp, PlaceOp, CollectOp, FillOp, DigAreaOp, PlaceManyOp, PillarOp, PickupOp, EquipOp,
  TossOp, ContainerOp, UseOp,
  CraftOp, SmeltOp, RecipeOp, EnchantOp,
  TillOp, PlantOp, SowOp, HarvestOp, BonemealOp, BreedOp,
  SleepOp, FishOp, EatOp, AttackOp, GiveToPlayerOp, SneakOp, JumpOp, WaitOp,
  ScriptOp, VoxelSnapshotOp, TakeLiquidOp, TradesOp, TradeOp, AnvilOp, SmithOp,
} = require('./ops/index');

const OPS = {
  state: {
    op: StateOp, timeout: 5, args: {}, needsBot: false,
    brief: '看坐标、血量、饥饿、护甲、背包（逐堆 inventory 与按名字计数 counts）、附近实体',
    returns: '{position:{x,y,z}, health, food, saturation, experience, '
      + 'time:{timeOfDay,isDay}, inventory:[{name,count,slot}], counts, empty_slots, '
      + 'held_item:{name,count}|null, '
      + 'armor:{head,torso,legs,feet}, vehicle:{name,position}|null, '
      + 'entities:[{name,kind,distance,position}], '
      + 'players_online:[{name,ping,position,distance}]}',
  },
  env_snapshot: {
    op: EnvSnapshotOp, timeout: 5, args: { mode: 'string?' },
    scriptable: false,
    brief: '八块结构化环境读数，普通脚本用不到',
    returns: '{meta:{snapshot_id,captured_at,world_tick,dimension,completeness,mode}, '
      + 'agent:{position,velocity,yaw,pitch,onGround,isInWater,isInLava,health,food,'
      + 'saturation,experience,gameMode,movement_state,ground_distance,vehicle}, '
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
      + 'extras:{effects,boss_bars,chat,farm,'
      + 'village:{center,radius,distance,inside,score,members},wide,commands}}',
  },
  goto: {
    op: GotoOp, timeout: 10,
    args: { x: 'number', y: 'number', z: 'number', range: 'number?', timeoutMs: 'number?',
            position: 'object?' },
    brief: '走到坐标旁',
    returns: "{position:{x,y,z}}",
  },
  dig: {
    op: DigOp, timeout: 15,
    args: { x: 'number', y: 'number', z: 'number', position: 'object?' },
    brief: '挖掉一格',
    returns: "{item, attempts, position}",
  },
  place: {
    op: PlaceOp, timeout: 25,
    args: { x: 'number', y: 'number', z: 'number', block: 'string',
            rel: 'boolean?', position: 'object?' },
    brief: '放方块；目标格有东西会先挖掉',
    returns: "{item, position, replaced}",
  },
  equip: {
    op: EquipOp, timeout: 8,
    args: { item: 'string', slot: 'string?' },
    brief: '穿护甲或拿到手上；slot 可选 head、chest、legs、feet、hand、off-hand',
    returns: "{item, slot}",
  },
  take_liquid: {
    op: TakeLiquidOp, timeout: 15,
    args: { liquid: 'string?', maxDistance: 'number?', item: 'string?',
            x: 'number?', y: 'number?', z: 'number?', position: 'object?' },
    brief: '就近装满一桶水或岩浆',
    returns: "{item, count, liquid, position:{x,y,z}}",
  },
  use: {
    op: UseOp, timeout: 8,
    // 只传一个非数字值时 x 装的是实体名，与 look_at 同一套还原
    args: { x: 'number?', y: 'number?', z: 'number?', position: 'object?', name: 'string?' },
    brief: '右键方块、实体或手上的物品：门、奶牛、鸡蛋等',
    returns: "{action, target, position}",
  },
  attack: {
    op: AttackOp, timeout: 20,
    args: { name: 'string' },
    brief: '打 16 格内的目标，追近后持续攻击到目标倒下或到时限',
    returns: "{target, hits, switched, retreated, weapon, position}",
  },
  find_blocks: {
    op: FindBlocksOp, timeout: 8,
    args: { block: 'stringOrArray', count: 'number?', maxDistance: 'number?' },
    brief: '找最近的若干处目标方块，按距离升序',
    returns: "{found, item, position, count, positions:[{name,position,distance}], skipped}",
  },
  inspect: {
    op: InspectOp, timeout: 5,
    // position 可给一个点，也可给点的数组；数组一次最多查 32 格
    args: { x: 'number?', y: 'number?', z: 'number?', position: 'array?' },
    brief: '查一格或几格是什么方块、六面是什么、能不能放，放不上卡在哪',
    returns: "{count, truncated, cells:[{position, name, air, replaceable, hardness, "
      + "diggable, faces:{up,down,north,south,east,west}, support:[方向], placeable, "
      + "blockers:[{code, direction, block}], hint}]}",
  },
  scan_area: {
    op: ScanAreaOp, timeout: 15,
    // 对角坐标与 center + radius 二选一；闭区间，与 fill、dig_area 同口径
    args: { x1: 'number?', y1: 'number?', z1: 'number?', x2: 'number?', y2: 'number?',
            z2: 'number?', center: 'array?', radius: 'array?',
            mode: 'string?', block: 'string?', block_names: 'array?', position: 'array?' },
    brief: '扫一片长方体：mode 取 summary 只统计、sparse 列坐标、expect 用 block 核对缺口',
    returns: '{origin:{x,y,z}, size:{x,y,z}, volume, air, unloaded, complete, truncated, '
      + 'truncated_at:{x,y,z}, block_types, palette, blocks:[[dx,dy,dz,palette下标]], '
      + 'present, missing:[{x,y,z}], extra:[{position:{x,y,z}, name}]}',
  },
  voxel_snapshot: {
    op: VoxelSnapshotOp, timeout: 10,
    args: { radius: 'number?', height: 'number?' },
    // 返回体素 base64 体积大，只由 Python 端 view 的 handler 调用并渲染成图
    scriptable: false,
    brief: '体素视图，只有 view 工具用',
    returns: '{origin:{x,y,z}, size:{x,y,z}, palette:[名字], voxels:base64, '
      + 'shapeOf:[形状集下标], shapeSets:[[[x1,y1,z1,x2,y2,z2]]], '
      + 'camera:{position:{x,y,z}, view:{x,y,z}}}',
  },
  players: {
    op: PlayersOp, timeout: 5, args: {},
    brief: '列出在线玩家',
    returns: "{count, players:[名字]}",
  },
  look: {
    op: LookOp, timeout: 5,
    args: { yaw: 'number', pitch: 'number' },
    brief: '按角度转向',
    returns: "{}",
  },
  look_at: {
    op: LookAtOp, timeout: 5,
    // 坐标排在前面：摊开写 look_at(822, 74, -1383) 时按 x/y/z 自然对齐；
    // 只传一个玩家名时落到 x 上，由 LookAtOp 还原成 name
    args: { x: 'number?', y: 'number?', z: 'number?', name: 'string?', position: 'object?' },
    brief: '看向玩家或坐标',
    returns: "{}",
  },
  cancel: {
    op: CancelOp, timeout: 5, args: {}, needsBot: false,
    scriptable: false,
    brief: '中止正在跑的脚本',
    returns: "{}",
  },
  script: {
    op: ScriptOp, timeout: 300,
    args: { code: 'string', timeout: 'number?' },
    scriptable: false,
    brief: '写一段 JS 顺序做完多件事',
    returns: "{result, logs:[string]}",
  },
  chat: {
    op: ChatOp, timeout: 5,
    args: { text: 'string' },
    brief: '发一句游戏内聊天',
    returns: "{}",
  },
  command: {
    op: CommandOp, timeout: 10,
    args: { text: 'string' },
    brief: '执行服务器指令',
    returns: "{command, reply, replies:[string]}",
  },
  collect: {
    op: CollectOp, timeout: 30,
    args: { block: 'string', count: 'number?', maxDistance: 'number?', timeoutMs: 'number?' },
    brief: '找、走过去、挖、捡，成批采一种方块',
    returns: "{item, count, requested, picked, left, timedOut}",
  },
  goto_block: {
    op: GotoBlockOp, timeout: 30,
    args: { block: 'string?', maxDistance: 'number?', timeoutMs: 'number?',
            position: 'object?' },
    brief: '走到最近的某种方块旁',
    returns: "{item, position}",
  },
  explore: {
    op: ExploreOp, timeout: 120,
    args: { distance: 'number?', direction: 'number?' },
    brief: '朝一个方向走一段找地方',
    returns: "{travelled, position, bearing}",
  },
  craft: {
    op: CraftOp, timeout: 20,
    args: { item: 'string', count: 'number?' },
    brief: '合成物品，需要工作台会自己解决',
    returns: "{item, count}",
  },
  smelt: {
    op: SmeltOp, timeout: 30,
    args: { item: 'string', count: 'number?', fuel: 'string?' },
    brief: '烧炼，燃料不够会在回执里说明',
    returns: "{item, taken, remaining, stopped, cleared, fuel, fuelSource, fuelLeft, position}",
  },
  container: {
    op: ContainerOp, timeout: 15,
    args: { x: 'number', y: 'number', z: 'number', take: 'stringOrArray?',
            put: 'stringOrArray?', position: 'object?' },
    brief: '开箱子取放东西；开熔炉能看燃烧状态',
    returns: "{position, window, items:[{name,count}], taken, stored, full, missingTake, missingPut, "
      + "skippedTake:[{name,count,reason}], skippedPut:[{name,count,reason}], empty, "
      + "burning, fuelSeconds, input, fuel}",
  },
  enchant: {
    op: EnchantOp, timeout: 20,
    args: { x: 'number?', y: 'number?', z: 'number?', position: 'object?',
            item: 'string?', choice: 'number?' },
    brief: '用附魔台给物品附魔，消耗青金石与经验等级；不传 choice 挑等级最高的一档',
    returns: "{item, choice, level, enchantments:[{level,enchant}], position}",
  },
  anvil: {
    op: AnvilOp, timeout: 20,
    args: { item: 'string', with: 'string?', name: 'string?', x: 'number?', y: 'number?',
            z: 'number?', position: 'object?' },
    brief: '用铁砧修耐久、合并同名装备或改名，消耗经验等级',
    returns: "{item, with, name, cost, levelLeft, position}",
  },
  smith: {
    op: SmithOp, timeout: 20,
    args: { item: 'string', material: 'string?', template: 'string?', x: 'number?',
            y: 'number?', z: 'number?', position: 'object?' },
    brief: '在锻造台上升级装备，默认钻石装备换下界合金，要模板与锭',
    returns: "{item, from, material, position}",
  },
  trades: {
    op: TradesOp, timeout: 12,
    args: { x: 'number?', y: 'number?', z: 'number?', position: 'object?',
            maxDistance: 'number?' },
    brief: '看最近村民的交易项与实际价格',
    returns: "{position, profession, level, trades:[{index, give:[{name,count}], "
      + "get:{name,count}, uses, max, disabled}]}",
  },
  trade: {
    op: TradeOp, timeout: 20,
    args: { index: 'number?', want: 'string?', count: 'number?', x: 'number?', y: 'number?',
            z: 'number?', position: 'object?', maxDistance: 'number?' },
    brief: '和村民成交：给 index 序号或 want 想要的东西，count 默认 1',
    returns: "{index, count, gave:[{name,count}], got:{name,count}, uses_left, "
      + "profession, level, position}",
  },
  sleep: {
    op: SleepOp, timeout: 120, args: {},
    brief: '找空床睡到天亮；到时限没醒会说明还在睡',
    returns: "{position, cleared, sleeping}",
  },
  fish: {
    op: FishOp, timeout: 45, args: {},
    brief: '找 5x5、深 2 的水域，走到岸边钓一次鱼',
    returns: "{item, count}",
  },
  toss: {
    op: TossOp, timeout: 8,
    args: { item: 'string', count: 'number?' },
    brief: '把东西丢在脚下',
    returns: "{item, count}",
  },
  eat: {
    op: EatOp, timeout: 10, args: {},
    brief: '吃东西回饥饿',
    returns: "{item, food}",
  },
  read_sign: {
    op: ReadSignOp, timeout: 8,
    args: { x: 'number', y: 'number', z: 'number', position: 'object?' },
    brief: '读告示牌文字',
    returns: "{position, lines:[string]}",
  },
  scoreboard: {
    op: ScoreboardOp, timeout: 5, args: {},
    brief: '读计分板',
    returns: "{sidebar:[{name,value}], rows:[{board,name,value}]}",
  },
  follow: {
    op: FollowOp, timeout: 0,
    args: { name: 'string', range: 'number?' },
    brief: '持续跟着玩家走',
    returns: "{target, position}",
  },
  stop_follow: {
    op: StopFollowOp, timeout: 5, args: {}, needsBot: false,
    brief: '停止跟随',
    returns: "{target, position}",
  },
  mount: {
    op: MountOp, timeout: 30,
    args: { name: 'string?' },
    brief: '走到最近的载具旁坐上去，name 可选：boat、minecart、horse',
    returns: "{vehicle, position}",
  },
  dismount: {
    op: DismountOp, timeout: 10, args: {},
    brief: '从载具上下来',
    returns: "{vehicle, position}",
  },
  recipe: {
    op: RecipeOp, timeout: 8,
    args: { item: 'string', count: 'number?' },
    brief: '查做这件东西要哪些原料',
    returns: "{tree}",
  },
  till: {
    op: TillOp, timeout: 15, args: {},
    brief: '把 4 格内的草方块或土锄成耕地',
    returns: "{position}",
  },
  plant: {
    op: PlantOp, timeout: 15,
    args: { item: 'string', position: 'object?' },
    brief: '在 4 格内的空耕地上播种，也可指定耕地坐标',
    returns: "{item, position}",
  },
  sow: {
    op: SowOp, timeout: 30,
    args: { seed: 'string?', maxDistance: 'number?' },
    brief: '找地、锄开、种下，一步到位',
    returns: "{item, position}",
  },
  harvest: {
    op: HarvestOp, timeout: 30,
    args: { crop: 'string?', maxDistance: 'number?' },
    brief: '收成熟作物，掉落物一起捡',
    returns: "{item, count, picked, left}",
  },
  bonemeal: {
    op: BonemealOp, timeout: 15,
    args: { count: 'number?' },
    brief: '用骨粉催熟作物',
    returns: "{count, used, grown}",
  },
  breed: {
    op: BreedOp, timeout: 15,
    args: { animal: 'string?', item: 'string?' },
    brief: '喂两只同类动物繁殖',
    returns: "{target, item, count}",
  },
  fill: {
    op: FillOp, timeout: 30,
    args: { x1: 'number', y1: 'number', z1: 'number', x2: 'number', y2: 'number',
            z2: 'number', block: 'string', hollow: 'boolean?', rel: 'boolean?' },
    brief: '填一片长方体，最多 32 格',
    returns: "{item, count, placed, skipped, failed:[{x,y,z,reason}]}",
  },
  dig_area: {
    op: DigAreaOp, timeout: 40,
    args: { x1: 'number', y1: 'number', z1: 'number', x2: 'number', y2: 'number',
            z2: 'number', rel: 'boolean?' },
    brief: '清空一片长方体，最多 32 格',
    returns: "{dug, skipped, volume, failed:[{x,y,z,reason}]}",
  },
  place_many: {
    op: PlaceManyOp, timeout: 40,
    args: { block: 'string', points: 'array', rel: 'boolean?' },
    brief: '按坐标列表放方块，最多 24 格',
    returns: "{item, placed, skipped, failed:[{x,y,z,reason}]}",
  },
  pillar: {
    op: PillarOp, timeout: 20,
    args: { count: 'number?', block: 'string?' },
    brief: '边跳边垫脚往上走',
    returns: "{item, count, placed, height}",
  },
  pickup: {
    op: PickupOp, timeout: 20,
    args: { item: 'string?', maxDistance: 'number?' },
    brief: '捡地上的掉落物，背包满会先丢杂物',
    returns: "{item, count, picked, items:[{name,count}]}",
  },
  give_to_player: {
    op: GiveToPlayerOp, timeout: 30,
    args: { name: 'string', item: 'string', count: 'number?' },
    brief: '走到玩家身边把东西丢给他',
    returns: "{target, item, count, remaining}",
  },
  sneak: {
    op: SneakOp, timeout: 15,
    args: { count: 'number?' },
    brief: '原地蹲起，用来打招呼',
    returns: "{count, position}",
  },
  jump: {
    op: JumpOp, timeout: 15,
    args: { count: 'number?' },
    brief: '原地跳，用来庆祝或引起注意',
    returns: "{count, position}",
  },
  wait: {
    op: WaitOp, timeout: 25,
    args: { until: 'array', mode: 'string?', timeoutMs: 'number?', intervalMs: 'number?' },
    brief: '等某个条件成立再往下走',
    returns: "{met:[string], wanted, health, food, position}",
  },
};

// 参数类型的缩写：数字是常态，省掉不写，其余标出来
const TYPE_ABBR = {
  string: 'str', boolean: 'bool', object: 'obj', array: 'arr', stringOrArray: 'str|arr',
};

/**
 * 参数签名：相邻同类型合并成一组，`str?:name,item` 表示两个都可选字符串。
 * `number` 不标类型，省下的字用来放别的信息；可选数字标 `num?:`。
 */
function signatureOf(args) {
  const groups = [];
  for (const [key, declared] of Object.entries(args || {})) {
    if (key === 'timeoutMs') continue;
    const base = String(declared || '').replace(/\?$/, '');
    const optional = String(declared).endsWith('?');
    const label = base === 'number' && !optional
      ? '' : `${TYPE_ABBR[base] || 'num'}${optional ? '?' : ''}`;
    const last = groups[groups.length - 1];
    if (last && last.label === label) last.keys.push(key);
    else groups.push({ label, keys: [key] });
  }
  return groups
    .map(({ label, keys }) => (label ? `${label}:${keys.join(',')}` : keys.join(',')))
    .join(' ');
}

/** 返回结构的字段名：只列前几个，多的用 +N 交代，细节查 guidance。 */
function returnsOf(returns, limit = 5) {
  const text = String(returns || '').trim();
  const keys = [];
  const inner = text.startsWith('{') ? text.slice(1, text.lastIndexOf('}')) : '';
  let depth = 0;
  let buf = '';
  for (const ch of inner) {
    if (ch === '{' || ch === '[') depth += 1;
    if (ch === '}' || ch === ']') depth -= 1;
    if (ch === ',' && depth === 0) { keys.push(buf); buf = ''; continue; }
    buf += ch;
  }
  if (buf) keys.push(buf);
  const names = keys.map((row) => row.trim().split(/[:\s|]/)[0].replace(/[{}[\]]/g, ''))
    .filter(Boolean);
  if (!names.length) return '';
  if (names.length <= limit) return names.join(',');
  return `${names.slice(0, limit).join(',')},+${names.length - limit}`;
}

/** 全量 op 清单：脚本里可调的每个 op 的名称、参数、返回结构与用途，供模型逐轮查阅。 */
function catalog() {
  return Object.entries(OPS).map(([name, entry]) => ({
    name,
    args: { ...(entry.args || {}), timeoutMs: 'number?' },
    returns: entry.returns || '',
    signature: signatureOf(entry.args),
    ret: returnsOf(entry.returns),
    brief: entry.brief || '',
    scriptable: entry.scriptable !== false,
    timeout: entry.timeout || 0,
  }));
}

// 参数名的通用范围：越界值当场挡掉
const ARG_LIMITS = {
  x: [-30000000, 30000000], y: [-64, 320], z: [-30000000, 30000000],
  x1: [-30000000, 30000000], y1: [-64, 320], z1: [-30000000, 30000000],
  x2: [-30000000, 30000000], y2: [-64, 320], z2: [-30000000, 30000000],
  count: [1, 1000], range: [0, 64], maxDistance: [1, 128],
  radius: [1, 64], height: [1, 64], step: [1, 32], timeoutMs: [1, 600000],
};

// 声明类型的实际检查；数字也收能转成数字的字符串
const TYPE_CHECKS = {
  number: (value) => typeof value === 'number'
    || (typeof value === 'string' && value.trim() !== '' && Number.isFinite(Number(value))),
  string: (value) => typeof value === 'string',
  boolean: (value) => typeof value === 'boolean',
  array: (value) => Array.isArray(value) || (value !== null && typeof value === 'object'),
  object: (value) => value !== null && typeof value === 'object' && !Array.isArray(value),
  stringOrArray: (value) => typeof value === 'string'
    || (Array.isArray(value) && value.every((item) => typeof item === 'string')),
};
const TYPE_NAMES = {
  number: '数字', string: '字符串', boolean: '布尔值', array: '数组或对象', object: '对象',
  stringOrArray: '字符串或字符串数组',
};

// 坐标键允许点对象，具体坐标由 pointOf 解析
const COORD_KEYS = new Set(['x', 'y', 'z', 'x1', 'y1', 'z1', 'x2', 'y2', 'z2']);

// 取值固定几个的枚举参数
const ENUM_ARGS = {
  wait: { mode: ['any', 'all'] },
  equip: { slot: ['head', 'chest', 'legs', 'feet', 'hand', 'off-hand'] },
};

// 整段传上一个 op 的返回结构时，这些只读字段放行
const RESULT_FIELDS = ['found', 'item', 'headline', 'count', 'skipped'];

// 所有 op 都认的超时参数：毫秒，覆盖声明的 timeout
const UNIVERSAL_ARGS = ['timeoutMs'];

// 摊开传参时只给一个值，这个值装的是实体名而不是 x 坐标
const LONE_NAME_OPS = new Set(['look_at', 'use']);

/** 调 op 前的参数校验：不认识的键、类型不对与越界的数字都报出来。 */
function validateArgs(name, args) {
  const entry = OPS[name];
  if (!entry) return null;
  const declaredArgs = { ...(entry.args || {}) };
  for (const key of UNIVERSAL_ARGS) {
    if (!(key in declaredArgs)) declaredArgs[key] = 'number?';
  }
  const declared = Object.keys(declaredArgs);
  // 位置传参多出来的值：这些值没有参数名可绑，直接拒掉
  const extra = Array.isArray(args && args.__extra) ? args.__extra : [];
  if (extra.length) {
    return { ok: false, code: 'bad_args',
      reason: `${name} 只收 ${declared.join('、')}，多给了 ${extra.map((item) => JSON.stringify(item)).join('、')}` };
  }
  const given = Object.keys(args || {});
  const acceptsResult = declared.includes('position');
  const unknown = given.filter((key) => key !== 'aside' && key !== '__extra'
    && !declared.includes(key)
    && !(acceptsResult && RESULT_FIELDS.includes(key)));
  if (unknown.length) {
    return { ok: false, code: 'bad_args',
      reason: `${name} 没有参数 ${unknown.join('、')}；可用参数：${declared.join('、') || '无'}` };
  }
  // look_at 与 use 摊开只传一个非数字值时，x 装的是实体名
  const lone = LONE_NAME_OPS.has(name) ? loneValue(args) : undefined;
  const loneIsName = lone !== undefined && !Number.isFinite(Number(lone));
  for (const [key, value] of Object.entries(args || {})) {
    if (key === 'aside' || key === '__extra' || value === undefined || value === null) continue;
    const declaredType = loneIsName && key === 'x' ? 'string' : declaredArgs[key];
    const type = String(declaredType || '').replace(/\?$/, '');
    const check = TYPE_CHECKS[type];
    const isPoint = COORD_KEYS.has(key) && value !== null
      && typeof value === 'object' && !Array.isArray(value);
    if (check && !check(value) && !isPoint) {
      return { ok: false, code: 'bad_args',
        reason: `${name} 的 ${key} 要是${TYPE_NAMES[type]}，收到 ${JSON.stringify(value)}` };
    }
    const limit = ARG_LIMITS[key];
    const numeric = typeof value === 'number' ? value : Number(value);
    if (limit && Number.isFinite(numeric)
        && (numeric < limit[0] || numeric > limit[1])) {
      return { ok: false, code: 'bad_args',
        reason: `${name} 的 ${key} 超出范围：${limit[0]} 到 ${limit[1]}，收到 ${numeric}` };
    }
  }
  const enums = ENUM_ARGS[name] || {};
  for (const [key, allowed] of Object.entries(enums)) {
    const value = (args || {})[key];
    if (value !== undefined && !allowed.includes(value)) {
      return { ok: false, code: 'bad_args',
        reason: `${name} 的 ${key} 只支持 ${allowed.join('/')}，收到 ${JSON.stringify(value)}` };
    }
  }
  // wait 的条件在提交时先编译一遍，类型与路径的错误当场报出
  if (name === 'wait') {
    const until = (args || {}).until;
    const list = Array.isArray(until) ? until : (until ? [until] : []);
    if (!list.length) {
      return { ok: false, code: 'bad_args',
        reason: 'wait 要至少给一个条件：until: [{type:"daytime", value:true}]' };
    }
    for (const condition of list) {
      const one = compile(condition);
      if (!one.ok) return { ok: false, code: 'bad_args', reason: one.reason };
    }
  }
  return null;
}

/** 按名字造一个 op 实例；名字未登记返回 null。 */
function createOp(name, ctx, args, options) {
  const entry = OPS[name];
  if (!entry) return null;
  const opts = options || {};
  // 预算的唯一来源：调用方显式给的 > 模型传的 timeoutMs > 声明的 timeout
  const asked = Number(args && args.timeoutMs);
  const declared = entry.timeout ? entry.timeout * 1000 : 0;
  const timeoutMs = opts.timeoutMs !== undefined ? opts.timeoutMs
    : (Number.isFinite(asked) && asked > 0 ? asked : declared);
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
  const instance = createOp(op, ctx, args, opts);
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
  const result = instance.toResult();
  // 底层抛的英文错误换成说得清的提示；参数错误已在上面拦掉，不受影响
  if (result.ok === false) result.reason = explainError(result.reason);
  return result;
}

module.exports = { OPS, catalog, createOp, call, validateArgs };