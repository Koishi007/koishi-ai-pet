'use strict';

/** 通用小工具：坐标取整、等事件、按名字找物品与实体、可食物判定。 */

const Vec3 = require('vec3');

const EDIBLE_SUFFIXES = ('_cooked _baked _stew _soup _pie _roast _steak').split(' ');
const EDIBLE_NAMES = new Set(('apple golden_apple bread carrot potato baked_potato '
  + 'beetroot beetroot_soup melon_slice sweet_berries glow_berries dried_kelp '
  + 'honey_bottle cookie cake pumpkin_pie mushroom_stew rabbit_stew '
  + 'suspicious_stew chorus_fruit').split(' '));

// 气泡数低于这个值算快溺水：反应层据此上浮，风险列表据此报警
const LOW_OXYGEN = 6;

function vecOf(entity) {
  if (!entity || !entity.position) return null;
  const { x, y, z } = entity.position;
  return {
    x: Math.round(x * 10) / 10,
    y: Math.round(y * 10) / 10,
    z: Math.round(z * 10) / 10,
  };
}

/**
 * 坐标参数：`{x,y,z}`、`{position:{x,y,z}}` 与 `[x,y,z]` 都收，也接 Vec3。
 * 所有收坐标的 op 都从这里取，脚本可以直接把上一个 op 的结果递进去。
 */
function pointOf(args, a = 'x', b = 'y', c = 'z') {
  const source = args || {};
  const point = Array.isArray(source) ? { x: source[0], y: source[1], z: source[2] }
    : (source.position || source);
  const x = Number(point[a] !== undefined ? point[a] : point.x);
  const y = Number(point[b] !== undefined ? point[b] : point.y);
  const z = Number(point[c] !== undefined ? point[c] : point.z);
  if (!Number.isFinite(x) || !Number.isFinite(y) || !Number.isFinite(z)) {
    throw new Error('坐标不完整：写 {x, y, z}、{position:{x,y,z}}，'
      + '或直接把上一个 op 的 position / 实体传进来');
  }
  return new Vec3(x, y, z);
}

/**
 * `look_at` 摊开传参时只剩一个给 `x` 的值：是数字就是 x 坐标，不是数字就是玩家名。
 * 命中返回这个值，用来判断该按名字还是按坐标解释。
 */
function loneValue(args) {
  const source = args || {};
  if (source.name !== undefined || source.y !== undefined || source.z !== undefined
      || source.position !== undefined) {
    return undefined;
  }
  return source.x;
}

/**
 * 取名字类参数。`keys` 里给的键按顺序优先；都没命中时只在 `fallback` 范围内找同义词。
 * `fallback` 默认是方块/物品的同义词 `name`、`item`、`block`；
 * 收实体名的 op 传 `ENTITY_KEYS`，避免把物品名当成玩家名。
 */
const ENTITY_KEYS = ['name', 'player', 'username'];
const ITEM_KEYS = ['name', 'item', 'block'];

function nameOf(args, ...rest) {
  const source = args || {};
  const keys = rest.filter((key) => typeof key === 'string');
  const last = rest[rest.length - 1];
  const fallback = Array.isArray(last) ? last : ITEM_KEYS;
  for (const key of [...keys, ...fallback]) {
    const value = source[key];
    if (value !== undefined && value !== null && String(value).trim()) {
      return String(value).trim();
    }
  }
  return '';
}

/** 传进来的是 find_blocks 的返回值且没找到时，给统一的失败结果；否则返回 null。 */
function notFoundResult(args, hint) {
  const source = args || {};
  if (source.found !== false) return null;
  // place、container 的 item 是物品名不是方块名，这两处传自己的说法
  if (hint) return { ok: false, code: 'not_found', reason: `${hint}没有找到` };
  return { ok: false, code: 'not_found',
    reason: `没有找到 ${String(source.item || '目标方块').trim()}` };
}

/** 未连上时的统一错误码，op 实现的第一句都调它。 */
function requireBot(ctx) {
  if (!ctx.bot || !ctx.bot.entity) {
    return { ok: false, code: 'not_connected', reason: '还没连上服务器' };
  }
  return null;
}

/** 停下寻路：stop() 只置内部标记，补一次 setGoal(null) 消费掉。 */
function haltPath(bot) {
  if (!bot || !bot.pathfinder) return;
  try {
    bot.pathfinder.stop();
    bot.pathfinder.setGoal(null);
  } catch (error) { /* 未在寻路或已断开 */ }
}

