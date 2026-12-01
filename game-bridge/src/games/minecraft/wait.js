'use strict';

/**
 * 等待条件：一次 wait 可以同时等多个枚举条件或一个比较表达式。
 *
 * 条件都读同一份轻量快照，轮询不产生游戏网络往返。
 */

const { vecOf } = require('./util');
const { hostilesNear } = require('./perception');

/** 轮询用的轻量快照：只取判定需要的字段，不扫方块。 */
function snapshotOf(ctx) {
  const bot = ctx.bot;
  const here = bot.entity && bot.entity.position;
  const distanceTo = (position) => (here && position
    ? Math.round(here.distanceTo(position) * 10) / 10 : null);

  const inventory = {};
  for (const item of (bot.inventory && bot.inventory.items()) || []) {
    inventory[item.name] = (inventory[item.name] || 0) + item.count;
  }

  const players = [];
  for (const [name, record] of Object.entries(bot.players || {})) {
    if (name === bot.username) continue;
    const position = record && record.entity ? vecOf(record.entity) : null;
    players.push({ name, position, distance: distanceTo(position) });
  }

  const drops = [];
  for (const entity of Object.values(bot.entities || {})) {
    if (!entity || entity === bot.entity || !entity.position) continue;
    if (typeof entity.getDroppedItem !== 'function') continue;
    const dropped = entity.getDroppedItem();
    if (!dropped) continue;
    drops.push({ name: dropped.name, count: Number(dropped.count) || 1,
                 distance: distanceTo(entity.position) });
  }

  const task = ctx.tasks ? ctx.tasks.snapshot() : { op: '', state: '' };
  const effects = Object.values((bot.entity && bot.entity.effects) || {})
    .map((effect) => effect.name || String(effect.id));

  return {
    health: typeof bot.health === 'number' ? bot.health : null,
    food: typeof bot.food === 'number' ? bot.food : null,
    oxygen: typeof bot.oxygenLevel === 'number' ? bot.oxygenLevel : null,
    daytime: bot.time && typeof bot.time.timeOfDay === 'number'
      ? bot.time.timeOfDay < 13000 : null,
    inventory,
    players,
    drops,
    effects,
    hostiles: hostilesNear(bot, 16),
    idle: !task || !task.op,
  };
}

/** 距离比较：条件没给距离时只要求存在。 */
function within(distance, limit) {
  if (limit === undefined || limit === null) return true;
  return distance !== null && distance <= Number(limit);
}

// 每类条件必须给的参数：缺了直接报错，别让条件静默成立
const REQUIRED = {
  item: ['name'],
  player: ['name'],
  effect: ['name'],
};

// 每类条件的求值函数；返回 true 表示这一刻已满足
const CHECKS = {
  health: (snap, want) => {
    if (want.min !== undefined && !(snap.health >= Number(want.min))) return false;
    if (want.max !== undefined && !(snap.health <= Number(want.max))) return false;
    return snap.health !== null;
  },
  food: (snap, want) => {
    if (want.min !== undefined && !(snap.food >= Number(want.min))) return false;
    if (want.max !== undefined && !(snap.food <= Number(want.max))) return false;
    return snap.food !== null;
  },
  oxygen: (snap, want) => snap.oxygen !== null && snap.oxygen >= Number(want.min || 1),
  item: (snap, want) => {
    const have = snap.inventory[String(want.name)] || 0;
    return have >= Math.max(1, Number(want.count || 1));
  },
  drop: (snap, want) => snap.drops.some((drop) => (!want.name || drop.name === String(want.name))
    && within(drop.distance, want.maxDistance)),
  player: (snap, want) => snap.players.some((player) => player.name === String(want.name)
    && within(player.distance, want.maxDistance)),
  hostile: (snap, want) => (snap.hostiles || []).some((mob) => (!want.name
    || mob.name === String(want.name)) && within(mob.distance, want.maxDistance)),
  clear: (snap, want) => !(snap.hostiles || [])
    .some((mob) => within(mob.distance, want.maxDistance)),
  daytime: (snap, want) => snap.daytime === Boolean(want.value),
  effect: (snap, want) => snap.effects.includes(String(want.name)),
  idle: (snap) => snap.idle,
};

