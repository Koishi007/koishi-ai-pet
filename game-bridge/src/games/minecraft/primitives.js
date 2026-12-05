'use strict';

/** 原子动作的公共件：放置、等位、找方块、手势停顿与合成台准备。 */

const Vec3 = require('vec3');
const { itemByName, haltPath } = require('./util');

// 放方块时朝六个方向的邻块试，参照块必须贴着目标位置
const _NEIGHBOURS = [
  [0, 1, 0], [0, -1, 0], [1, 0, 0], [-1, 0, 0], [0, 0, 1], [0, 0, -1],
];

// 合成台放在脚边同层的四格里
const _NEIGHBOURS_H = [[1, 0], [-1, 0], [0, 1], [0, -1]];

// 农作物的成熟 age：到顶或差一级就算能收
const MATURE_AGE = { wheat: 7, carrots: 7, potatoes: 7, beetroots: 3 };
const CROP_NAMES = Object.keys(MATURE_AGE);
const HOE = /_hoe$/;

// 动物与它们的繁殖食物
const ANIMAL_FOOD = {
  cow: 'wheat', sheep: 'wheat', pig: 'carrot', chicken: 'wheat_seeds',
  rabbit: 'carrot', horse: 'golden_apple', donkey: 'golden_apple', llama: 'wheat',
};

// 一次最多填多少格：长方体填错方向会毁一片地，先卡上限
const MAX_FILL = 32;
// 一片区域一次清空的上限，和 fill 对齐
const MAX_DIG_AREA = 32;
// 坐标列表一次放置的上限
const MAX_PLACE_MANY = 24;
const MAX_BONEMEAL = 16;

// 垫脚时优先用的方块顺序
const BUILD_PREFERENCE = ['cobblestone', 'dirt', 'sand', 'stone', 'oak_planks'];

// 蹲起与跳跃的节奏：按住这么久，间隔这么久
const GESTURE_HOLD_MS = 250;
const GESTURE_GAP_MS = 250;
const MAX_GESTURE_COUNT = 10;

// 捡掉落物：默认半径与单个物品的等待上限
const PICKUP_RADIUS = 16;
const PICKUP_TIMEOUT_MS = 10000;

// 丢出的物品有约 2 秒拾取延迟，过了这段才可能被自己捡回去
const TOSS_SETTLE_MS = 2500;

/** 收集一段时间内的服务器回话：安静 300 毫秒或到点就返回。 */
function waitReplies(bot, timeoutMs) {
  return new Promise((resolve) => {
    let settled = false;
    const lines = [];
    let quiet = null;
    const finish = () => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      clearTimeout(quiet);
      try { bot.removeListener('message', onMessage); } catch (error) { /* 已断开 */ }
      resolve(lines);
    };
    const onMessage = (message) => {
      try {
        lines.push(typeof message === 'string' ? message : message.toString());
      } catch (error) { /* 没有文本的消息 */ }
      clearTimeout(quiet);
      quiet = setTimeout(finish, 300);
      if (quiet.unref) quiet.unref();
    };
    const timer = setTimeout(finish, timeoutMs);
    if (timer.unref) timer.unref();
    bot.on('message', onMessage);
  });
}

/** rel 为真时把坐标当成相对自己的偏移。 */
function relativeTo(bot, point) {
  const here = bot.entity.position.floored();
  return new Vec3(here.x + point.x, here.y + point.y, here.z + point.z);
}

