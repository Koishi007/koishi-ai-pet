'use strict';

/** 液体与桶：装桶与倒桶都由 use 分派。 */

const { vecOf } = require('../util');
const { point } = require('../structures');
const { pause, isEmptySpot } = require('../primitives');

// 液体方块名 → 装满后的容器物品；流动与源头共用一个方块名
const LIQUID_ITEMS = {
  water: 'water_bucket',
  lava: 'lava_bucket',
};

// 装满的桶倒出来是方块、生物还是饮用
const BUCKET_EFFECTS = {
  water_bucket: { block: 'water' },
  lava_bucket: { block: 'lava' },
  powder_snow_bucket: { block: 'powder_snow' },
  cod_bucket: { entity: 'cod' },
  salmon_bucket: { entity: 'salmon' },
  pufferfish_bucket: { entity: 'pufferfish' },
  tropical_fish_bucket: { entity: 'tropical_fish' },
  axolotl_bucket: { entity: 'axolotl' },
  tadpole_bucket: { entity: 'tadpole' },
  milk_bucket: { drink: true },
};

const EMPTY_BUCKET = 'bucket';

// 倒完等服务端同步方块与背包
const POUR_SETTLE_MS = 120;

// 鱼桶放生后等实体生成
const SPAWN_TIMEOUT_MS = 2500;
const SPAWN_RADIUS = 4;

// 交互包发出后等服务端同步背包，单位毫秒
const FILL_TIMEOUT_MS = 3000;

/** 液体方块名；不是液体返回空串。 */
function liquidOf(block) {
  if (!block || !block.name) return '';
  return LIQUID_ITEMS[block.name] ? block.name : '';
}

/** 液体对应的装满容器物品名。 */
function containerFor(liquid) {
  return LIQUID_ITEMS[liquid] || '';
}

/** 只有源头能装满桶：流动液体 level 大于 0。 */
function isSource(block) {
  const props = block && typeof block.getProperties === 'function' ? block.getProperties() : {};
  return props.level === undefined || Number(props.level) === 0;
}

/** 液体方块的 level：0 是源头，1 到 7 是流水，8 是下落水；读不到返回 null。 */
function liquidLevel(block) {
  const props = block && typeof block.getProperties === 'function' ? block.getProperties() : {};
  if (props.level === undefined) return null;
  const level = Number(props.level);
  return Number.isFinite(level) ? level : null;
}

/** 手上的桶倒出来是什么；不是装满的桶返回空对象。 */
function bucketEffect(item) {
  if (!item || !item.name) return null;
  return BUCKET_EFFECTS[item.name] || null;
}

/** 背包某物品的总数。 */
function countOf(bot, name) {
  return ((bot.inventory && bot.inventory.items()) || [])
    .filter((item) => item.name === name)
    .reduce((sum, item) => sum + item.count, 0);
}

/** 倒方块落点：给了坐标用坐标，否则取朝前那一格。 */
function pourTarget(bot, args) {
  if (args.position != null || args.x != null) return point(args);
  // 站位常在脚下方块顶部下方一点，加半格再取整才落在站立那一格
  const here = bot.entity.position.offset(0, 0.5, 0).floored();
  const yaw = bot.entity.yaw || 0;
  // 朝向向量取主轴方向，避免斜对着时四舍五入成原地
  const forwardX = -Math.sin(yaw);
  const forwardZ = -Math.cos(yaw);
  const dx = Math.abs(forwardX) >= Math.abs(forwardZ) ? Math.sign(forwardX) : 0;
  const dz = dx === 0 ? Math.sign(forwardZ) : 0;
  return here.offset(dx, 0, dz);
}

/** 目标格可倒状态：空、同种液体或占用。 */
function pourableSpot(bot, dest, kind) {
  const block = bot.blockAt(dest);
  if (!block) return 'unloaded';
  if (isEmptySpot(block)) return '';
  if (block.name === kind) return 'same';
  return 'occupied';
}