/** 光标结果按物理帧缓存，等下一帧再读才是瞄准之后的。 */
function nextPhysicsTick(bot, timeoutMs) {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, timeoutMs);
    if (timer.unref) timer.unref();
    bot.once('physicsTick', () => {
      clearTimeout(timer);
      resolve();
    });
  });
}

/** 瞄向目标打一下：光标命中实体时交给 mineflayer-mouse 点左键，没命中就走原生攻击。 */
async function swingAt(bot, target) {
  const height = Number(target.height || 1.6);
  await bot.lookAt(target.position.offset(0, height / 2, 0));
  if (!bot.mouse || typeof bot.leftClick !== 'function') {
    await bot.attack(target);
    return;
  }
  await nextPhysicsTick(bot, 200);
  const cursor = typeof bot.mouse.getCursorState === 'function'
    ? bot.mouse.getCursorState() : null;
  if (cursor && cursor.entity === target) {
    bot.leftClick();
    return;
  }
  await bot.attack(target);
}

/** 物理没在跑时寻路不会推进：连接早期还没记录就放行。 */
function physicsStalled(ctx) {
  return ctx.lastPhysicsAt !== undefined && Date.now() - ctx.lastPhysicsAt > 2000;
}

/** 等一个事件，超时按 ms 计算；用于把 mineflayer 的回调变成可 await 的任务。 */
function waitFor(bot, eventName, timeoutMs) {
  return new Promise((resolve, reject) => {
    if (!bot) {
      reject(new Error('还没连上服务器'));
      return;
    }
    const timer = setTimeout(() => {
      bot.removeListener(eventName, handler);
      reject(new Error(`${eventName} 超时`));
    }, timeoutMs);
    if (timer.unref) timer.unref();
    function handler() {
      clearTimeout(timer);
      bot.removeListener(eventName, handler);
      resolve();
    }
    bot.once(eventName, handler);
  });
}

/**
 * 等寻路到点；pathfinder 报 noPath 时立刻失败。
 * `timeout` 只说明 A* 用光了搜索预算，已有的一段路径仍会带着走，交给总超时与卡住判定。
 */
function waitForGoal(bot, timeoutMs) {
  return new Promise((resolve, reject) => {
    let timer = null;
    const finish = (error) => {
      if (timer) clearTimeout(timer);
      bot.removeListener('goal_reached', onReached);
      bot.removeListener('path_update', onUpdate);
      if (error) reject(error); else resolve();
    };
    const onReached = () => finish(null);
    const onUpdate = (result) => {
      if (result && result.status === 'noPath') finish(new Error('找不到路'));
    };
    timer = setTimeout(() => finish(new Error('寻路超时')), timeoutMs);
    if (timer.unref) timer.unref();
    bot.on('goal_reached', onReached);
    bot.on('path_update', onUpdate);
  });
}

function itemByName(bot, name) {
  return bot.inventory.items().find((item) => item.name === name) || null;
}

function findNearestBlock(bot, name, maxDistance) {
  if (!bot) return null;
  return bot.findBlock({
    matching: (candidate) => candidate && candidate.name === name,
    maxDistance,
  });
}

// 树干方块名；村庄建筑也用同名方块
const TREE_BLOCK = /(_log|_wood)$/;

/** 正上方连续树干，或斜上方 1 格内有树叶，按树处理。 */
function treeLike(bot, block) {
  if (!block || !TREE_BLOCK.test(block.name)) return false;
  for (let dy = 1; dy <= 6; dy += 1) {
    const above = bot.blockAt(block.position.offset(0, dy, 0));
    if (!above) break;
    if (/_leaves$/.test(above.name)) return true;
    if (above.name !== block.name) break;
  }
  // 金合欢树干顶部可能先空一格，树叶在斜上方
  for (let dy = 0; dy <= 5; dy += 1) {
    for (let dx = -1; dx <= 1; dx += 1) {
      for (let dz = -1; dz <= 1; dz += 1) {
        if (!dx && !dy && !dz) continue;
        const near = bot.blockAt(block.position.offset(dx, dy, dz));
        if (near && /_leaves$/.test(near.name)) return true;
      }
    }
  }
  return false;
}

/** 按名字找在线玩家的实体；玩家实体的 name 是 'player'，真名在 username。 */
function findPlayerEntity(bot, name) {
  if (!bot || !bot.players) return null;
  const wanted = String(name || '').toLowerCase();
  if (!wanted) return null;
  const exact = Object.keys(bot.players)
    .find((key) => key.toLowerCase() === wanted);
  const partial = exact || Object.keys(bot.players)
    .find((key) => key.toLowerCase().includes(wanted));
  const entity = partial && bot.players[partial].entity;
  return entity || null;
}

