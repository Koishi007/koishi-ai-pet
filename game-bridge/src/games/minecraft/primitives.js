'use strict';

/** 原子动作的公共件：放置、等位、找方块、手势停顿与合成台准备。 */

const Vec3 = require('vec3');
const { itemByName, haltPath } = require('./util');

// 六个方向：MC 里 north 是 -z、east 是 +x，方向名与方块坐标的对应不能弄反
const _DIRECTIONS = [
  ['up', 0, 1, 0], ['down', 0, -1, 0], ['north', 0, 0, -1],
  ['south', 0, 0, 1], ['east', 1, 0, 0], ['west', -1, 0, 0],
];

// 放方块时朝六个方向的邻块试，参照块必须贴着目标位置
const _NEIGHBOURS = _DIRECTIONS.map(([, dx, dy, dz]) => [dx, dy, dz]);

// 右键会开界面或开合的方块：拿它们当参照面，服务器会把右键当成交互，方块落不下来
const INTERACTIVE_BLOCK = new Set([
  'crafting_table', 'furnace', 'blast_furnace', 'smoker', 'anvil', 'chipped_anvil',
  'damaged_anvil', 'enchanting_table', 'brewing_stand', 'chest', 'trapped_chest',
  'ender_chest', 'barrel', 'hopper', 'dispenser', 'dropper', 'beacon', 'lectern',
  'composter', 'jukebox', 'stonecutter', 'grindstone', 'loom', 'cartography_table',
  'smithing_table', 'fletching_table', 'bell', 'campfire', 'soul_campfire',
  'respawn_anchor', 'note_block',
]);
const INTERACTIVE_SUFFIX = /(_door|_trapdoor|_button|_bed|_sign|_fence_gate|_shulker_box|_repeater|_comparator)$|^lever$/;

/** 右键它会触发交互而不是放方块。 */
function isInteractive(name) {
  const id = String(name || '');
  return INTERACTIVE_BLOCK.has(id) || INTERACTIVE_SUFFIX.test(id);
}

// 放上去会顶掉、不算占位的方块：只有空气与两种液体
const REPLACEABLE_BLOCK = /^(air|cave_air|void_air|water|lava)$/;

/** 这一格是不是空位；没有碰撞体积不等于空位，庄稼、火把、红石线都算占位。 */
function isEmptySpot(block) {
  return !block || REPLACEABLE_BLOCK.test(String(block.name || ''));
}

// 手能够到的距离：与挖方块同一套眼高基准
const PLACE_REACH = 4.5;

// 合成台放在脚边同层的四格里
const _NEIGHBOURS_H = [[1, 0], [-1, 0], [0, 1], [0, -1]];

// 农作物的成熟 age：到顶或差一级就算能收
const MATURE_AGE = { wheat: 7, carrots: 7, potatoes: 7, beetroots: 3 };
const CROP_NAMES = Object.keys(MATURE_AGE);
const HOE = /_hoe$/;

// 作物方块名 → 收获时掉落的物品：种子名与方块名不同源，不能按名字拼
const CROP_DROPS = {
  wheat: ['wheat', 'wheat_seeds'],
  carrots: ['carrot'],
  potatoes: ['potato'],
  beetroots: ['beetroot', 'beetroot_seeds'],
};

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

