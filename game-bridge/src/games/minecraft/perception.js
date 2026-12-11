'use strict';

/** 感知：状态缓存、各字段快照与聊天缓冲。只读 bot，不产生动作。 */

const { vecOf } = require('./util');
const { Vec3 } = require('vec3');

const CHAT_BUFFER = 30;

// 会主动攻击玩家的生物
const HOSTILE_NAMES = new Set((
  'zombie husk drowned skeleton stray bogged creeper spider cave_spider witch '
  + 'pillager vindicator evoker illusioner ravager phantom slime magma_cube blaze '
  + 'ghast enderman endermite silverfish piglin piglin_brute zombified_piglin hoglin '
  + 'zoglin wither_skeleton guardian elder_guardian shulker vex warden breeze creaking'
).split(' '));

/** 实体名是否敌对。名单只在这一处维护。 */
function isHostile(name) {
  return HOSTILE_NAMES.has(String(name || '').toLowerCase());
}

const CACTUS_OR_MAGMA = /cactus|magma/;
const TREE_OR_LEAF = /(_log|_wood)$|_leaves$|_sapling$/;

/** 方块名的语义：流体、危害类型与树木；hazard 取 lava、fire、damage 或 null。 */
function blockSemantics(name) {
  const key = String(name || '').toLowerCase();
  if (!key) return { water: false, lava: false, hazard: null, tree: false };
  const lava = key.includes('lava');
  const hazard = lava ? 'lava'
    : (key === 'fire' || key === 'soul_fire') ? 'fire'
      : CACTUS_OR_MAGMA.test(key) ? 'damage'
        : null;
  return { water: key.includes('water'), lava, hazard, tree: TREE_OR_LEAF.test(key) };
}

// 装备槽位：0 主手，1 头 2 胸 3 腿 4 脚，5 副手
const GEAR_SLOTS = [1, 2, 3, 4];

// 背包窗口里护甲的固定位置：5 头 6 胸 7 腿 8 脚
const ARMOR_WINDOW_SLOTS = [5, 6, 7, 8];

// 作物成熟的 age 阈值
const CROP_AGE = { wheat: 7, carrots: 7, potatoes: 7, beetroots: 3 };
const ANIMAL_KINDS = ('cow sheep pig chicken rabbit').split(' ');

// 农田扫描结果缓存 5 秒
const FARM_CACHE_MS = 5000;
let farmCache = { bot: null, at: 0, value: null };

/** 附近农田与畜牧概况：耕地数、空耕地、成熟作物与动物。 */
function farmOf(bot, radius = 12) {
  if (!bot || !bot.entity || !bot.entity.position) return null;
  const now = Date.now();
  if (farmCache.bot === bot && now - farmCache.at < FARM_CACHE_MS) return farmCache.value;
  const farmland = bot.findBlocks({
    matching: (block) => block && block.name === 'farmland',
    maxDistance: radius,
    count: 16,
  }) || [];
  let emptyFarmland = 0;
  for (const position of farmland) {
    const above = bot.blockAt(position.offset(0, 1, 0));
    // 作物碰撞箱为 empty，需以 air 判定空耕地
    if (above && above.name === 'air') emptyFarmland += 1;
  }
  const mature = [];
  for (const [name, maxAge] of Object.entries(CROP_AGE)) {
    const positions = bot.findBlocks({
      matching: (block) => block && block.name === name,
      maxDistance: radius,
      count: 16,
    }) || [];
    let count = 0;
    for (const position of positions) {
      const block = bot.blockAt(position);
      const age = Number(((block && block.getProperties()) || {}).age);
      if (Number.isFinite(age) && age >= maxAge - 1) count += 1;
    }
    if (count) mature.push({ name, count });
  }
  const animals = [];
  for (const kind of ANIMAL_KINDS) {
    const count = Object.values(bot.entities || {}).filter((entity) => entity
      && entity.name === kind && entity.position
      && bot.entity.position.distanceTo(entity.position) <= radius).length;
    if (count) animals.push({ name: kind, count });
  }
  const value = {
    farmland: farmland.length,
    empty_farmland: emptyFarmland,
    mature,
    animals,
  };
  farmCache = { bot, at: now, value };
  return value;
}

/** 指定距离内的敌对生物，按距离从近到远；origin 省略时以自己为中心。 */
function hostilesNear(bot, maxDistance = 16, origin) {
  const out = [];
  if (!bot || !bot.entity || !bot.entity.position) return out;
  const center = (origin && origin.position) || bot.entity.position;
  for (const entity of Object.values(bot.entities || {})) {
    if (!entity || entity === bot.entity || !entity.position) continue;
    if (!isHostile(entity.name)) continue;
    const distance = center.distanceTo(entity.position);
    if (distance > maxDistance) continue;
    out.push({ entity, name: entity.name, distance: Math.round(distance * 10) / 10 });
  }
  out.sort((left, right) => left.distance - right.distance);
  return out;
}