// 表达式可读的路径：只认这张表，别的写法直接报错
const PATHS = {
  health: (snap) => snap.health,
  food: (snap) => snap.food,
  oxygen: (snap) => snap.oxygen,
  'time.daytime': (snap) => snap.daytime,
  'drops.count': (snap) => snap.drops.length,
  'players.count': (snap) => snap.players.length,
  'hostiles.count': (snap) => (snap.hostiles || []).length,
};

const OPS = {
  gte: (left, right) => left >= right,
  lte: (left, right) => left <= right,
  gt: (left, right) => left > right,
  lt: (left, right) => left < right,
  eq: (left, right) => left === right,
  ne: (left, right) => left !== right,
};

/** 解析一条表达式：支持 `health` 这类固定路径与 `inventory.<name>`。 */
function readPath(snap, path) {
  const text = String(path || '').trim();
  if (PATHS[text]) return { ok: true, value: PATHS[text](snap) };
  if (text.startsWith('inventory.') && text.length > 'inventory.'.length) {
    return { ok: true, value: snap.inventory[text.slice('inventory.'.length)] || 0 };
  }
  if (text.startsWith('players.') && text.endsWith('.distance')
      && text.length > 'players..distance'.length) {
    const name = text.slice('players.'.length, -'.distance'.length);
    const found = snap.players.find((player) => player.name === name);
    return { ok: true, value: found ? found.distance : null };
  }
  return { ok: false, reason: `表达式路径不认识：${text}；可用 ${Object.keys(PATHS).join('、')}、`
    + 'inventory.<名字>、players.<名字>.distance' };
}

/**
 * 编译一条条件。返回 { ok, check(snap), text } 或 { ok:false, reason }。
 * 表达式写成 `{ path, op, value }`，枚举条件写成 `{ type, ...参数 }`。
 */
function compile(condition) {
  if (!condition || typeof condition !== 'object') {
    return { ok: false, reason: '条件必须是对象，如 { type: "health", min: 16 }' };
  }
  if (condition.path) {
    const op = String(condition.op || 'gte');
    if (!OPS[op]) {
      return { ok: false, reason: `比较符不认识：${op}；可用 ${Object.keys(OPS).join('、')}` };
    }
    // 只校验路径写法与比较符，具体值留给轮询时读
    const shape = readPath({ inventory: {}, players: [], drops: [], hostiles: [] },
                           condition.path);
    if (!shape.ok) return shape;
    const text = `${condition.path} ${op} ${condition.value}`;
    return { ok: true, text, check: (snap) => {
      const value = readPath(snap, condition.path);
      if (!value.ok || value.value === null || value.value === undefined) return false;
      return OPS[op](value.value, condition.value);
    } };
  }
  const type = String(condition.type || '');
  const check = CHECKS[type];
  if (!check) {
    return { ok: false, reason: `条件类型不认识：${type || '空'}；可用 `
      + `${Object.keys(CHECKS).join('、')}，或写 { path, op, value }` };
  }
  const missing = (REQUIRED[type] || []).filter((key) => !condition[key]);
  if (missing.length) {
    return { ok: false, reason: `条件 ${type} 少了 ${missing.join('、')}` };
  }
  const params = Object.entries(condition)
    .filter(([key]) => key !== 'type')
    .map(([key, value]) => `${key}=${JSON.stringify(value)}`)
    .join(' ');
  return { ok: true, text: `${type}${params ? ` ${params}` : ''}`,
           check: (snap) => check(snap, condition) };
}

module.exports = { snapshotOf, compile, CHECKS, PATHS, OPS };