/** 等目标格变成指定方块，超时兜底服务端同步延迟。 */
async function waitForBlock(bot, dest, name, timeoutMs) {
  const deadline = Date.now() + Math.max(1, timeoutMs);
  while (Date.now() < deadline) {
    const block = bot.blockAt(dest);
    if (block && block.name === name) return true;
    await pause(POUR_SETTLE_MS);
  }
  const block = bot.blockAt(dest);
  return Boolean(block && block.name === name);
}

/** 等指定名字的实体出现在落点附近，鱼桶以它判成功。 */
function waitForEntity(bot, name, dest, timeoutMs) {
  const near = () => Object.values(bot.entities || {}).find((entity) => entity
    && entity.name === name && entity.position
    && entity.position.distanceTo(dest) <= SPAWN_RADIUS);
  const hit = near();
  if (hit) return Promise.resolve(hit);
  return new Promise((resolve) => {
    let done = false;
    const finish = (value) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      try { bot.removeListener('entitySpawn', check); } catch (error) { /* 已断开 */ }
      resolve(value);
    };
    const check = () => {
      const found = near();
      if (found) finish(found);
    };
    const timer = setTimeout(() => finish(near() || null), Math.max(1, timeoutMs));
    if (timer.unref) timer.unref();
    bot.on('entitySpawn', check);
  });
}

/** 倒水、岩浆、细雪：对着参照面右键，目标格出现方块才算成。 */
async function pourBlock(bot, item, effect, dest, spot) {
  const status = pourableSpot(bot, dest, effect.block);
  if (status === 'unloaded') {
    return { ok: false, code: 'unloaded',
      reason: `${spot} 不在已加载的区块里，先走近再倒` };
  }
  if (status === 'occupied') {
    const block = bot.blockAt(dest);
    return { ok: false, code: 'occupied',
      reason: `${spot} 是 ${block ? block.name : '别的方块'}，倒不进液体；先 dig 挖开这格` };
  }
  if (status === 'same') {
    return { ok: true, data: {
      headline: `${spot} 已经是 ${effect.block}，不用再倒`,
      action: 'block', target: effect.block, position: vecOf({ position: dest }),
      poured: false,
    } };
  }
  await bot.equip(item, 'hand');
  const held = bot.heldItem;
  if (!held || held.name !== item.name) {
    return { ok: false, code: 'item_missing',
      reason: `拿不上 ${item.name}，手上现在是 ${held ? held.name : '空手'}` };
  }
  // 倒液体走 use_item 的视线射线，block_place 被服务端忽略
  await bot.lookAt(dest.offset(0.5, 0.5, 0.5), true);
  bot.activateItem();
  if (await waitForBlock(bot, dest, effect.block, POUR_SETTLE_MS * 8)) {
    return { ok: true, data: {
      headline: `在 ${spot} 倒了 ${effect.block}`,
      action: 'block', target: effect.block, position: vecOf({ position: dest }),
      poured: true, item: effect.block,
    } };
  }
  const after = bot.blockAt(dest);
  const stillHeld = bot.heldItem ? bot.heldItem.name : '空手';
  return { ok: false, code: 'pour_failed',
    reason: `${spot} 倒完后是 ${after ? after.name : '未知'}，没出现 ${effect.block}`
      + `（手上现在是 ${stillHeld}）；确认视线没被挡，换一格再倒` };
}

/** 鱼桶放生：只能对着水倒，目标附近出现对应生物才算成。 */
async function pourEntity(bot, item, effect, dest, spot) {
  const block = bot.blockAt(dest);
  if (!block) {
    return { ok: false, code: 'unloaded',
      reason: `${spot} 不在已加载的区块里，先走近再倒` };
  }
  if (!block.name || !block.name.includes('water')) {
    return { ok: false, code: 'not_water',
      reason: `${spot} 是 ${block.name}，${item.name} 只能对着水倒` };
  }
  await bot.equip(item, 'hand');
  // 鱼桶同样走 use_item，服务端按视线判定对着的是哪片水
  await bot.lookAt(dest.offset(0.5, 0.5, 0.5), true);
  bot.activateItem();
  const spawned = await waitForEntity(bot, effect.entity, dest, SPAWN_TIMEOUT_MS);
  if (spawned) {
    return { ok: true, data: {
      headline: `在 ${spot} 放出了 ${effect.entity}`,
      action: 'entity', target: effect.entity, position: vecOf({ position: dest }),
      poured: true, item: effect.entity,
    } };
  }
  return { ok: false, code: 'pour_failed',
    reason: `${spot} 没放出 ${effect.entity}；鱼桶要对着水倒，且那一格上方要留空间` };
}

