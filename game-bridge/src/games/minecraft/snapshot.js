'use strict';

/** 环境快照：自身、世界、实体、方块、背包、交互、导航、风险八块。 */

const { Vec3 } = require('vec3');
const { isEdible, LOW_OXYGEN } = require('./util');
const perception = require('./perception');
const { villageOf } = require('./village');

// 敌对名单只在 perception 维护，这里引用不复制

// 威胁分级：高为爆炸与远程，中为近战
const THREAT_HIGH = new Set(['creeper', 'skeleton', 'stray', 'bogged', 'witch', 'pillager',
  'blaze', 'ghast', 'warden', 'wither_skeleton']);
const THREAT_MEDIUM = new Set(['zombie', 'husk', 'drowned', 'spider', 'cave_spider',
  'enderman', 'piglin', 'piglin_brute', 'zombified_piglin', 'hoglin', 'zoglin', 'vex',
  'shulker', 'guardian', 'elder_guardian', 'slime', 'magma_cube', 'phantom', 'silverfish',
  'endermite', 'ravager', 'vindicator']);

const INTERACT_BLOCKS = new Set((
  'chest trapped_chest barrel ender_chest crafting_table furnace blast_furnace smoker '
  + 'anvil enchanting_table brewing_stand beacon bed respawn_anchor bell campfire '
  + 'soul_campfire lectern composter stonecutter grindstone loom cartography_table '
  + 'fletching_table smithing_table smoker'
).split(' '));
const DOOR_BLOCKS = /_(door|trapdoor|gate)$/;
const TORCH_BLOCKS = /torch$/;
const BUILDING_BLOCKS = /^(dirt|cobblestone|stone|oak_planks|spruce_planks|birch_planks|sand|gravel|netherrack)$/;
const WEAPON_BLOCKS = /_(sword|axe)$/;

// 周边方块扫描缓存，毫秒
const BLOCKS_CACHE_MS = 3000;
let blocksCache = { bot: null, key: '', at: 0, value: null };
let counter = 0;

function posOf(entity) {
  const p = entity && entity.position;
  if (!p) return null;
  return { x: round(p.x), y: round(p.y), z: round(p.z) };
}

function round(value) {
  return Math.round(Number(value || 0) * 10) / 10;
}

function solid(block) {
  return Boolean(block && block.boundingBox !== 'empty');
}

function distanceTo(bot, position) {
  const here = bot.entity && bot.entity.position;
  if (!here || !position) return null;
  return Math.round(here.distanceTo(position) * 100) / 100;
}

/** 相对坐标：以自身为原点，北为 -z。 */
function relative(bot, position) {
  const here = bot.entity && bot.entity.position;
  if (!here || !position) return null;
  return { x: round(position.x - here.x), y: round(position.y - here.y),
    z: round(position.z - here.z) };
}

function agentState(bot) {
  const entity = bot.entity || {};
  const velocity = entity.velocity || {};
  const horizontal = Math.hypot(velocity.x || 0, velocity.z || 0);
  const vertical = velocity.y || 0;
  const ground = groundDistance(bot);
  // 离地 0 格按落地处理
  const grounded = entity.onGround === true || ground === 0;
  const state = entity.isInWater || entity.isInLava ? 'swimming'
    : grounded ? (horizontal > 0.05 ? 'walking' : 'idle')
      : vertical > 0.1 ? 'jumping' : 'falling';
  return {
    position: posOf(entity),
    velocity: { x: round(velocity.x), y: round(velocity.y), z: round(velocity.z) },
    yaw: entity.yaw === undefined ? null : Math.round((entity.yaw * 180) / Math.PI),
    pitch: entity.pitch === undefined ? null : Math.round((entity.pitch * 180) / Math.PI),
    onGround: typeof entity.onGround === 'boolean' ? entity.onGround : null,
    isInWater: typeof entity.isInWater === 'boolean' ? entity.isInWater : null,
    isInLava: typeof entity.isInLava === 'boolean' ? entity.isInLava : null,
    isClimbing: typeof entity.isCollidedHorizontally === 'boolean'
      ? Boolean(entity.isCollidedHorizontally && entity.isInWater) : null,
    isFlying: Boolean(entity.flying),
    health: typeof bot.health === 'number' ? round(bot.health) : null,
    food: typeof bot.food === 'number' ? round(bot.food) : null,
    saturation: typeof bot.foodSaturation === 'number' ? round(bot.foodSaturation) : null,
    // 陆地上没有氧气条，省略该字段
    ...(typeof bot.oxygenLevel === 'number' ? { oxygenLevel: bot.oxygenLevel } : {}),
    experience: bot.experience
      ? { level: bot.experience.level || 0, points: bot.experience.points || 0 } : null,
    gameMode: (bot.game && bot.game.gameMode) || null,
    movement_state: state,
    ground_distance: ground,
    vehicle: bot.vehicle
      ? { name: bot.vehicle.name || '', position: posOf(bot.vehicle) }
      : null,
  };
}