/** 广域粗看：按步长采样周围方块，不精确计数。 */
const SURVEY_CACHE_MS = 20000;
let surveyCache = { bot: null, key: '', at: 0, value: null };

function surveyOf(bot, radius = 48, step = 4) {
  if (!bot || !bot.entity || !bot.entity.position) return null;
  const center = bot.entity.position.floored();
  const reach = Math.min(64, Math.max(8, Number(radius) || 48));
  const stride = Math.min(16, Math.max(1, Number(step) || 4));
  const key = `${center.x},${center.y},${center.z},${reach},${stride}`;
  const now = Date.now();
  if (surveyCache.bot === bot && surveyCache.key === key
      && now - surveyCache.at < SURVEY_CACHE_MS) return surveyCache.value;

  const counts = new Map();
  let air = 0;
  let sampled = 0;
  const vertical = Math.min(reach, 24);
  for (let y = center.y - vertical; y <= center.y + vertical; y += stride) {
    for (let x = center.x - reach; x <= center.x + reach; x += stride) {
      for (let z = center.z - reach; z <= center.z + reach; z += stride) {
        const block = bot.blockAt(new Vec3(x, y, z));
        sampled += 1;
        if (!block) continue;
        if (block.boundingBox === 'empty') {
          air += 1;
          continue;
        }
        counts.set(block.name, (counts.get(block.name) || 0) + 1);
      }
    }
  }
  const sum = (predicate) => [...counts.entries()]
    .filter(([name]) => predicate(name))
    .reduce((total, [, count]) => total + count, 0);
  const value = {
    radius: reach,
    step: stride,
    sampled,
    air_ratio: sampled ? Math.round((air / sampled) * 100) / 100 : null,
    top: [...counts.entries()].sort((left, right) => right[1] - left[1])
      .slice(0, 8).map(([name, count]) => ({ name, count })),
    water: sum((name) => name.includes('water')),
    lava: sum((name) => name.includes('lava')),
    trees: sum((name) => /_(log|wood)$/.test(name)),
    crops: sum((name) => /^(wheat|carrots|potatoes|beetroots|.*_stem)$/.test(name)),
    farmland: sum((name) => name === 'farmland'),
    ores: [...counts.entries()].filter(([name]) => /_ore$/.test(name))
      .sort((left, right) => right[1] - left[1])
      .slice(0, 4).map(([name, count]) => ({ name, count })),
  };
  surveyCache = { bot, key, at: now, value };
  return value;
}

/** 生存相关的即时危险：脚下方块、敌对生物与身上装备。 */
function dangerOf(bot) {
  if (!bot || !bot.entity || !bot.entity.position) return null;
  const feet = bot.blockAt(bot.entity.position);
  const head = bot.blockAt(bot.entity.position.offset(0, 1, 0));
  const feetSem = blockSemantics(feet && feet.name);
  const headSem = blockSemantics(head && head.name);
  const hostiles = hostilesNear(bot, 16);
  const equipment = bot.entity.equipment || {};
  const gearName = (slot) => (equipment[slot] && equipment[slot].name) || '';
  return {
    inLava: feetSem.lava || headSem.lava,
    inWater: Boolean(bot.entity.isInWater || feetSem.water),
    oxygen: typeof bot.oxygenLevel === 'number' ? bot.oxygenLevel : null,
    onGround: Boolean(bot.entity.onGround),
    hostiles: hostiles.slice(0, 5).map(({ name, distance }) => ({ name, distance })),
    nearest_hostile: hostiles.length
      ? { name: hostiles[0].name, distance: hostiles[0].distance } : null,
    hand: gearName(0),
    armor: GEAR_SLOTS.map(gearName).filter(Boolean),
  };
}

function freshState() {
  return {
    position: null,
    health: 20,
    food: 20,
    inventory: [],
    entities: [],
    chat: [],
    errors: 0,
  };
}

function pushChat(state, name, message) {
  if (!state) return;
  state.chat.push({ name, message });
  if (state.chat.length > CHAT_BUFFER) {
    state.chat.splice(0, state.chat.length - CHAT_BUFFER);
  }
}

function nearbyEntities(bot) {
  if (!bot || !bot.entities) return [];
  const out = [];
  for (const entity of Object.values(bot.entities)) {
    if (!entity || entity === bot.entity) continue;
    const distance = entity.position && bot.entity
      ? bot.entity.position.distanceTo(entity.position) : null;
    // 实体表遍历成本低，半径取 24 格
    if (distance === null || distance > 24) continue;
    out.push({
      // 玩家实体的 name 恒为 'player'，真实名字在 username 里
      name: entity.username || entity.name || String(entity.type || '未知'),
      kind: entity.type === 'player' ? 'player' : 'mob',
      distance: Math.round(distance * 10) / 10,
      position: vecOf(entity),
    });
  }
  out.sort((a, b) => a.distance - b.distance);
  return out.slice(0, 10);
}