async function placeAt(bot, item, dest) {
  const spot = bot.blockAt(dest);
  if (!spot) throw new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 不在已加载的区块里`);
  if (spot.boundingBox !== 'empty') {
    throw new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 已经有 ${spot.name}，换一格空位或先挖掉`);
  }
  if (blocksSelf(bot, dest)) {
    throw new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 压在自己身上，先让开再放`);
  }
  await bot.equip(item, 'hand');
  let lastError = null;
  let anchors = 0;
  for (const [dx, dy, dz] of _NEIGHBOURS) {
    const neighbour = bot.blockAt(dest.offset(dx, dy, dz));
    if (!neighbour || neighbour.boundingBox === 'empty') continue;
    anchors += 1;
    try {
      await bot.placeBlock(neighbour, new Vec3(-dx, -dy, -dz));
      return;
    } catch (error) {
      lastError = error;
    }
  }
  if (!anchors) {
    throw new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 四周没有可放置的参照块，先填旁边`);
  }
  throw lastError;
}

/** dest 附近的空位：先看本格上一层，再看同层相邻格；没有可用位置返回 null。 */
function freeSpotNear(bot, dest, radius = 1) {
  for (let dy = 0; dy <= 1; dy += 1) {
    for (let dx = -radius; dx <= radius; dx += 1) {
      for (let dz = -radius; dz <= radius; dz += 1) {
        if (dx === 0 && dz === 0 && dy === 0) continue;
        const spot = dest.offset(dx, dy, dz);
        const block = bot.blockAt(spot);
        if (!block || block.boundingBox !== 'empty') continue;
        if (!hasSupport(bot, spot)) continue;
        if (blocksSelf(bot, spot)) continue;
        return spot;
      }
    }
  }
  return null;
}

/** 背包里最合适的建筑方块。 */
function bestBlock(bot) {
  const items = (bot.inventory && bot.inventory.items()) || [];
  const blocks = items.filter((item) => bot.registry && bot.registry.blocksByName
    && bot.registry.blocksByName[item.name]);
  if (!blocks.length) return null;
  for (const name of BUILD_PREFERENCE) {
    const found = blocks.find((item) => item.name === name);
    if (found) return found;
  }
  return blocks[0];
}

/** 等身体离开目标格：脚抬到格子以上大半格，身体才不再占着它。 */
function waitForClear(bot, destY, timeoutMs) {
  return new Promise((resolve) => {
    let done = false;
    const finish = (ok) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      try { bot.removeListener('physicsTick', onTick); } catch (error) { /* 已断开 */ }
      resolve(ok);
    };
    const onTick = () => {
      if (bot.entity && bot.entity.position.y > destY + 0.75) finish(true);
    };
    const timer = setTimeout(() => finish(false), timeoutMs);
    if (timer.unref) timer.unref();
    bot.on('physicsTick', onTick);
  });
}

/** 等落地：下一步起跳要站在实地上。 */
function waitForGround(bot, timeoutMs) {
  return new Promise((resolve) => {
    if (bot.entity && bot.entity.onGround) {
      resolve(true);
      return;
    }
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      try { bot.removeListener('physicsTick', onTick); } catch (error) { /* 已断开 */ }
      resolve(true);
    };
    const onTick = () => {
      if (bot.entity && bot.entity.onGround) finish();
    };
    const timer = setTimeout(() => { done = true; resolve(false); }, timeoutMs);
    if (timer.unref) timer.unref();
    bot.on('physicsTick', onTick);
  });
}

/** 等离地：垫脚要在空中才放得下下一格。 */
function waitForAirborne(bot, timeoutMs) {
  return new Promise((resolve) => {
    if (bot.entity && bot.entity.onGround === false) {
      resolve(true);
      return;
    }
    let done = false;
    const finish = (ok) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      try { bot.removeListener('physicsTick', onTick); } catch (error) { /* 已断开 */ }
      resolve(ok);
    };
    const onTick = () => {
      if (bot.entity && bot.entity.onGround === false) finish(true);
    };
    const timer = setTimeout(() => finish(false), timeoutMs);
    if (timer.unref) timer.unref();
    bot.on('physicsTick', onTick);
  });
}

function pause(ms) {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, Math.max(0, Number(ms) || 0));
    if (timer.unref) timer.unref();
  });
}