/** 向下的第一个可站立面，最多看 8 格；下方未加载返回 null。 */
function groundDistance(bot) {
  const here = bot.entity && bot.entity.position;
  if (!here) return null;
  for (let drop = 1; drop <= 8; drop += 1) {
    const block = bot.blockAt(here.offset(0, -drop, 0));
    if (block === null) return null;
    if (solid(block)) return drop - 1;
  }
  return 8;
}

function worldState(bot) {
  const time = bot.time || {};
  return {
    dimension: (bot.game && bot.game.dimension) || null,
    time: {
      age: Number.isFinite(time.age) ? time.age : null,
      timeOfDay: Number.isFinite(time.timeOfDay) ? time.timeOfDay : null,
      isDay: Number.isFinite(time.timeOfDay) ? time.timeOfDay < 13000 : null,
    },
    weather: {
      rain: typeof bot.isRaining === 'boolean' ? bot.isRaining : null,
      thunder: typeof bot.thunderState === 'number' ? bot.thunderState > 0 : null,
    },
    gameMode: (bot.game && bot.game.gameMode) || null,
    difficulty: (bot.game && bot.game.difficulty) || null,
  };
}

function threatOf(name) {
  const key = String(name || '').toLowerCase();
  if (THREAT_HIGH.has(key)) return 'high';
  if (THREAT_MEDIUM.has(key)) return 'medium';
  return 'none';
}

/** 附近实体：盯着她的、敌对的与叫得出名字的在前，其余按距离。 */
function nearbyEntities(bot, radius = 24) {
  const out = [];
  const here = bot.entity && bot.entity.position;
  if (!here || !bot.entities) return out;
  for (const entity of Object.values(bot.entities)) {
    if (!entity || entity === bot.entity || !entity.position) continue;
    const distance = here.distanceTo(entity.position);
    if (distance > radius) continue;
    const name = entity.username || entity.name || String(entity.type || '');
    out.push({
      id: entity.id,
      type: entity.type || null,
      name,
      display_name: entity.username || entity.displayName || null,
      position: posOf(entity),
      relative_position: relative(bot, entity.position),
      distance: Math.round(distance * 100) / 100,
      velocity: entity.velocity ? {
        x: round(entity.velocity.x), y: round(entity.velocity.y), z: round(entity.velocity.z),
      } : null,
      health: typeof entity.health === 'number' ? entity.health : null,
      isHostile: perception.isHostile(entity.name),
      targeting_me: Boolean(entity.target && entity.target === bot.entity),
      threat_level: threatOf(entity.name),
      isAlive: entity.isValid === undefined ? null : Boolean(entity.isValid),
      visible: typeof bot.canSeeEntity === 'function' ? Boolean(bot.canSeeEntity(entity)) : null,
    });
  }
  const rank = (row) => {
    if (row.targeting_me) return 0;
    if (row.isHostile) return 1;
    return row.display_name ? 2 : 3;
  };
  out.sort((left, right) => rank(left) - rank(right) || left.distance - right.distance);
  return out.slice(0, 12);
}