/** 物品剩余耐久；没有耐久上限的物品返回 null。 */
function itemDurability(item) {
  const max = Number(item && item.maxDurability) || 0;
  if (!max) return null;
  return { left: max - (Number(item.durabilityUsed) || 0), max };
}

function snapshotInventory(bot) {
  if (!bot || !bot.inventory) return [];
  return bot.inventory.items().map((item) => ({
    name: item.name, count: item.count, slot: item.slot,
    durability: itemDurability(item),
  }));
}

/** 背包按名字聚合计数：同名多堆合并为一个数。 */
function inventoryCounts(bot) {
  const counts = {};
  for (const item of (bot && bot.inventory && bot.inventory.items()) || []) {
    counts[item.name] = (counts[item.name] || 0) + item.count;
  }
  return counts;
}

/** 护甲取自背包窗口 5 到 8 格；equipment 下标是装备槽位，不能取名。 */
function armorState(bot) {
  const slots = (bot && bot.inventory && bot.inventory.slots) || [];
  const armorOfSlot = (slot) => {
    const item = slots[slot];
    if (!item) return null;
    return { name: item.name, durability: itemDurability(item) };
  };
  return { head: armorOfSlot(5), torso: armorOfSlot(6),
    legs: armorOfSlot(7), feet: armorOfSlot(8) };
}

/** 自身状态效果列表。 */
function selfEffects(bot) {
  if (!bot || !bot.entity || !bot.entity.effects) return [];
  return Object.values(bot.entity.effects).map((effect) => ({
    name: effect.name || String(effect.id),
    amplifier: effect.amplifier || 0,
    duration: Math.round(effect.duration || 0),
  }));
}

/** 在线玩家：名字、延迟、位置与距离。 */
function onlinePlayers(bot) {
  if (!bot || !bot.players) return [];
  return Object.keys(bot.players).filter((name) => name !== bot.username).map((name) => {
    const record = bot.players[name];
    const position = record.entity ? vecOf(record.entity) : null;
    const distance = record.entity && bot.entity
      ? Math.round(bot.entity.position.distanceTo(record.entity.position) * 10) / 10
      : null;
    return { name, ping: record.ping, position, distance };
  });
}

/** Boss 血条：标题与进度。 */
function bossBars(bot) {
  if (!bot || !bot.bossBars) return [];
  return Object.values(bot.bossBars).map((bar) => ({
    title: bar.title || '',
    value: Math.round((bar.value || 0) * 100) / 100,
  }));
}

/** 刷新缓存并给出 `state` op 的完整回包。 */
function observe(ctx) {
  const bot = ctx.bot;
  const state = ctx.state;
  state.position = vecOf(bot.entity);
  state.health = bot.health;
  state.food = bot.food;
  state.inventory = snapshotInventory(bot);
  state.entities = nearbyEntities(bot);
  const pos = state.position;
  const equipment = bot.entity.equipment || {};
  const gearName = (slot) => (equipment[slot] && equipment[slot].name) || null;
  const held = bot.heldItem || null;
  return {
    ok: true,
    data: {
      name: bot.username,
      headline: pos
        ? `在 (${pos.x}, ${pos.y}, ${pos.z})，血量 ${Math.round(state.health)}/20`
        : '状态尚未就绪',
      body: state.chat.slice(-5).map((row) => `${row.name}：${row.message}`).join('\n'),
      position: pos,
      health: state.health,
      food: state.food,
      held_item: held ? { name: held.name, count: held.count } : null,
      armor: { head: gearName(1), torso: gearName(2),
        legs: gearName(3), feet: gearName(4) },
      inventory: state.inventory,
      entities: state.entities,
      chat: state.chat.slice(-5),
      effects: selfEffects(bot),
      players_online: onlinePlayers(bot),
      boss_bars: bossBars(bot),
      time: bot.time && typeof bot.time.timeOfDay === 'number'
        ? { timeOfDay: bot.time.timeOfDay, daytime: bot.time.timeOfDay < 13000 }
        : null,
      experience: bot.experience
        ? { level: bot.experience.level, points: bot.experience.points }
        : null,
      danger: dangerOf(bot),
      farm: farmOf(bot),
      wide: surveyOf(bot, 48, 4),
      commands: {
        enabled: Boolean(ctx.settings && ctx.settings.allow_commands),
        allowed: ctx.commandAccess ? ctx.commandAccess.allowed : null,
        reason: ctx.commandAccess ? ctx.commandAccess.reason : '',
      },
    },
  };
}

module.exports = {
  freshState, pushChat, nearbyEntities, snapshotInventory, inventoryCounts, armorState, selfEffects,
  onlinePlayers, bossBars, hostilesNear, dangerOf, farmOf, surveyOf, observe,
  itemDurability, ARMOR_WINDOW_SLOTS, isHostile, blockSemantics,
};
