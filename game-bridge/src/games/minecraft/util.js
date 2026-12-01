'use strict';

/** 通用小工具：坐标取整、等事件、按名字找物品与实体、可食物判定。 */

const Vec3 = require('vec3');

const EDIBLE_SUFFIXES = ('_cooked _baked _stew _soup _pie _roast _steak').split(' ');
const EDIBLE_NAMES = new Set(('apple golden_apple bread carrot potato baked_potato '
  + 'beetroot beetroot_soup melon_slice sweet_berries glow_berries dried_kelp '
  + 'honey_bottle cookie cake pumpkin_pie mushroom_stew rabbit_stew '
  + 'suspicious_stew chorus_fruit').split(' '));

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
 * 坐标参数：既能接 `{x, y, z}` 三个键，也能接一个 op 返回值里的 `position`。
 *
 * 所有收坐标的 op 都从这里取，脚本可以直接把上一个 op 的结果递进去。
 */
function pointOf(args, a = 'x', b = 'y', c = 'z') {
  const source = args || {};
  const point = source.position || source;
  const x = Number(point[a] !== undefined ? point[a] : point.x);
  const y = Number(point[b] !== undefined ? point[b] : point.y);
  const z = Number(point[c] !== undefined ? point[c] : point.z);
  if (!Number.isFinite(x) || !Number.isFinite(y) || !Number.isFinite(z)) {
    throw new Error('坐标不完整：要么给 x/y/z，要么给 position:{x,y,z}');
  }
  return new Vec3(x, y, z);
}

/** 方块与物品参数：`name` 与 `item` / `block` 是同义词，脚本换着写都认。 */
function nameOf(args, ...keys) {
  const source = args || {};
  for (const key of [...keys, 'name', 'item', 'block']) {
    const value = source[key];
    if (value !== undefined && value !== null && String(value).trim()) {
      return String(value).trim();
    }
  }
  return '';
}

/** 未连上时的统一错误码，op 实现的第一句都调它。 */
function requireBot(ctx) {
  if (!ctx.bot || !ctx.bot.entity) {
    return { ok: false, code: 'not_connected', reason: '还没连上服务器' };
  }
  return null;
}

/** 停下寻路：stop() 只置内部标记，补一次 setGoal(null) 消费掉，否则之后寻路原地不动。 */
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
 * 等寻路到点；pathfinder 报 noPath/timeout 时立刻失败，不必等满超时。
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
      if (!result) return;
      if (result.status === 'noPath') finish(new Error('找不到路'));
      else if (result.status === 'timeout') finish(new Error('寻路超时'));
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

module.exports = {
  vecOf, pointOf, nameOf, requireBot, waitFor, waitForGoal, itemByName, findNearestBlock,
  findPlayerEntity, isEdible, unknownBlock, physicsStalled, haltPath, swingAt,
};
