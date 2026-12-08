'use strict';

/** 环境快照：把 bot 的实时读数整理成 自身、世界、实体、方块、背包、交互、导航、风险 八块。 */

const { isEdible, LOW_OXYGEN } = require('./util');
const perception = require('./perception');
const { villageOf } = require('./village');

// 会主动打人的生物；与 reactions 的判定保持同一张名单
const HOSTILE_NAMES = new Set((
  'zombie husk drowned skeleton stray bogged creeper spider cave_spider witch '
  + 'pillager vindicator evoker illusioner ravager phantom slime magma_cube blaze '
  + 'ghast enderman endermite silverfish piglin piglin_brute zombified_piglin hoglin '
  + 'zoglin wither_skeleton guardian elder_guardian shulker vex warden breeze creaking'
).split(' '));

// 威胁分级：爆炸与远程先算高，近战算中，其余无
const THREAT_HIGH = new Set(['creeper', 'skeleton', 'stray', 'bogged', 'witch', 'pillager',
  'blaze', 'ghast', 'warden', 'wither_skeleton']);
const THREAT_MEDIUM = new Set(['zombie', 'husk', 'drowned', 'spider', 'cave_spider',
  'enderman', 'piglin', 'piglin_brute', 'zombified_piglin', 'hoglin', 'zoglin', 'vex',
  'shulker', 'guardian', 'elder_guardian', 'slime', 'magma_cube', 'phantom', 'silverfish',
  'endermite', 'ravager', 'vindicator']);

// 交互类方块：出现时值得单独列出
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

// 周边方块扫描：同一位置与模式 3 秒内复用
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

/** 自身状态：位置、朝向、生存数值与派生移动状态。 */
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
    // 陆地上没有氧气条，这个字段省掉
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

/** 世界状态：维度、时间、天气、模式与难度。 */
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

/** 附近实体：玩家、敌对生物与掉落物，带相对坐标与威胁分级。 */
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
      position: posOf(entity),
      relative_position: relative(bot, entity.position),
      distance: Math.round(distance * 100) / 100,
      velocity: entity.velocity ? {
        x: round(entity.velocity.x), y: round(entity.velocity.y), z: round(entity.velocity.z),
      } : null,
      health: typeof entity.health === 'number' ? entity.health : null,
      isHostile: HOSTILE_NAMES.has(String(entity.name || '').toLowerCase()),
      threat_level: threatOf(entity.name),
      isAlive: entity.isValid === undefined ? null : Boolean(entity.isValid),
      visible: typeof bot.canSeeEntity === 'function' ? Boolean(bot.canSeeEntity(entity)) : null,
    });
  }
  out.sort((left, right) => left.distance - right.distance);
  return out.slice(0, 12);
}

/** 局部网格：以自身为中心的方格，记录地面、净空与可通行性。 */
function localGrid(bot, radius = 2) {
  const here = bot.entity && bot.entity.position ? bot.entity.position.floored() : null;
  if (!here) return null;
  const cells = [];
  for (let dx = -radius; dx <= radius; dx += 1) {
    for (let dz = -radius; dz <= radius; dz += 1) {
      const column = groundBelow(bot, here.x + dx, here.y, here.z + dz);
      if (!column) {
        cells.push({ offset: [dx, dz], ground_y: null, surface: null,
          head_clearance: null, walkable: null, hazard: 'unloaded' });
        continue;
      }
      const headClearance = headClearanceAt(bot, here.x + dx, column.y + 1, here.z + dz);
      const hazard = hazardAt(bot, here.x + dx, column.y + 1, here.z + dz);
      cells.push({
        offset: [dx, dz],
        ground_y: column.y,
        surface: column.name,
        head_clearance: headClearance,
        walkable: hazard === null && headClearance >= 2,
        hazard,
      });
    }
  }
  return { radius, cells };
}