// 一格的移动可达性符号
const GLYPH = {
  YOU: '@', FLAT: '.', STEP_UP: '^', STEP_DOWN: ',', DROP: 'v',
  WALL: '#', WATER: '~', HAZARD: '!', CAUTION: 'x', TREE: 'T', UNLOADED: '?',
};
const WALKABLE_GLYPHS = new Set([GLYPH.FLAT, GLYPH.STEP_UP, GLYPH.STEP_DOWN]);
const GLYPH_LEGEND = '@ 你 | . 平地 | ^ 上一级 | , 下 1-2 格 | v 掉落 3 格以上 | # 挡住 '
  + '| ~ 水 | ! 岩浆或伤害方块 | x 危险邻格 | T 树 | ? 未加载';
// 脚下方 1 格内没有可站面时，向下最多看这么深
const DROP_DEPTH = 3;

/** 从 fromY+1 向下到 fromY-DROP_DEPTH 找第一处脚、头都放得下的站立面。 */
function standingYAt(bot, x, fromY, z) {
  for (let y = fromY + 1; y >= fromY - DROP_DEPTH; y -= 1) {
    const floor = bot.blockAt(new Vec3(x, y - 1, z));
    const legs = bot.blockAt(new Vec3(x, y, z));
    const head = bot.blockAt(new Vec3(x, y + 1, z));
    if (!floor || !legs || !head) return { unloaded: true };
    if (solid(floor) && !solid(legs) && !solid(head)) {
      return { unloaded: false, y, floor: floor.name };
    }
  }
  return { unloaded: false, y: null, floor: null };
}

/** 一格的符号与数值：在脚高竖直带里找站面，按高差分档。 */
function columnAt(bot, x, feetY, z) {
  const legs = bot.blockAt(new Vec3(x, feetY, z));
  const head = bot.blockAt(new Vec3(x, feetY + 1, z));
  if (!legs || !head) {
    return { glyph: GLYPH.UNLOADED, surface: null, ground_y: null, hazard: 'unloaded' };
  }
  const legSem = perception.blockSemantics(legs.name);
  const headSem = perception.blockSemantics(head.name);
  const hazard = legSem.hazard || headSem.hazard;
  if (hazard) return { glyph: GLYPH.HAZARD, surface: null, ground_y: null, hazard };
  if (legSem.water || headSem.water) {
    return { glyph: GLYPH.WATER, surface: null, ground_y: null, hazard: null };
  }
  const spot = standingYAt(bot, x, feetY, z);
  if (spot.unloaded) {
    return { glyph: GLYPH.UNLOADED, surface: null, ground_y: null, hazard: 'unloaded' };
  }
  if (spot.y === null) {
    const free = !solid(legs) && !solid(head);
    const tree = legSem.tree || headSem.tree;
    // 身位放得下却没有站面是坑；放不下是墙或树
    return { glyph: free ? GLYPH.DROP : (tree ? GLYPH.TREE : GLYPH.WALL),
      surface: null, ground_y: null, hazard: null };
  }
  const delta = spot.y - feetY;
  const glyph = delta >= 2 ? GLYPH.WALL
    : delta === 1 ? GLYPH.STEP_UP
      : delta === 0 ? GLYPH.FLAT
        : delta >= -2 ? GLYPH.STEP_DOWN : GLYPH.DROP;
  return { glyph, surface: spot.floor, ground_y: spot.y, hazard: null };
}

/** 岩浆与伤害方块的邻格标成缓冲，让模型绕开边缘。 */
function inflateHazards(grid) {
  const size = grid.length;
  const near = [];
  for (let r = 0; r < size; r += 1) {
    for (let c = 0; c < size; c += 1) {
      if (grid[r][c].glyph !== GLYPH.HAZARD) continue;
      for (let dr = -1; dr <= 1; dr += 1) {
        for (let dc = -1; dc <= 1; dc += 1) {
          const nr = r + dr;
          const nc = c + dc;
          if (nr >= 0 && nr < size && nc >= 0 && nc < size) near.push([nr, nc]);
        }
      }
    }
  }
  for (const [r, c] of near) {
    if (WALKABLE_GLYPHS.has(grid[r][c].glyph)) grid[r][c].glyph = GLYPH.CAUTION;
  }
}