/** 奶桶：右键喝掉，手上换回空桶。 */
async function drinkMilk(bot, item) {
  const before = countOf(bot, item.name);
  await bot.equip(item, 'hand');
  await bot.consume();
  const after = countOf(bot, item.name);
  if (after >= before) {
    return { ok: false, code: 'pour_failed',
      reason: `喝了 ${item.name}，背包里还是 ${after} 个，没消耗掉` };
  }
  return { ok: true, data: {
    headline: `喝掉了 ${item.name}`,
    action: 'drink', target: item.name, poured: true, item: EMPTY_BUCKET,
  } };
}

/** 倒桶入口：按桶名分派到方块、生物、饮用三条路径。 */
async function pourBucket(bot, item, dest) {
  const effect = bucketEffect(item);
  if (!effect) return null;
  const spot = `(${dest.x}, ${dest.y}, ${dest.z})`;
  if (effect.drink) return drinkMilk(bot, item);
  if (effect.entity) return pourEntity(bot, item, effect, dest, spot);
  return pourBlock(bot, item, effect, dest, spot);
}

/** 背包里的空容器，默认 bucket。 */
function emptyContainer(bot, wanted) {
  const items = (bot.inventory && bot.inventory.items()) || [];
  const name = wanted || 'bucket';
  return items.find((item) => item.name === name) || null;
}

/** 等背包里出现指定物品，监听更新事件加超时。 */
function waitForItem(bot, name, timeoutMs) {
  const found = () => ((bot.inventory && bot.inventory.items()) || [])
    .find((item) => item.name === name) || null;
  const immediate = found();
  if (immediate) return Promise.resolve(immediate);
  return new Promise((resolve) => {
    let done = false;
    const events = ['heldItemChanged', 'playerCollect', 'windowUpdate'];
    const finish = (value) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      for (const event of events) {
        try { bot.removeListener(event, onUpdate); } catch (error) { /* 已断开 */ }
      }
      resolve(value);
    };
    const onUpdate = () => {
      const hit = found();
      if (hit) finish(hit);
    };
    const timer = setTimeout(() => finish(found()), Math.max(1, timeoutMs));
    if (timer.unref) timer.unref();
    for (const event of events) bot.on(event, onUpdate);
  });
}

/** 空桶对着液体源装填；走位由调用方负责。 */
async function fillBucket(bot, block, spot, wantedItem = '') {
  const liquid = liquidOf(block);
  const product = containerFor(liquid);
  const item = emptyContainer(bot, wantedItem);
  if (!item) {
    return { ok: false, code: 'item_missing',
      reason: `背包里没有装${liquid}的空桶，先备一只 bucket` };
  }
  await bot.equip(item, 'hand');
  // 装桶走 use_item，服务端按视线射线找源头
  await bot.lookAt(block.position.offset(0.5, 0.5, 0.5), true);
  await bot.activateItem();
  const filled = await waitForItem(bot, product, FILL_TIMEOUT_MS);
  if (!filled) {
    const held = bot.heldItem ? bot.heldItem.name : '空手';
    return { ok: false, code: 'fill_failed',
      reason: `${spot} 对着 ${liquid} 用了 ${item.name}，背包里没出现 ${product}`
        + `（手上现在是 ${held}），确认目标是源头且上方有空位` };
  }
  return { ok: true, item: filled.name, count: filled.count, liquid };
}

module.exports = {
  LIQUID_ITEMS, BUCKET_EFFECTS, EMPTY_BUCKET,
  liquidOf, containerFor, isSource, liquidLevel, fillBucket,
  bucketEffect, pourBucket, pourTarget,
};