/** 从参考高度向下找第一个实体方块，最多 4 格。 */
function groundBelow(bot, x, y, z) {
  const Vec3 = require('vec3');
  for (let drop = 0; drop <= 4; drop += 1) {
    const block = bot.blockAt(new Vec3(x, y - drop, z));
    if (block === null) return null;
    if (solid(block)) return { y: block.position.y, name: block.name };
  }
  return null;
}

function headClearanceAt(bot, x, y, z) {
  const Vec3 = require('vec3');
  let clearance = 0;
  for (let lift = 0; lift < 3; lift += 1) {
    const block = bot.blockAt(new Vec3(x, y + lift, z));
    if (block === null || solid(block)) break;
    clearance += 1;
  }
  return clearance;
}

function hazardAt(bot, x, y, z) {
  const Vec3 = require('vec3');
  for (let lift = 0; lift <= 1; lift += 1) {
    const block = bot.blockAt(new Vec3(x, y + lift, z));
    if (!block) continue;
    if (block.name.includes('lava')) return 'lava';
    if (block.name === 'fire' || block.name === 'soul_fire') return 'fire';
    if (block.name.includes('cactus') || block.name.includes('magma')) return 'damage';
  }
  return null;
}

// 周边方块按 8 格粗粒度缓存 5 秒
const BLOCK_CACHE_MS = 5000;
let blockCache = { bot: null, key: '', at: 0, value: null };

/** 周边资源与交互方块：只列对当前行动有用的那几类。 */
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
        const liquid = Boolean(block && (block.name.includes('water')
          || block.name.includes('lava')));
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

/** 主背包空位按窗口范围数；slots 含合成格、护甲与副手。 */
function emptySlotCount(bot) {
  const inventory = bot && bot.inventory;
  if (!inventory || typeof inventory.emptySlotCount !== 'function') return null;
  return inventory.emptySlotCount();
}

/** 背包：手持、护甲、物品与常用前置条件。 */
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

/** 交互状态：准星指向、可挖掘与当前窗口。 */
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

/** 导航状态：当前动作、寻路目标与可通行判断。 */
function navigationState(bot) {
  const pathfinder = bot.pathfinder || null;
  const path = pathfinder && Array.isArray(pathfinder.path) ? pathfinder.path : null;
  const here = bot.entity && bot.entity.position;
  const facing = here && typeof bot.entity.yaw === 'number'
    ? here.offset(-Math.sin(bot.entity.yaw), 0, -Math.cos(bot.entity.yaw)) : null;
  const ahead = facing ? bot.blockAt(facing) : null;
  const aheadUp = facing ? bot.blockAt(facing.offset(0, 1, 0)) : null;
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
    can_move_forward: ahead ? !solid(ahead) && !solid(aheadUp) : null,
    can_jump: ahead && aheadUp ? solid(ahead) && !solid(aheadUp) : null,
    can_swim: ahead ? ahead.name.includes('water') : null,
  };
}

/** 风险：环境伤害、敌对生物与生存数值，附带两个动作结论。 */
function hazards(bot, agent, entities) {
  const blockNameAt = (dx, dy, dz) => {
    const block = bot.blockAt(bot.entity.position.offset(dx, dy, dz));
    return block ? block.name : null;
  };
  const feet = blockNameAt(0, 0, 0);
  const list = [];
  if ((feet || '').includes('lava')) list.push({ type: 'lava', severity: 'high', source: feet });
  if ((feet || '').includes('fire')) list.push({ type: 'fire', severity: 'high', source: feet });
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

/** 周边方块：同一位置与模式 3 秒内复用。 */
function blocksState(bot, level) {
  const here = bot.entity.position.floored();
  const key = here ? `${here.x},${here.y},${here.z},${level}` : '';
  if (blocksCache.bot === bot && blocksCache.key === key
      && Date.now() - blocksCache.at < BLOCKS_CACHE_MS) {
    return blocksCache.value;
  }
  const value = {
    local: localGrid(bot, level === 'full' ? 3 : 2),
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