/** 局部网格：以自身为中心、北在上的方格字符图，cells 是同序的逐格数值。 */
function localGrid(bot, radius = 8) {
  const here = bot.entity && bot.entity.position ? bot.entity.position.floored() : null;
  if (!here) return null;
  const reach = Math.min(12, Math.max(1, Number(radius) || 8));
  const size = reach * 2 + 1;
  const grid = [];
  for (let dz = -reach; dz <= reach; dz += 1) {
    const row = [];
    for (let dx = -reach; dx <= reach; dx += 1) {
      // 中心格仍取一次脚下读数，供「脚下是什么」用
      row.push(dx === 0 && dz === 0
        ? { ...columnAt(bot, here.x, here.y, here.z), glyph: GLYPH.YOU }
        : columnAt(bot, here.x + dx, here.y, here.z + dz));
    }
    grid.push(row);
  }
  inflateHazards(grid);
  const cells = [];
  for (let r = 0; r < size; r += 1) {
    for (let c = 0; c < size; c += 1) {
      const cell = grid[r][c];
      cells.push({
        offset: [c - reach, r - reach],
        glyph: cell.glyph,
        walkable: WALKABLE_GLYPHS.has(cell.glyph),
        surface: cell.surface,
        ground_y: cell.ground_y,
        hazard: cell.hazard,
      });
    }
  }
  return {
    radius: reach,
    feet_y: here.y,
    rows: grid.map((row) => row.map((cell) => cell.glyph).join(' ')),
    legend: GLYPH_LEGEND,
    cells,
  };
}

// 周边资源方块按 8 格网格缓存 5 秒
const BLOCK_CACHE_MS = 5000;
let blockCache = { bot: null, key: '', at: 0, value: null };

/** 周边资源与交互方块：只列当前行动相关的几类。 */
function nearbyBlocks(bot, radius = 16) {
  const here = bot.entity && bot.entity.position;
  if (!here) return null;
  const key = `${Math.floor(here.x / 8)},${Math.floor(here.z / 8)},${radius}`;
  if (blockCache.bot === bot && blockCache.key === key
      && Date.now() - blockCache.at < BLOCK_CACHE_MS) {
    return blockCache.value;
  }
  const pick = (matching, count, maxDistance = radius) => {
    try {
      const found = bot.findBlocks({ matching, maxDistance, count }) || [];
      return found.map((position) => {
        const block = bot.blockAt(position);
        const sem = perception.blockSemantics(block && block.name);
        const liquid = sem.water || sem.lava;
        return {
          name: block ? block.name : null,
          position: posOf(block),
          relative_position: relative(bot, position),
          distance: distanceTo(bot, position),
          diggable: block && !liquid && typeof bot.canDigBlock === 'function'
            ? safeCanDig(bot, block) : (block ? false : null),
        };
      }).filter((item, index, list) => item.name
        && list.findIndex((other) => other.name === item.name) === index);
    } catch (error) {
      return [];
    }
  };
  const logs = pick((block) => /_(log|wood)$/.test(block.name), 6);
  const ores = pick((block) => /_ore$/.test(block.name), 8);
  const interact = pick((block) => INTERACT_BLOCKS.has(block.name)
    || DOOR_BLOCKS.test(block.name) || TORCH_BLOCKS.test(block.name), 8, 12);
  const water = pick((block) => block.name.includes('water'), 2, 8);
  const lava = pick((block) => block.name.includes('lava'), 2, 8);
  const value = {
    resources: { logs, ores, water, lava },
    interactables: interact,
  };
  blockCache = { bot, key, at: Date.now(), value };
  return value;
}

function safeCanDig(bot, block) {
  try {
    return Boolean(bot.canDigBlock(block));
  } catch (error) {
    return null;
  }
}

/** 主背包空位数；slots 含合成格、护甲与副手。 */
function emptySlotCount(bot) {
  const inventory = bot && bot.inventory;
  if (!inventory || typeof inventory.emptySlotCount !== 'function') return null;
  return inventory.emptySlotCount();
}