// 收割后捡取掉落物的半径
const HARVEST_PICKUP_RADIUS = 8;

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
  if (!isEmptySpot(spot)) {
    throw new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 已经有 ${spot.name}，换一格空位或先挖掉`);
  }
  if (blocksSelf(bot, dest)) {
    throw new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 压在自己身上，先让开再放`);
  }
  await bot.equip(item, 'hand');
  // 拿着别的方块的技能：equip 会静默失败，placeBlock 只会回一句 must be holding an item
  const held = bot.heldItem;
  if (!held || held.name !== item.name) {
    throw new Error(`拿不上 ${item.name}：手上现在是 ${held ? held.name : '空手'}，`
      + '先 equip 到主手或腾出快捷栏');
  }
  const anchors = [];
  for (const [dx, dy, dz] of _NEIGHBOURS) {
    const neighbour = bot.blockAt(dest.offset(dx, dy, dz));
    if (!neighbour || neighbour.boundingBox === 'empty') continue;
    anchors.push({
      neighbour,
      face: new Vec3(-dx, -dy, -dz),
      interactive: isInteractive(neighbour.name),
    });
  }
  if (!anchors.length) {
    throw new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 四周没有可放置的参照块，先填旁边`);
  }
  // 先去试普通方块的面：对着工作台、门点右键，服务器当成交互，方块不会出现在目标格
  anchors.sort((left, right) => Number(left.interactive) - Number(right.interactive));
  let lastError = null;
  for (const anchor of anchors) {
    try {
      await bot.placeBlock(anchor.neighbour, anchor.face);
      return;
    } catch (error) {
      lastError = error;
    }
  }
  const hint = placeReport(bot, dest).hint;
  const reason = lastError && lastError.message ? lastError.message : '没放上';
  throw new Error(hint ? `${reason}；${hint}` : reason);
}

/** 眼高到目标格中心的距离；读不到位置时返回 null。 */
function reachOf(bot, dest) {
  const here = bot.entity && bot.entity.position;
  if (!here) return null;
  const eye = here.offset(0, bot.entity.eyeHeight || 1.65, 0);
  return eye.distanceTo(dest.offset(0.5, 0.5, 0.5));
}

/**
 * 一格的结构读数：目标格名字、六面方块、能当参照面的方向、挡住放置的原因与一句结论。
 * 只读，不改世界；inspect op 与 place 失败回执共用。
 */
function placeReport(bot, dest) {
  const target = bot.blockAt(dest);
  const name = target && target.name ? target.name : '';
  const faces = {};
  const support = [];
  const interactive = [];
  for (const [direction, dx, dy, dz] of _DIRECTIONS) {
    const block = bot.blockAt(dest.offset(dx, dy, dz));
    const id = block && block.name ? block.name : '';
    faces[direction] = id;
    if (!block || !block.boundingBox || block.boundingBox === 'empty') continue;
    support.push(direction);
    if (isInteractive(id)) interactive.push({ direction, block: id });
  }
  const empty = Boolean(target) && isEmptySpot(target);
  const replaceable = empty;
  const usable = support.filter((direction) => !interactive.some(
    (one) => one.direction === direction));
  const blockers = [];
  if (!target) blockers.push({ code: 'unloaded' });
  if (blocksSelf(bot, dest)) blockers.push({ code: 'self_position' });
  if (target && !replaceable) blockers.push({ code: 'occupied', block: name });
  if (!support.length) blockers.push({ code: 'no_support' });
  // 只有交互方块能靠时，放置会被服务器当成点方块，按放不上算
  if (support.length && !usable.length) {
    for (const one of interactive) blockers.push({ code: 'interactive_support', ...one });
  }
  // 够不着只说明要先走近，不改变这格能不能放
  const reach = reachOf(bot, dest);
  if (reach !== null && reach > PLACE_REACH) {
    blockers.push({ code: 'out_of_reach', distance: Math.round(reach * 10) / 10 });
  }
  const structural = blockers.filter((one) => one.code !== 'out_of_reach');
  const dirs = usable.slice(0, 2).map((one) => `${one} ${faces[one]}`).join('、');
  const tooFar = blockers.find((one) => one.code === 'out_of_reach');
  const farNote = tooFar ? `差 ${tooFar.distance} 格，先 goto` : '';
  const below = `${dest.x},${dest.y - 1},${dest.z}`;
  const hint = [];
  if (!target) hint.push('未加载，走近再看');
  if (blockers.some((one) => one.code === 'self_position')) hint.push('自己站的格，先走开');
  const occupied = blockers.find((one) => one.code === 'occupied');
  if (occupied) hint.push(`已是 ${occupied.block}，先 dig`);
  if (!support.length) hint.push(`六面悬空；先 place ${below} 再 inspect`);
  const blocked = blockers.filter((one) => one.code === 'interactive_support');
  if (blocked.length) {
    const pairs = blocked.map((one) => `${one.direction} ${one.block}`).join('、');
    hint.push(`只有 ${pairs} 可靠，右键算交互；先 place ${below} 再 inspect`);
  }
  if (!structural.length && dirs) {
    hint.push(farNote ? `可朝 ${dirs} 放，${farNote}` : `可朝 ${dirs} 放`);
  } else if (farNote) {
    hint.push(farNote);
  }
  return {
    position: { x: dest.x, y: dest.y, z: dest.z },
    name,
    air: empty,
    replaceable,
    hardness: target && Number.isFinite(target.hardness) ? target.hardness : null,
    diggable: Boolean(target) && !empty && Boolean(target.diggable),
    faces,
    support,
    placeable: !structural.length,
    blockers,
    hint: hint.join('；'),
  };
}

/** 把方块拿到主手：先 equip，没生效就按槽位重选一次快捷栏；都失败返回错误。 */
async function ensureInHand(bot, name) {
  const item = itemByName(bot, name);
  if (!item) return { ok: false, code: 'item_missing', reason: `背包里没有 ${name}` };
  try {
    await bot.equip(item, 'hand');
  } catch (error) {
    return { ok: false, code: 'equip_failed',
      reason: `拿不上 ${name}：${error && error.message ? error.message : '装备失败'}` };
  }
  if (bot.heldItem && bot.heldItem.name === name) return { ok: true, item };
  // 选中格与服务端不同步时 equip 会早退，按物品槽位直接切一次快捷栏
  const slot = Number(item.slot);
  if (Number.isInteger(slot) && slot >= 36 && slot <= 44
      && typeof bot.setQuickBarSlot === 'function') {
    try { bot.setQuickBarSlot(slot - 36); } catch (error) { /* 已断开 */ }
    if (bot.heldItem && bot.heldItem.name === name) return { ok: true, item };
  }
  return { ok: false, code: 'equip_failed',
    reason: `拿不上 ${name}：手上现在是 ${bot.heldItem ? bot.heldItem.name : '空手'}` };
}

/** 放置类 op 的前置：背包里要有这种方块，并先装到主手；装不上就当场返回，不必一格一格白试。 */
async function holdBlockForPlace(bot, name) {
  return ensureInHand(bot, name);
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

/** 等身体离开目标格：脚抬过格子大半格。 */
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

/** 背包满时 mineflayer-collectblock 会先找箱子倒空，没配箱子就抛 NoChests。 */
function pickupFailure(error) {
  if (error && error.code === 'NoChests') {
    return new Error('背包已满，捡起来的东西没地方放：先存进箱子或丢掉多余物品，再来捡');
  }
  return error;
}

/** 让采集插件在时限内干活，到点取消插件任务并抛 collect_timeout。 */
function collectWithin(bot, targets, timeoutMs) {
  return new Promise((resolve, reject) => {
    let settled = false;
    const timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      try {
        const stop = bot.collectBlock.cancelTask();
        if (stop && typeof stop.catch === 'function') stop.catch(() => {});
      } catch (error) { /* 任务已结束 */ }
      const error = new Error('采集超时');
      error.code = 'collect_timeout';
      reject(error);
    }, Math.max(1, timeoutMs));
    if (timer.unref) timer.unref();
    bot.collectBlock.collect(targets, { ignoreNoPath: true }).then(
      (value) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        resolve(value);
      },
      (error) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        reject(error);
      },
    );
  });
}

/** 带超时的等待；超时后原 promise 的结果丢弃，不留下未处理的 rejection。 */
function withDeadline(promise, timeoutMs, text) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(text)), Math.max(1, timeoutMs));
    if (timer.unref) timer.unref();
    promise.then((value) => {
      clearTimeout(timer);
      resolve(value);
    }, (error) => {
      clearTimeout(timer);
      reject(error);
    });
  });
}

/** 收尾捡一次附近的掉落物，names 限定种类；返回捡到的件数与仍在地上的件数。 */
async function pickupDrops(bot, radius, timeoutMs, names) {
  if (!bot.collectBlock) return { picked: 0, left: 0, error: '采集插件未加载' };
  const wanted = names && names.length ? new Set(names) : null;
  const nearby = () => {
    const out = [];
    for (const entity of Object.values(bot.entities || {})) {
      if (!entity || !entity.position || entity === bot.entity) continue;
      if (typeof entity.getDroppedItem !== 'function') continue;
      const dropped = entity.getDroppedItem();
      if (!dropped) continue;
      if (wanted && !wanted.has(dropped.name)) continue;
      if (bot.entity.position.distanceTo(entity.position) > radius) continue;
      out.push(entity);
    }
    return out;
  };
  for (let attempt = 0; attempt < 4; attempt += 1) {
    // 刚挖掉的方块要等服务器把掉落物实体同步过来
    const drops = nearby();
    if (drops.length) {
      try {
        await collectWithin(bot, drops, timeoutMs);
      } catch (error) { /* 捡不到留在原地，按重数的结果报数 */ }
      // 插件带 ignoreNoPath，resolve 不代表走到了，只能按剩几个判成败
      const left = nearby().length;
      return { picked: Math.max(0, drops.length - left), left, error: '' };
    }
    if (attempt < 3) await pause(250);
  }
  return { picked: 0, left: 0, error: '' };
}

/** 发一次下马交互并等 dismount 事件；返回是否已经离开载具。 */
function waitDismount(bot, timeoutMs) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      bot.removeListener('dismount', onDismount);
      resolve(!bot.vehicle);
    };
    const timer = setTimeout(finish, timeoutMs);
    const onDismount = () => finish();
    bot.once('dismount', onDismount);
    try { bot.dismount(); } catch (error) { /* 已断开 */ }
  });
}

/** 从当前载具下来，等服务器确认；没骑乘返回空串。 */
async function dismountVehicle(bot) {
  if (!bot.vehicle) return '';
  const name = bot.vehicle.name || '';
  if (await waitDismount(bot, 800)) return name;
  // 新版下船按潜行，dismount 的 jump 包不一定生效
  try {
    bot.setControlState('sneak', true);
    await pause(800);
    bot.setControlState('sneak', false);
  } catch (error) { /* 已断开 */ }
  if (await waitDismount(bot, 1200)) return name;
  throw new Error(`没能从 ${name || '载具'} 上下来`);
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
    if (!spot || !isEmptySpot(spot)) {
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

/** 目标点：寻路用；pathfinder 延迟到调用时取。 */
function goalsNear(x, y, z, range) {
  const { goals } = require('mineflayer-pathfinder');
  return new goals.GoalNear(x, y, z, range);
}

// 踏不上去的液体方块：水面、岩浆面都不能当落脚点
const LIQUID_BLOCK = /^(water|lava)/;

/** 这一格能不能站人：脚下实心非液体，本身与头顶都不挡路。 */
function standableAt(bot, point) {
  const below = bot.blockAt(point.offset(0, -1, 0));
  if (!below || below.boundingBox === 'empty' || LIQUID_BLOCK.test(below.name)) return false;
  for (const dy of [0, 1]) {
    const cell = bot.blockAt(point.offset(0, dy, 0));
    // 未加载的区块按站不住处理，交给水平寻路兜住
    if (!cell) return false;
    if (cell.boundingBox !== 'empty' || LIQUID_BLOCK.test(cell.name)) return false;
  }
  return true;
}

/** 该格是挡路的实心方块：非空气、非液体。 */
function isSolidAt(bot, point) {
  const cell = bot.blockAt(point);
  if (!cell) return false;
  return cell.boundingBox !== 'empty' && !LIQUID_BLOCK.test(cell.name);
}

/**
 * 到某点的寻路目标：能站人时按三维距离走，水面、悬空这类站不住的点只按水平距离。
 *
 * 目标格本身是实心方块（矿石、树干这类要挖要碰的对象）时站不上去，但纵向距离必须算进去，
 * 否则站在地表会被判成「已经到了地下的目标」。液体与空气格仍按水平距离。
 */
function goalsFor(bot, x, y, z, range) {
  const { goals } = require('mineflayer-pathfinder');
  const point = new Vec3(Math.floor(x), Math.floor(y), Math.floor(z));
  if (standableAt(bot, point) || isSolidAt(bot, point)) {
    return new goals.GoalNear(x, y, z, range);
  }
  return new goals.GoalNearXZ(x, z, range);
}

module.exports = {
  waitReplies, placeAt, placeReport, isInteractive, blocksSelf, hasSupport, cropAge,
  isEmptySpot,
  bestBlock, waitForClear,
  waitForGround, waitForAirborne, pause, placeCraftingTable, goalsNear, goalsFor,
  standableAt, collectWithin, pickupDrops, pickupFailure, dismountVehicle, withDeadline,
  holdBlockForPlace, ensureInHand,
  relativeTo,
  MATURE_AGE, CROP_NAMES, CROP_DROPS, HOE, ANIMAL_FOOD, MAX_FILL, MAX_BONEMEAL, BUILD_PREFERENCE, MAX_DIG_AREA, MAX_PLACE_MANY,
  GESTURE_HOLD_MS, GESTURE_GAP_MS, MAX_GESTURE_COUNT, PICKUP_RADIUS, PICKUP_TIMEOUT_MS,
  TOSS_SETTLE_MS, HARVEST_PICKUP_RADIUS,
};