/** 目标格是否压着身体：同列且占着脚下或头顶那两格。 */
function blocksSelf(bot, dest) {
  const position = bot && bot.entity && bot.entity.position;
  if (!position) return false;
  const feetY = Math.floor(position.y);
  return Math.floor(position.x) === dest.x
    && Math.floor(position.z) === dest.z
    && (dest.y === feetY || dest.y === feetY + 1);
}

/** 目标格六面是否有实心块：悬空的位置放下去会掉，先确认有支撑。 */
function hasSupport(bot, dest) {
  return _NEIGHBOURS.some(([dx, dy, dz]) => {
    const block = bot.blockAt(dest.offset(dx, dy, dz));
    return Boolean(block) && block.boundingBox && block.boundingBox !== 'empty';
  });
}

/** 读作物年龄；读不到返回 NaN。 */
function cropAge(block) {
  if (!block || typeof block.getProperties !== 'function') return NaN;
  const age = Number((block.getProperties() || {}).age);
  return Number.isFinite(age) ? age : NaN;
}

/** 手上没有合成台时，用木板合一个再放到脚边；放不成要说明卡在哪一步。 */
async function placeCraftingTable(bot) {
  let table = itemByName(bot, 'crafting_table');
  if (!table) {
    const def = bot.registry && bot.registry.itemsByName && bot.registry.itemsByName.crafting_table;
    if (!def) throw new Error('注册表里没有 crafting_table，合不了工作台');
    const recipes = (typeof bot.recipesFor === 'function'
      ? bot.recipesFor(def.id, null, 1, null) : []) || [];
    if (!recipes.length) throw new Error('没有木板或材料不够，合不了工作台');
    try {
      await bot.craft(recipes[0], 1, undefined);
    } catch (error) {
      throw new Error(`合工作台失败：${error && error.message ? error.message : error}`);
    }
    table = itemByName(bot, 'crafting_table');
    if (!table) throw new Error('合完之后背包里还是没有工作台');
  }
  const here = bot.entity.position;
  const base = Math.floor(here.y);
  let lastError = null;
  for (const [dx, dz] of _NEIGHBOURS_H) {
    const dest = new Vec3(Math.floor(here.x) + dx, base, Math.floor(here.z) + dz);
    const spot = bot.blockAt(dest);
    if (!spot || spot.boundingBox !== 'empty') {
      lastError = new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 不是空格，`
        + `那里是 ${spot ? spot.name : '未加载的区块'}`);
      continue;
    }
    if (!hasSupport(bot, dest)) {
      lastError = new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 六面没有能靠着放的方块`);
      continue;
    }
    try {
      await placeAt(bot, table, dest);
      const placed = bot.blockAt(dest);
      if (placed && placed.name === 'crafting_table') return placed;
      lastError = new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 放下去后不是工作台`);
    } catch (error) {
      lastError = error;
    }
  }
  throw lastError || new Error('脚边四格都放不下工作台');
}

/** 目标点：寻路用，延迟取 pathfinder 以便缺插件时给出可读错误。 */
function goalsNear(x, y, z, range) {
  const { goals } = require('mineflayer-pathfinder');
  return new goals.GoalNear(x, y, z, range);
}

module.exports = {
  waitReplies, placeAt, blocksSelf, hasSupport, cropAge, bestBlock, waitForClear,
  waitForGround, waitForAirborne, pause, placeCraftingTable, goalsNear, freeSpotNear,
  relativeTo,
  MATURE_AGE, CROP_NAMES, HOE, ANIMAL_FOOD, MAX_FILL, MAX_BONEMEAL, BUILD_PREFERENCE, MAX_DIG_AREA, MAX_PLACE_MANY,
  GESTURE_HOLD_MS, GESTURE_GAP_MS, MAX_GESTURE_COUNT, PICKUP_RADIUS, PICKUP_TIMEOUT_MS,
  TOSS_SETTLE_MS,
};