function inventoryState(bot) {
  const items = (bot.inventory && bot.inventory.items()) || [];
  const held = bot.heldItem || null;
  const grouped = new Map();
  for (const item of items) {
    const row = grouped.get(item.name)
      || { name: item.name, count: 0, slots: [], durability: [] };
    row.count += item.count;
    row.slots.push(item.slot);
    const durability = perception.itemDurability(item);
    if (durability) row.durability.push({ slot: item.slot, ...durability });
    grouped.set(item.name, row);
  }
  const list = [...grouped.values()].sort((left, right) => right.count - left.count);
  const emptySlots = emptySlotCount(bot);
  return {
    held_item: held ? { name: held.name, count: held.count,
      durability: perception.itemDurability(held) } : null,
    armor: perception.armorState(bot),
    items: list,
    total_empty_slots: emptySlots,
    full: emptySlots === null ? null : emptySlots === 0,
    has_pickaxe: items.some((item) => item.name.includes('pickaxe')),
    has_weapon: items.some((item) => WEAPON_BLOCKS.test(item.name)),
    has_food: items.some((item) => isEdible(item)),
    has_torch: items.some((item) => TORCH_BLOCKS.test(item.name)),
    has_building_blocks: items.some((item) => BUILDING_BLOCKS.test(item.name)),
  };
}

function interactionState(bot) {
  const lookingBlock = typeof bot.blockAtCursor === 'function'
    ? safeCall(() => bot.blockAtCursor(5)) : null;
  const lookingEntity = typeof bot.entityAtCursor === 'function'
    ? safeCall(() => bot.entityAtCursor(5)) : null;
  return {
    looking_at: lookingBlock ? {
      type: 'block', name: lookingBlock.name, position: posOf(lookingBlock),
      distance: distanceTo(bot, lookingBlock.position),
    } : (lookingEntity ? {
      type: 'entity', name: lookingEntity.username || lookingEntity.name,
      position: posOf(lookingEntity), distance: distanceTo(bot, lookingEntity.position),
    } : null),
    can_interact: Boolean(bot.currentWindow || lookingBlock),
    can_dig: lookingBlock ? safeCanDig(bot, lookingBlock) : null,
    current_window: bot.currentWindow ? (bot.currentWindow.type || 'open') : null,
    target_dig_block: bot.targetDigBlock
      ? { name: bot.targetDigBlock.name, position: posOf(bot.targetDigBlock) } : null,
  };
}

function safeCall(fn) {
  try {
    return fn();
  } catch (error) {
    return null;
  }
}

function navigationState(bot) {
  const pathfinder = bot.pathfinder || null;
  const path = pathfinder && Array.isArray(pathfinder.path) ? pathfinder.path : null;
  const here = bot.entity && bot.entity.position;
  const ahead = here && typeof bot.entity.yaw === 'number'
    ? columnAt(bot, Math.floor(here.x - Math.sin(bot.entity.yaw)), Math.floor(here.y),
      Math.floor(here.z - Math.cos(bot.entity.yaw)))
    : null;
  return {
    status: bot.pathfinder && pathfinder.goal ? 'moving' : 'idle',
    goal: pathfinder && pathfinder.goal && pathfinder.goal.constructor
      ? { type: pathfinder.goal.constructor.name || 'goal' } : null,
    path: {
      available: Boolean(pathfinder && pathfinder.goal),
      active: Boolean(path && path.length),
      remaining_nodes: path ? path.length : null,
      next_position: path && path.length ? posOf({ position: path[0] }) : null,
    },
    // 前方一格与她脚下同高处的符号，与地形网格同源
    ahead_affordance: ahead ? ahead.glyph : null,
    can_move_forward: ahead
      ? ahead.glyph === GLYPH.FLAT || ahead.glyph === GLYPH.STEP_DOWN : null,
    can_jump: ahead ? ahead.glyph === GLYPH.STEP_UP : null,
    can_swim: ahead ? ahead.glyph === GLYPH.WATER : null,
  };
}