/** 方块名认不认识；不认识时给一句带示例的说明，认识时返回空串。 */
function unknownBlock(bot, name) {
  const known = bot && bot.registry && bot.registry.blocksByName
    ? bot.registry.blocksByName[name] : null;
  return known ? '' : `没有叫「${name}」的方块，用游戏 id（如 sand、oak_log）`;
}

function isEdible(item) {
  if (!item) return false;
  if (EDIBLE_NAMES.has(item.name)) return true;
  return EDIBLE_SUFFIXES.some((suffix) => item.name.includes(suffix.trim()));
}

/** 按 keys 顺序绑定位置参数，键名末尾的 `?` 是可选标记，绑定时去掉。 */
/** 按 keys 顺序绑定位置参数，键名末尾的 `?` 是可选标记；多出来的值挂在 __extra 上报。 */
function bindArgs(values, keys) {
  const list = keys || [];
  const out = {};
  for (let index = 0; index < list.length; index += 1) {
    const value = values[index];
    if (value === undefined) break;
    out[list[index].replace(/\?$/, '')] = value;
  }
  if (values.length > list.length) out.__extra = values.slice(list.length);
  return out;
}

/** 调用参数归一：对象原样返回，数组与单值按位置绑定。 */
function argsOf(args, keys) {
  if (args === undefined || args === null) return {};
  if (Array.isArray(args)) return bindArgs(args, keys);
  if (typeof args === 'object') return args;
  return bindArgs([args], keys);
}

// mineflayer 的英文错误换成一句中文说明，怎么改交给 hint
const KNOWN_ERRORS = [
  [/Food is full/i, '不饿，吃不下'],
  [/Consuming cancelled/i, '进食被打断'],
  [/No item is equiped|No item is equipped/i, '手上没拿东西'],
  [/not enough items|missing ingredient/i, '材料不够'],
  [/Chest is full|NoChests/i, '容器已满'],
  [/did not find any blocks|No blocks found/i, '附近没有这种方块'],
  [/Goal was changed|goal_moved/i, '目标被新指令改掉'],
  [/Took too long|timed out|timeout/i, '超时'],
  [/not connected|socket closed|Connection reset/i, '与服务器断开'],
];

/**
 * 把底层抛出的错误换成给模型看的说法；认不出的保留原话，不吞信息。
 * 参数错误不在这里处理：那类问题由参数校验当场报出。
 */
function explainError(error) {
  const raw = String((error && error.message) || '').trim()
    || String(error || '').trim();
  if (!raw || raw === 'Error') return '动作失败';
  for (const [pattern, text] of KNOWN_ERRORS) {
    if (pattern.test(raw)) return text;
  }
  return raw;
}

/** 1.9 及更早的实体名是 `Villager`，1.12 起才是 `villager`。 */
function isVillager(entity) {
  return Boolean(entity && String(entity.name || '').toLowerCase() === 'villager');
}

// 服务端把命令回执当玩家发言广播时的开头；命中就不算玩家原话
const COMMAND_FEEDBACK = [
  /^Set own game mode to .+$/i,
  /^Set \S+'?s game mode to .+$/i,
  /^Changed \S+'?s game mode to .+$/i,
  /^Gave .+ to \S+$/i,
  /^Teleported .+ to [-\d., ]+$/i,
  /^Set the time to \d+$/i,
  /^Killed \S+$/i,
  /^Added .+ to \S+$/i,
  /^Removed .+ from \S+$/i,
  /^You have \d+ experience( levels)?$/i,
  /^Set \S+'?s spawn point to .+$/i,
  /^Game rule .+ has been updated to .+$/i,
  /^Toggled .+$/i,
  /^Applied .+$/i,
  /^Enabled .+$/i,
  /^Disabled .+$/i,
];

/** 是否为服务端命令回执；这类文本会被某些服务端当玩家发言广播。 */
function isCommandFeedback(text) {
  const body = String(text || '').trim();
  if (!body) return false;
  return COMMAND_FEEDBACK.some((pattern) => pattern.test(body));
}

module.exports = {
  vecOf, pointOf, nameOf, argsOf, bindArgs, ENTITY_KEYS, ITEM_KEYS, requireBot,
  waitFor, waitForGoal, itemByName, findNearestBlock, findPlayerEntity, isEdible,
  unknownBlock, physicsStalled, haltPath, swingAt, LOW_OXYGEN, notFoundResult,
  explainError, TREE_BLOCK, treeLike, isVillager, isCommandFeedback,
  loneValue,
};