/** 风险：环境伤害、敌对生物与生存数值，附带两个动作结论。 */
function hazards(bot, agent, entities) {
  const blockNameAt = (dx, dy, dz) => {
    const block = bot.blockAt(bot.entity.position.offset(dx, dy, dz));
    return block ? block.name : null;
  };
  const feetName = blockNameAt(0, 0, 0);
  const feet = perception.blockSemantics(feetName);
  const list = [];
  if (feet.hazard) list.push({ type: feet.hazard, severity: 'high', source: feetName });
  if (typeof agent.oxygenLevel === 'number' && agent.oxygenLevel <= LOW_OXYGEN
      && agent.isInWater) {
    list.push({ type: 'drowning', severity: 'high', source: 'oxygen' });
  }
  const drop = agent.ground_distance;
  if (drop !== null && drop >= 4) {
    list.push({ type: 'fall', severity: drop >= 6 ? 'high' : 'medium', distance: drop });
  }
  const hostile = (entities || []).find((entity) => entity.isHostile
    && entity.threat_level === 'high');
  if (hostile) {
    list.push({ type: 'hostile_nearby', severity: 'high', source: hostile.name,
      distance: hostile.distance });
  }
  if (agent.health !== null && agent.health <= 8) {
    list.push({ type: 'low_health', severity: 'high', source: 'health' });
  }
  if (agent.food !== null && agent.food <= 6) {
    list.push({ type: 'starvation', severity: 'medium', source: 'food' });
  }
  const head = bot.blockAt(bot.entity.position.offset(0, 1, 0));
  if (head && solid(head)) {
    list.push({ type: 'suffocation', severity: 'high', source: head.name });
  }
  const severe = list.some((item) => item.severity === 'high');
  return {
    hazards: list,
    safe_to_move: !severe && list.every((item) => item.type !== 'lava'),
    safe_to_combat: !list.some((item) => item.type === 'low_health' || item.type === 'lava'),
  };
}

/** 局部网格与周边资源，按位置与模式缓存。 */
function blocksState(bot, level) {
  const here = bot.entity.position.floored();
  const key = here ? `${here.x},${here.y},${here.z},${level}` : '';
  if (blocksCache.bot === bot && blocksCache.key === key
      && Date.now() - blocksCache.at < BLOCKS_CACHE_MS) {
    return blocksCache.value;
  }
  const value = {
    local: localGrid(bot, level === 'full' ? 12 : 8),
    nearby: nearbyBlocks(bot, level === 'full' ? 24 : 16),
  };
  blocksCache = { bot, key, at: Date.now(), value };
  return value;
}

/** 一次完整的环境观测；`mode` 取 lite / standard / full。 */
function envSnapshot(bot, ctx, mode = 'standard') {
  const level = ['lite', 'standard', 'full'].includes(mode) ? mode : 'standard';
  if (!bot || !bot.entity || !bot.entity.position) {
    return {
      meta: { snapshot_id: (counter += 1), captured_at: Date.now(), world_tick: null,
        dimension: null, completeness: 'unavailable', mode: level },
      agent: null, world: null, entities: [],
      hazards: { hazards: [], safe_to_move: null, safe_to_combat: null },
    };
  }
  const agent = agentState(bot);
  const world = worldState(bot);
  const entities = nearbyEntities(bot, level === 'lite' ? 16 : 24);
  const risk = hazards(bot, agent, entities);
  const value = {
    meta: {
      snapshot_id: (counter += 1),
      captured_at: Date.now(),
      world_tick: world.time.age,
      dimension: world.dimension,
      completeness: agent.ground_distance === null ? 'partial' : 'complete',
      mode: level,
    },
    agent,
    world,
    entities,
    hazards: risk,
  };
  if (level === 'standard' || level === 'full') {
    value.blocks = blocksState(bot, level);
    value.inventory = inventoryState(bot);
    value.interaction = interactionState(bot);
    value.navigation = navigationState(bot);
    value.extras = extrasOf(bot, ctx);
  }
  return value;
}

/** 八块之外的补充：药水、Boss、农事、广域画像与指令权限。 */
function extrasOf(bot, ctx) {
  const state = ctx && ctx.state ? ctx.state : null;
  return {
    effects: perception.selfEffects(bot),
    boss_bars: perception.bossBars(bot),
    chat: state && Array.isArray(state.chat) ? state.chat.slice(-5) : [],
    farm: perception.farmOf(bot),
    village: villageOf(bot),
    wide: perception.surveyOf(bot, 48, 4),
    commands: {
      enabled: Boolean(ctx && ctx.settings && ctx.settings.allow_commands),
      allowed: ctx && ctx.commandAccess ? ctx.commandAccess.allowed : null,
      reason: ctx && ctx.commandAccess ? ctx.commandAccess.reason : '',
    },
  };
}

module.exports = { envSnapshot };
