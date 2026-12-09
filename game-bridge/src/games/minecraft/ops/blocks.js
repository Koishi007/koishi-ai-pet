'use strict';

/** 方块与物品类 op：挖、放、采、填、捡、装备、丢弃、存取。 */

const { Vec3 } = require('vec3');
const { requireBot, itemByName, unknownBlock, haltPath, nameOf, vecOf,
  notFoundResult, ENTITY_KEYS, TREE_BLOCK, treeLike } = require('../util');
const { point, box } = require('../structures');
const perception = require('../perception');
const { walkNear, walkTo, VERTICAL_HINT_MIN } = require('../navigation');
const {
  placeAt, hasSupport, bestBlock, waitForGround, pause, blocksSelf, goalsNear, goalsFor,
  relativeTo, collectWithin, pickupDrops, pickupFailure, holdBlockForPlace, ensureInHand,
  isEmptySpot, isInteractive,
  MAX_FILL, MAX_DIG_AREA, MAX_PLACE_MANY,
  PICKUP_RADIUS, PICKUP_TIMEOUT_MS, TOSS_SETTLE_MS,
} = require('../primitives');
const { liquidOf, isSource, fillBucket, bucketEffect, pourBucket, pourTarget,
  EMPTY_BUCKET } = require('./fluids');
const { Op } = require('../../../runtime/op');

// 可放入物品的容器；只能打开界面的方块见 WINDOW_BLOCKS
const CONTAINER_BLOCKS = new Set(('chest trapped_chest ender_chest barrel hopper dispenser '
  + 'dropper shulker_box white_shulker_box orange_shulker_box magenta_shulker_box '
  + 'light_blue_shulker_box yellow_shulker_box lime_shulker_box pink_shulker_box '
  + 'gray_shulker_box light_gray_shulker_box cyan_shulker_box purple_shulker_box '
  + 'blue_shulker_box brown_shulker_box green_shulker_box red_shulker_box '
  + 'black_shulker_box').split(' '));

const WINDOW_BLOCKS = new Set([...CONTAINER_BLOCKS,
  'furnace', 'lit_furnace', 'blast_furnace', 'lit_blast_furnace',
  'smoker', 'lit_smoker', 'brewing_stand',
  'enchanting_table', 'crafting_table', 'crafting_table', 'anvil', 'chipped_anvil',
  'damaged_anvil',
  'grindstone', 'stonecutter', 'loom', 'cartography_table', 'smithing_table',
  'fletching_table', 'beacon', 'lectern', 'composter', 'jukebox']);

// 不传坐标时查找最近容器的半径，单位格
const CONTAINER_SCAN = 24;

// 一格都没放上时，连续跳过该格数即抛错
const FILL_GIVE_UP = 3;

// 挖后确认方块消失的间隔，单位毫秒
const DIG_CONFIRM_MS = 200;

// mineflayer 的 canDigBlock 上限 5.1，留余量给站位误差
const DIG_REACH = 4.5;

// 挖前走近到目标格的距离，单位格
const DIG_APPROACH_RANGE = 3;

// 挖前走近的时限，单位毫秒；走不过去交给够不着判断
const DIG_APPROACH_MS = 8000;

// budgetMs 无有效值时的挖掘预算，单位毫秒
const DIG_RETRY_MAX_MS = 15000;

// 装备后等背包同步再读槽位，单位毫秒
const EQUIP_CONFIRM_MS = 300;

const JUNK_ITEMS = /^(rotten_flesh|poisonous_potato|spider_eye|bone|string|gunpowder|flint|gravel|dirt|sand|andesite|diorite|granite|tuff|netherrack)$/;

// 等界面弹出的上限，单位毫秒；openBlock 对打不开的方块不返回
const OPEN_WINDOW_MS = 5000;

/** 最近的储物容器，熔炉等界面方块不算。 */
function nearestContainer(bot, maxDistance = CONTAINER_SCAN) {
  if (!bot || typeof bot.findBlocks !== 'function' || !bot.entity) return null;
  const positions = bot.findBlocks({
    matching: (block) => block && CONTAINER_BLOCKS.has(block.name),
    maxDistance,
    count: 16,
  }) || [];
  const here = bot.entity.position;
  let best = null;
  for (const position of positions) {
    const distance = here ? here.distanceTo(position) : 0;
    if (!best || distance < best.distance) best = { position, distance };
  }
  return best ? bot.blockAt(best.position) : null;
}

/** 打开方块界面，打不开或超时返回 null。 */
async function openWindow(bot, block, timeoutMs) {
  let expired = null;
  const opened = await Promise.race([
    bot.openBlock(block),
    new Promise((resolve) => {
      expired = setTimeout(() => resolve(null), Math.max(1, timeoutMs));
      if (expired.unref) expired.unref();
    }),
  ]);
  clearTimeout(expired);
  if (opened) return opened;
  // 迟到的界面会占用 currentWindow，需要关闭
  bot.once('windowOpen', (late) => {
    try { late.close(); } catch (error) { /* 已经关掉 */ }
  });
  return null;
}

/** 物品名列表，分隔符为英文或中文逗号、空格。 */
function namesOf(value) {
  if (Array.isArray(value)) return value.map((item) => String(item).trim()).filter(Boolean);
  return String(value || '').split(/[,，\s]+/).filter(Boolean);
}

/** 区域中心格，坐标向下取整。 */
function centerOf(low, high) {
  return new Vec3(Math.floor((low.x + high.x) / 2), Math.floor((low.y + high.y) / 2),
    Math.floor((low.z + high.z) / 2));
}

function itemCount(bot, name) {
  return ((bot.inventory && bot.inventory.items()) || [])
    .filter((item) => item.name === name)
    .reduce((sum, item) => sum + item.count, 0);
}

class DigOp extends Op {
  async execute() {

    const bot = this.ctx.bot;
    const missed = notFoundResult(this.args);
    if (missed) return missed;
    const dest = point(this.args);
    const block = bot.blockAt(dest);
    if (!block) throw new Error('该坐标没有方块');
    if (block.boundingBox === 'empty') {
      throw new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 是 ${block.name}，没有可挖的方块`);
    }
    if (!inReach(bot, block)) {
      await walkNear(this.ctx, dest, DIG_APPROACH_RANGE,
        this.within(DIG_APPROACH_MS));
    }
    if (!inReach(bot, block)) {
      const dy = Math.round(block.position.y - bot.entity.position.y);
      const hint = Math.abs(dy) > 2
        ? `${Math.abs(dy)} 格${dy < 0 ? '深' : '高'}，先逐格挖通或搭路过去`
        : '先 goto 到它旁边再试';
      throw new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 的 ${block.name} 够不着：${hint}`);
    }
    if (bot.tool && typeof bot.tool.equipForBlock === 'function') {
      await bot.tool.equipForBlock(block, { requireHarvest: true }).catch(() => {});
    }
    const budget = this.remainingMs();
    const attempts = await digUntilGone(bot, block, budget);
    return { ok: true, data: {
      headline: `挖掉了 ${block.name}${attempts > 1 ? `（挖了 ${attempts} 次）` : ''}`,
      item: block.name,
      attempts,
      position: vecOf(block),
    } };
  }
}

/** 按眼高基准判断方块是否够得着，与 mineflayer canDigBlock 一致。 */
function inReach(bot, block) {
  const here = bot && bot.entity && bot.entity.position;
  if (!here || !block) return false;
  const eye = here.offset(0, bot.entity.eyeHeight || 1.65, 0);
  return eye.distanceTo(block.position.offset(0.5, 0.5, 0.5)) <= DIG_REACH;
}

const PROTECTED_BLOCKS = new Set([...CONTAINER_BLOCKS,
  'crafting_table', 'furnace', 'blast_furnace', 'smoker', 'enchanting_table', 'brewing_stand',
  'beacon', 'respawn_anchor', 'bell', 'campfire', 'soul_campfire', 'lectern', 'composter',
  'stonecutter', 'grindstone', 'loom', 'cartography_table', 'fletching_table', 'smithing_table',
  'anvil', 'chipped_anvil', 'damaged_anvil', 'jukebox', 'beehive', 'bee_nest']);

const PROTECTED_SUFFIX = /(_door|_trapdoor|_bed|_sign|_banner)$/;

// 让开时依次尝试的方向，先直走后斜走
const SIDESTEPS = [[1, 0], [-1, 0], [0, 1], [0, -1], [1, 1], [1, -1], [-1, 1], [-1, -1]];

function isProtectedBlock(name) {
  return PROTECTED_BLOCKS.has(name) || PROTECTED_SUFFIX.test(name);
}

/** 挖到方块消失为止，服务器未确认则重挖，超出预算抛错。 */
async function digUntilGone(bot, block, budgetMs) {
  const position = block.position.clone();
  const name = block.name;
  const left = Number(budgetMs);
  const budget = Number.isFinite(left) ? Math.max(1000, left) : DIG_RETRY_MAX_MS;
  const deadline = Date.now() + budget;
  let attempts = 0;
  let lastError = null;
  while (!blockGone(bot, position, name)) {
    if (Date.now() >= deadline) break;
    const current = bot.blockAt(position);
    if (!current) break;
    if (!inReach(bot, current)) {
      throw new Error(`挖不掉 ${name}：够不着，要走过去才能挖`);
    }
    attempts += 1;
    try {
      // bot.dig 第二参数 true 表示转向到位但不等动画结束
      await bot.dig(current, true);
      lastError = null;
    } catch (error) {
      lastError = error;
      if (/is Infinity/.test(String(error && error.message))) break;
    }
    // bot.dig 返回时方块通常已消失，未消失说明服务器没认这次破坏
    if (blockGone(bot, position, name)) break;
    await pause(DIG_CONFIRM_MS);
  }
  if (blockGone(bot, position, name)) return attempts;
  if (lastError && /is Infinity/.test(String(lastError.message))) {
    throw new Error(`挖不掉 ${name}：手上没有能挖它的工具`);
  }
  throw new Error(`挖不掉 ${name}：服务器没认这次破坏，试了 ${attempts} 次`);
}

function blockGone(bot, position, name) {
  const current = bot.blockAt(position);
  return isEmptySpot(current) || current.name !== name;
}

/** 清掉目标格并返回方块名，原本为空返回空串。 */
async function clearSpot(bot, dest, timeoutMs) {
  const block = bot.blockAt(dest);
  if (isEmptySpot(block)) return '';
  if (isProtectedBlock(block.name)) {
    throw new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 是 ${block.name}，挖掉会毁掉里面的东西`);
  }
  if (blocksSelf(bot, dest)) {
    throw new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 是自己站的那格`);
  }
  if (bot.tool && typeof bot.tool.equipForBlock === 'function') {
    await bot.tool.equipForBlock(block, { requireHarvest: true }).catch(() => {});
  }
  await digUntilGone(bot, block, timeoutMs);
  return block.name;
}

/** 从目标列走开一格，离开该列才算成功，走不了返回 false。 */
async function leaveColumn(ctx, dest, timeoutMs) {
  const bot = ctx.bot;
  const here = bot.entity.position.floored();
  for (const [dx, dz] of SIDESTEPS) {
    const x = here.x + dx;
    const z = here.z + dz;
    if (x === dest.x && z === dest.z) continue;
    const below = bot.blockAt(new Vec3(x, here.y - 1, z));
    const feet = bot.blockAt(new Vec3(x, here.y, z));
    const head = bot.blockAt(new Vec3(x, here.y + 1, z));
    if (!below || below.boundingBox === 'empty') continue;
    if (!isEmptySpot(feet) || !isEmptySpot(head)) continue;
    try {
      // range 0 要求精确到格，取 1 会在原地即判到达
      await walkTo(ctx, `让开 (${dest.x}, ${dest.y}, ${dest.z})`,
                   goalsNear(x, here.y, z, 0), timeoutMs);
    } catch (error) { /* 这格走不过去，换下一格 */ }
    const after = bot.entity.position.floored();
    if (after.x !== dest.x || after.z !== dest.z) return true;
  }
  return false;
}

/** 目标格压在身上时先让开，未压身或已让开返回 true。 */
async function makeRoomForPlace(ctx, dest, timeoutMs) {
  if (!blocksSelf(ctx.bot, dest)) return true;
  return leaveColumn(ctx, dest, timeoutMs);
}

class PlaceOp extends Op {
  async execute() {

    const bot = this.ctx.bot;
    const missed = notFoundResult(this.args, '要放的坐标');
    if (missed) return missed;
    let dest = point(this.args);
    if (this.args.rel) dest = relativeTo(bot, dest);
    // block 指要放的方块名；item 指 find_blocks 结果里的方块，两者不用同一个键
    const wanted = String(this.args.block || '').trim();
    if (!wanted) throw new Error('place 缺少 block 参数');
    const ready = await holdBlockForPlace(bot, wanted);
    if (!ready.ok) return ready;
    const item = ready.item;
    await walkNear(this.ctx, dest, 4, this.within(8000));
    if (bot.entity && bot.entity.position.distanceTo(dest) > 4.5) {
      throw new Error(`走不到 (${dest.x}, ${dest.y}, ${dest.z}) 附近，够不着`);
    }
    if (!(await makeRoomForPlace(this.ctx, dest, this.within(5000)))) {
      throw new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 是自己站的那格，周围没有能站的空位`);
    }
    const replaced = await clearSpot(bot, dest, this.within(10000));
    await placeAt(bot, item, dest);
    return { ok: true, data: {
      headline: `在 (${dest.x}, ${dest.y}, ${dest.z}) 放了 ${item.name}`
        + (replaced ? `，先挖掉了 ${replaced}` : ''),
      item: item.name,
      position: vecOf({ position: dest }),
      replaced,
    } };
  }
}

class CollectOp extends Op {
  async execute() {

    const bot = this.ctx.bot;
    const name = nameOf(this.args);
    const bad = unknownBlock(bot, name);
    if (bad) throw new Error(bad);
    const wanted = Math.max(1, Number(this.args.count || 1));
    const distance = Number(this.args.maxDistance || 48);
    if (!bot.collectBlock) throw new Error('采集插件未加载');
    // findBlocks 的 matching 收到的方块没有坐标，不能按坐标去重
    const positions = bot.findBlocks({
      matching: (candidate) => candidate && candidate.name === name,
      maxDistance: distance,
      count: Math.max(wanted, 32),
    });
    let targets = positions.map((position) => bot.blockAt(position)).filter(Boolean);
    if (TREE_BLOCK.test(name)) {
      // 建筑也用同名木头，按名字无法区分
      const trees = targets.filter((block) => treeLike(bot, block));
      if (!trees.length) {
        throw new Error(`${distance} 格内没有树，${name} 的那块可能是建筑`);
      }
      targets = trees;
    }
    targets = targets.slice(0, wanted);
    if (!targets.length) throw new Error(`${distance} 格内没找到 ${name}`);
    const deadline = Date.now() + this.remainingMs();
    let done = 0;
    let lastError = null;
    let timedOut = false;
    for (const block of targets) {
      if (this.cancelled) throw new Error('已取消');
      const left = deadline - Date.now();
      if (left <= 0) {
        timedOut = true;
        break;
      }
      try {
        await collectWithin(bot, [block], left);
        // 采集插件按本地时长发包，不等服务器确认，未挖掉的在此补挖
        if (!blockGone(bot, block.position, block.name)) {
          await digUntilGone(bot, block, Math.max(1000, deadline - Date.now()));
        }
        done += 1;
      } catch (error) {
        if (error && error.code === 'collect_timeout') {
          timedOut = true;
          break;
        }
        lastError = pickupFailure(error);
      }
    }
    const tail = this.remainingMs();
    let pickup = { picked: 0, left: 0, error: '' };
    if (!timedOut && tail > 0) {
      pickup = await pickupDrops(bot, PICKUP_RADIUS, Math.min(PICKUP_TIMEOUT_MS, tail));
    }
    if (!done && !timedOut) throw lastError || new Error(`没采到 ${name}`);
    if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
    if (!done) {
      const first = targets[0];
      const dy = Math.round(first.position.y - bot.entity.position.y);
      const where = Math.abs(dy) >= 4 ? `，目标在${dy > 0 ? '上' : '下'}方 ${Math.abs(dy)} 格` : '';
      const why = lastError && lastError.message ? `；最后报错：${lastError.message}` : '';
      return { ok: false, code: 'collect_timeout',
        reason: `一个 ${name} 也没采到：${targets.length} 个目标都没走通${where}${why}` };
    }
    const notes = [];
    if (timedOut) notes.push('到时限');
    const skipped = targets.length - done;
    if (skipped > 0 && !timedOut) notes.push(`${skipped} 个走不过去`);
    if (pickup.left) notes.push(`还有 ${pickup.left} 件掉落物没捡起`);
    return { ok: true, data: {
      headline: `采集 ${done} 个 ${name}${notes.length ? `（${notes.join('，')}）` : ''}`,
      item: name,
      count: done,
      requested: wanted,
      picked: pickup.picked,
      left: pickup.left,
      timedOut,
    } };
  }
}

// 区域取自 area 对象或平铺的 x1..z2，rel 时两角按 bot 位置换算
function boxOf(bot, args) {
  const bounds = box(args);
  if (!args.rel) return bounds;
  return { low: relativeTo(bot, bounds.low), high: relativeTo(bot, bounds.high) };
}

class FillOp extends Op {
  async execute() {

    const bot = this.ctx.bot;
    const wanted = String(this.args.block || '').trim();
    const ready = await holdBlockForPlace(bot, wanted);
    if (!ready.ok) return ready;
    const { low, high } = boxOf(bot, this.args);
    const volume = (high.x - low.x + 1) * (high.y - low.y + 1) * (high.z - low.z + 1);
    if (volume > MAX_FILL) {
      throw new Error(`一次最多填 ${MAX_FILL} 格，这次是 ${volume} 格`);
    }
    const hollow = Boolean(this.args.hollow);
    await walkNear(this.ctx, centerOf(low, high), 5);
    if (bot.entity.position.distanceTo(low) > 8
        && bot.entity.position.distanceTo(high) > 8) {
      throw new Error(`走不到 (${low.x}, ${low.y}, ${low.z}) 到 (${high.x}, ${high.y}, ${high.z}) 附近`);
    }
    const targets = [];
    for (let y = low.y; y <= high.y; y += 1) {
      for (let x = low.x; x <= high.x; x += 1) {
        for (let z = low.z; z <= high.z; z += 1) {
          // hollow 只放外壳
          if (hollow && x !== low.x && x !== high.x && y !== low.y && y !== high.y
              && z !== low.z && z !== high.z) continue;
          targets.push(new Vec3(x, y, z));
        }
      }
    }
    // 自下而上填，上层格子需要下层已放好
    targets.sort((left, right) => left.y - right.y);
    const placeCell = async (item, dest) => {
      if (!(await makeRoomForPlace(this.ctx, dest, this.within(5000)))) return false;
      await clearSpot(bot, dest, this.within(10000));
      await placeAt(bot, item, dest);
      return true;
    };
    let placed = 0;
    let skipped = 0;
    let expired = false;
    const failed = [];
    const deferred = [];
    const noteFail = (dest, reason) => {
      if (failed.length < 3) {
        failed.push({ x: dest.x, y: dest.y, z: dest.z, reason });
      }
    };
    const giveUp = () => {
      if (placed || skipped < FILL_GIVE_UP) return;
      throw new Error(`一格也没填上：${failed[0] ? failed[0].reason : '这些格子都放不了'}`);
    };
    for (const dest of targets) {
      if (this.cancelled) throw new Error('已取消');
      if (this.remainingMs() <= 0) { expired = true; break; }
      const item = itemByName(bot, wanted);
      if (!item) break;
      if (!hasSupport(bot, dest)) {
        deferred.push(dest);
        continue;
      }
      try {
        if (await placeCell(item, dest)) placed += 1;
        else {
          skipped += 1;
          noteFail(dest, '这格是自己站的位置，周围没有能站的空位');
        }
      } catch (error) {
        skipped += 1;
        noteFail(dest, error && error.message ? error.message : '没放上');
      }
      giveUp();
    }
    // 首遍无支撑的格子延后到下层填好后重试
    if (!expired) {
      for (const dest of deferred) {
        if (this.cancelled) throw new Error('已取消');
        if (this.remainingMs() <= 0) { expired = true; break; }
        const item = itemByName(bot, wanted);
        if (!item) break;
        if (!hasSupport(bot, dest)) {
          skipped += 1;
          noteFail(dest, '四周没有能倚靠的方块');
          giveUp();
          continue;
        }
        try {
          if (await placeCell(item, dest)) placed += 1;
          else {
            skipped += 1;
            noteFail(dest, '这格是自己站的位置，周围没有能站的空位');
          }
        } catch (error) {
          skipped += 1;
          noteFail(dest, error && error.message ? error.message : '没放上');
        }
        giveUp();
      }
    }
    const note = expired ? '（到时限）' : (skipped ? `，${skipped} 格没放上` : '');
    return { ok: true, data: {
      headline: `填了 ${placed}/${targets.length} 格 ${wanted}${note}`,
      item: wanted,
      count: placed,
      placed, skipped, failed, timedOut: expired,
    } };
  }
}

class DigAreaOp extends Op {
  async execute() {

    const bot = this.ctx.bot;
    const { low, high } = boxOf(bot, this.args);
    const volume = (high.x - low.x + 1) * (high.y - low.y + 1) * (high.z - low.z + 1);
    if (volume > MAX_DIG_AREA) {
      throw new Error(`一次最多清 ${MAX_DIG_AREA} 格，这次是 ${volume} 格`);
    }
    const targets = [];
    for (let y = high.y; y >= low.y; y -= 1) {
      for (let x = low.x; x <= high.x; x += 1) {
        for (let z = low.z; z <= high.z; z += 1) {
          const block = bot.blockAt(new Vec3(x, y, z));
          if (block && block.boundingBox !== 'empty') targets.push(block);
        }
      }
    }
    if (!targets.length) {
      return { ok: true, data: {
        headline: '这片区域已经是空的', dug: 0, skipped: 0, volume } };
    }
    await walkNear(this.ctx, centerOf(low, high), 6, this.within(8000));
    let dug = 0;
    let expired = false;
    const failed = [];
    for (const block of targets) {
      if (this.cancelled) throw new Error('已取消');
      if (this.remainingMs() <= 0) { expired = true; break; }
      try {
        // 从上往下拆，减少塌方
        await walkNear(this.ctx, block.position, 4, this.within(8000));
        if (bot.tool && typeof bot.tool.equipForBlock === 'function') {
          await bot.tool.equipForBlock(block, { requireHarvest: true }).catch(() => {});
        }
        await digUntilGone(bot, block, Math.max(1000, this.remainingMs()));
        dug += 1;
      } catch (error) {
        failed.push({ ...vecOf(block), reason: error.message });
      }
    }
    return { ok: true, data: {
      headline: `清掉 ${dug}/${targets.length} 格${expired ? '（到时限）' : ''}`,
      dug, skipped: failed.length, volume, timedOut: expired,
      failed: failed.slice(0, 5),
    } };
  }
}

class PlaceManyOp extends Op {
  async execute() {

    const bot = this.ctx.bot;
    const wanted = String(this.args.block || '').trim();
    const ready = await holdBlockForPlace(bot, wanted);
    if (!ready.ok) return ready;
    const raw = Array.isArray(this.args.cells) ? this.args.cells : [];
    if (!raw.length) throw new Error('cells 为空');
    if (raw.length > MAX_PLACE_MANY) {
      throw new Error(`一次最多放 ${MAX_PLACE_MANY} 格，这次是 ${raw.length} 格`);
    }
    const points = raw.map((item) => {
      const one = point(item);
      return this.args.rel ? relativeTo(bot, one) : one;
    }).sort((left, right) => left.y - right.y);
    let placed = 0;
    let expired = false;
    const failed = [];
    for (const dest of points) {
      if (this.cancelled) throw new Error('已取消');
      if (this.remainingMs() <= 0) { expired = true; break; }
      const item = itemByName(bot, wanted);
      if (!item) {
        failed.push({ ...vecOf({ position: dest }), reason: `方块用完了：${wanted}` });
        break;
      }
      try {
        await walkNear(this.ctx, dest, 4, this.within(8000));
        if (!(await makeRoomForPlace(this.ctx, dest, this.within(5000)))) {
          throw new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 是自己站的那格，周围没有能站的空位`);
        }
        await clearSpot(bot, dest, this.within(10000));
        await placeAt(bot, item, dest);
        placed += 1;
      } catch (error) {
        failed.push({ ...vecOf({ position: dest }), reason: error.message });
      }
    }
    this.note(failed.length ? `${failed.slice(0, 3).map((one) => one.reason).join('；')}` : '');
    return { ok: true, data: {
      headline: `放了 ${placed}/${points.length} 格 ${wanted}${expired ? '（到时限）' : ''}`,
      item: wanted,
      placed, skipped: failed.length, timedOut: expired,
      failed: failed.slice(0, 5),
    } };
  }
}

class PillarOp extends Op {
  async execute() {

    const bot = this.ctx.bot;
    const count = Math.min(16, Math.max(1, Number(this.args.count || 3)));
    const wanted = String(this.args.block || '').trim();
    const chosen = wanted ? itemByName(bot, wanted) : bestBlock(bot);
    if (!chosen) {
      return wanted
        ? { ok: false, code: 'item_missing', reason: `背包里没有 ${wanted}` }
        : { ok: false, code: 'item_missing', reason: '背包里没有能垫脚的方块' };
    }
    if (!(bot.registry && bot.registry.blocksByName && bot.registry.blocksByName[chosen.name])) {
      throw new Error(`${chosen.name} 不是方块，垫不了`);
    }
    const ready = await holdBlockForPlace(bot, chosen.name);
    if (!ready.ok) return ready;
    const startY = bot.entity.position.y;
    let placed = 0;
    let stopReason = '';
    for (let i = 0; i < count; i += 1) {
      if (this.cancelled) { stopReason = '已取消'; break; }
      if (this.remainingMs() <= 0) { stopReason = '到时限'; break; }
      const item = itemByName(bot, chosen.name);
      if (!item) { stopReason = `方块用完了：${chosen.name}`; break; }
      if (!bot.heldItem || bot.heldItem.name !== chosen.name) {
        await bot.equip(item, 'hand');
      }
      await waitForGround(bot, 2000);
      // 脚踩在非整格方块上时，按脚下实心块取目标格
      const standing = bot.blockAt(bot.entity.position.offset(0, -0.1, 0));
      if (!standing || standing.boundingBox === 'empty') {
        stopReason = '脚下没有能靠着的方块';
        break;
      }
      const dest = standing.position.offset(0, 1, 0);
      const occupied = bot.blockAt(dest);
      if (!isEmptySpot(occupied)) {
        stopReason = `脚下那格是 ${occupied.name}，垫不上去`;
        break;
      }
      await bot.lookAt(dest.offset(0.5, 0.5, 0.5), true);
      bot.setControlState('jump', true);
      let ok = false;
      const deadline = Date.now() + 1500;
      try {
        while (!ok && Date.now() < deadline) {
          // 不 await：按住右键连续发包，失败由 catch 吞掉
          bot.placeBlock(standing, new Vec3(0, 1, 0)).catch(() => {});
          await new Promise((resolve) => setTimeout(resolve, 90));
          const now = bot.blockAt(dest);
          if (now && now.name === chosen.name) ok = true;
        }
      } finally {
        try { bot.setControlState('jump', false); } catch (error) { /* 已断开 */ }
      }
      if (!ok) {
        stopReason = '跳起来也没放上去，头顶可能被挡住';
        break;
      }
      placed += 1;
      await waitForGround(bot, 1500);
    }
    if (!placed) throw new Error(stopReason || '一块都没垫上去');
    await waitForGround(bot, 2000);
    const height = Math.round((bot.entity.position.y - startY) * 10) / 10;
    return { ok: true, data: {
      headline: `垫了 ${placed} 格，升高 ${height} 格${stopReason ? `，后面停住：${stopReason}` : ''}`,
      item: chosen.name,
      count: placed,
      placed, height,
    } };
  }
}

/** 丢弃 JUNK_ITEMS 腾出空位，返回丢弃的堆数。 */
async function makeRoom(bot) {
  const items = (bot.inventory && bot.inventory.items()) || [];
  const junk = items.filter((item) => JUNK_ITEMS.test(item.name));
  let freed = 0;
  for (const item of junk) {
    if (typeof bot.inventory.emptySlotCount === 'function' && bot.inventory.emptySlotCount() > 1) break;
    try {
      await bot.toss(item.type, null, item.count);
      freed += 1;
    } catch (error) {
      break;
    }
  }
  return freed;
}

class PickupOp extends Op {
  async execute() {

    const bot = this.ctx.bot;
    if (!bot.collectBlock) throw new Error('采集插件未加载');
    const wanted = nameOf(this.args);
    const radius = Number(this.args.maxDistance || PICKUP_RADIUS);
    const targets = [];
    for (const entity of Object.values(bot.entities || {})) {
      if (!entity || !entity.position || entity === bot.entity) continue;
      if (typeof entity.getDroppedItem !== 'function') continue;
      const dropped = entity.getDroppedItem();
      if (!dropped) continue;
      if (wanted && dropped.name !== wanted) continue;
      const distance = bot.entity.position.distanceTo(entity.position);
      if (distance > radius) continue;
      targets.push({
        entity, name: dropped.name, count: Number(dropped.count) || 1, distance,
      });
    }
    if (!targets.length) {
      return { ok: true, data: {
        headline: wanted
          ? `${radius} 格内没有掉落物 ${wanted}`
          : `${radius} 格内没有掉落物`,
        item: wanted || '',
        count: 0,
        picked: 0,
        freed: 0,
        timedOut: false,
        items: [],
      } };
    }
    targets.sort((left, right) => left.distance - right.distance);
    let freed = 0;
    if (typeof bot.inventory.emptySlotCount === 'function' && bot.inventory.emptySlotCount() === 0) {
      freed = await makeRoom(bot);
    }
    const gained = new Map();
    let done = 0;
    let picked = 0;
    let lastError = null;
    let timedOut = false;
    for (const target of targets) {
      if (this.cancelled) throw new Error('已取消');
      if (!target.entity.isValid) continue;
      const left = this.remainingMs();
      if (left <= 0) {
        timedOut = true;
        break;
      }
      try {
        await collectWithin(bot, [target.entity], Math.min(PICKUP_TIMEOUT_MS, left));
      } catch (error) {
        if (error && error.code === 'collect_timeout') {
          timedOut = true;
          break;
        }
        lastError = pickupFailure(error);
        haltPath(bot);
        continue;
      }
      done += 1;
      picked += target.count;
      gained.set(target.name, (gained.get(target.name) || 0) + target.count);
    }
    if (!done && !timedOut) throw lastError || new Error('一个也没捡起来');
    if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
    const detail = [...gained].map(([name, count]) => `${name}×${count}`).join('、');
    return { ok: true, data: {
      headline: `捡起 ${picked} 个：${detail}${timedOut ? '（到时限）' : ''}`
        + (freed ? `（背包满，先丢了 ${freed} 类杂物）` : ''),
      item: wanted || '',
      count: picked,
      picked,
      freed,
      timedOut,
      items: [...gained.entries()].map(([name, count]) => ({ name, count })),
    } };
  }
}

// 对外槽位名用 MC 说法；torso 是 mineflayer 内部名，仅 equip 时用
const SLOT_DESTINATIONS = {
  head: 'head', chest: 'torso', legs: 'legs', feet: 'feet',
  hand: 'hand', 'off-hand': 'off-hand',
};

const COMPONENT_SLOTS = {
  head: 'head', chest: 'chest', legs: 'legs', feet: 'feet',
  main_hand: 'hand', off_hand: 'off-hand',
};

// 无组件信息的旧协议按物品名后缀兜底
const EQUIP_SLOTS = [
  [/_helmet$|_skull$|_head$|carved_pumpkin$/, 'head'],
  [/_chestplate$|^elytra$/, 'chest'],
  [/_leggings$/, 'legs'],
  [/_boots$/, 'feet'],
];

const OFF_HAND_ITEMS = /^(shield|totem_of_undying)$/;

/** 物品自带的穿戴槽位，1.20.5 起由服务端随物品下发。 */
function declaredSlotOf(item) {
  const component = item && item.componentMap && item.componentMap.get('equippable');
  const slot = component && component.data && component.data.slot;
  return COMPONENT_SLOTS[String(slot || '')] || '';
}

/** 依次按副手规则、物品组件、名字后缀决定槽位，兜底 hand。 */
function equipSlotFor(item) {
  const name = String((item && item.name) || '');
  if (OFF_HAND_ITEMS.test(name)) return 'off-hand';
  const declared = declaredSlotOf(item);
  if (declared) return declared;
  const found = EQUIP_SLOTS.find(([pattern]) => pattern.test(name));
  return found ? found[1] : 'hand';
}

/** 槽位上的物品名；槽位用 mineflayer 内部名，副手固定读 slots[45]。 */
function equippedName(bot, destination) {
  if (destination === 'hand') return bot.heldItem ? bot.heldItem.name : null;
  if (destination === 'off-hand') {
    const offHand = bot.inventory.slots[45];
    return offHand ? offHand.name : null;
  }
  const worn = perception.armorState(bot)[destination];
  return worn ? worn.name : null;
}

class EquipOp extends Op {
  async execute() {

    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const bot = this.ctx.bot;
    const item = itemByName(bot, nameOf(this.args));
    if (!item) {
      return { ok: false, code: 'item_missing', reason: `背包里没有 ${nameOf(this.args)}` };
    }
    const slot = String(this.args.slot || '').trim() || equipSlotFor(item);
    if (slot === 'hand') {
      const ready = await ensureInHand(bot, item.name);
      if (!ready.ok) return ready;
      return { ok: true, data: {
        headline: `把 ${item.name} 拿到手上`,
        item: item.name,
        slot,
      } };
    }
    await bot.equip(item, SLOT_DESTINATIONS[slot] || slot);
    await pause(EQUIP_CONFIRM_MS);
    if (equippedName(bot, SLOT_DESTINATIONS[slot] || slot) !== item.name) {
      return { ok: false, code: 'equip_failed',
        reason: `${item.name} 没进 ${slot} 槽位，该格被别的物品占着` };
    }
    return { ok: true, data: {
      headline: `穿上 ${item.name}`,
      item: item.name,
      slot,
    } };
  }
}

class TossOp extends Op {
  async execute() {

    const bot = this.ctx.bot;
    const item = itemByName(bot, nameOf(this.args));
    if (!item) {
      return { ok: false, code: 'item_missing', reason: `背包里没有 ${nameOf(this.args)}` };
    }
    const wanted = Number(this.args.count || 0);
    const count = wanted > 0 ? Math.min(wanted, item.count) : item.count;
    const before = itemCount(bot, item.name);
    // 仰角归零后按当前水平朝向丢出，yaw 不变
    if (bot.entity && typeof bot.look === 'function') {
      await bot.look(bot.entity.yaw, 0, true);
    }
    await bot.toss(item.type, null, count);
    await pause(TOSS_SETTLE_MS);
    const left = itemCount(bot, item.name);
    if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
    // 数量未减少说明物品被捡回，按未丢出处理
    if (left > before - count) {
      return { ok: false, code: 'recollected',
        reason: `丢出的 ${item.name} 又被捡回来了（现有 ${left}，应有 ${before - count}）：`
          + '撞墙弹回，或随后又调了 pickup；换个朝向或走开两格再丢' };
    }
    return { ok: true, data: {
      headline: `丢出 ${item.name}×${count}`,
      item: item.name, count,
    } };
  }
}

/** 炉子燃烧状态；燃料点燃即离开槽位，只能靠 fuelSeconds 等字段判断。 */
function furnaceStateOf(box, block) {
  if (!/furnace|smoker|brewing/.test(block.name)) return {};
  const seconds = Number(box.fuelSeconds);
  const input = typeof box.inputItem === 'function' ? box.inputItem() : null;
  const fuel = typeof box.fuelItem === 'function' ? box.fuelItem() : null;
  return {
    burning: (Number.isFinite(seconds) && seconds > 0)
      || block.name === 'lit_furnace'
      || Boolean(block.getProperties && block.getProperties().lit === true),
    fuelSeconds: Number.isFinite(seconds) ? Math.round(seconds) : 0,
    input: input ? { name: input.name, count: input.count } : null,
    fuel: fuel ? { name: fuel.name, count: fuel.count } : null,
  };
}

/** 单格堆叠上限，取不到时按 64。 */
function stackSizeOf(item) {
  const size = Number(item && item.stackSize);
  return Number.isFinite(size) && size > 0 ? size : 64;
}

/** 容器剩余容量，同类半堆余量加空槽容量；无槽位信息返回 Infinity。 */
function containerRoom(box, item) {
  const start = Number(box.inventoryStart);
  if (!Number.isFinite(start)) return Infinity;
  const size = stackSizeOf(item);
  const used = (typeof box.containerItems === 'function' && box.containerItems()) || [];
  const room = used
    .filter((entry) => entry.type === item.type)
    .reduce((sum, entry) => sum + Math.max(0, size - (Number(entry.count) || 0)), 0);
  const empty = Math.max(0, start - used.length);
  return room + empty * size;
}

/** 背包剩余容量，同类半堆余量加空槽容量；无槽位信息返回 Infinity。 */
function inventoryRoom(box, item) {
  const slots = box.slots;
  const start = Number(box.inventoryStart);
  const end = Number(box.inventoryEnd);
  if (!Array.isArray(slots) || !Number.isFinite(start) || !Number.isFinite(end)) {
    return Infinity;
  }
  const size = stackSizeOf(item);
  let room = 0;
  for (let index = start; index < end; index += 1) {
    const entry = slots[index];
    if (!entry) room += size;
    else if (entry.type === item.type) {
      room += Math.max(0, size - (Number(entry.count) || 0));
    }
  }
  return room;
}

/** 容器里这类物品的件数，窗口没有计数能力时返回 null。 */
function containerCount(box, item) {
  if (typeof box.containerCount !== 'function') return null;
  return box.containerCount(item.type, null);
}

const NO_CONTAINER_ROOM = '容器没有可叠的位置';

/** 把容量类报错换成可操作的失败原因。 */
function roomReason(error) {
  const message = String((error && error.message) || error || '');
  if (/destination full|chest is full/i.test(message)) return NO_CONTAINER_ROOM;
  if (/inventory is full/i.test(message)) return '背包没有空格';
  return message || '存取失败';
}

class ContainerOp extends Op {
  async execute() {

    const bot = this.ctx.bot;
    const missed = notFoundResult(this.args, '要打开的坐标');
    if (missed) return missed;
    let block = null;
    const hasPoint = this.args.position != null || this.args.x != null;
    if (hasPoint) {
      const position = point(this.args);
      block = bot.blockAt(position);
      if (!block) return { ok: false, code: 'no_block', reason: '该坐标没有方块' };
    } else {
      block = nearestContainer(bot);
      if (!block) {
        return { ok: false, code: 'no_container',
          reason: `${CONTAINER_SCAN} 格内没有储物容器` };
      }
      await walkNear(this.ctx, block.position, 3, this.within(8000));
      block = bot.blockAt(block.position);
      if (!block) return { ok: false, code: 'no_block', reason: '走到跟前也没看到容器' };
    }
    if (!WINDOW_BLOCKS.has(block.name)) {
      return { ok: false, code: 'not_container',
        reason: `(${block.position.x}, ${block.position.y}, ${block.position.z}) 是 ${block.name}，打不开；`
          + '能开的有箱子、木桶、漏斗、潜影盒、熔炉、酿造台、工作台这类带界面的方块' };
    }
    const wantsPut = namesOf(this.args.put).length > 0;
    if (wantsPut && !CONTAINER_BLOCKS.has(block.name)) {
      return { ok: false, code: 'not_storage',
        reason: `${block.name} 不是储物容器，塞进去会卡在操作格里` };
    }
    const window = await openWindow(bot, block, this.within(OPEN_WINDOW_MS));
    if (!window) {
      return { ok: false, code: 'open_timeout',
        reason: `打开 ${block.name} 没有响应，界面没弹出来` };
    }
    try {
      const items = window.containerItems().map((item) => ({
        name: item.name, count: item.count,
      }));
      let moved = '';
      let taken = 0;
      let stored = 0;
      const missing = [];
      const missingTake = [];
      const skippedTake = [];
      for (const name of namesOf(this.args.take)) {
        const stacks = window.containerItems().filter((item) => item.name === name);
        if (!stacks.length) {
          missingTake.push(name);
          missing.push(name);
          continue;
        }
        const wanted = stacks.reduce((sum, item) => sum + item.count, 0);
        const first = stacks[0];
        const before = containerCount(window, first);
        const room = inventoryRoom(window, first);
        if (room <= 0) {
          skippedTake.push({ name, count: wanted, reason: '背包没有空格' });
          continue;
        }
        if (typeof bot.inventory.emptySlotCount === 'function'
            && bot.inventory.emptySlotCount() === 0) {
          // mineflayer 的 withdraw 在背包无空格时直接拒绝，同类可叠也不执行
          const stackRoom = Number.isFinite(room) ? room : 0;
          skippedTake.push({
            name, count: wanted,
            reason: stackRoom > 0
              ? `背包没有空格，同类物品还能叠 ${stackRoom} 个，需先腾一格`
              : '背包没有空格，需先腾一格',
          });
          continue;
        }
        let left = Math.min(wanted, room);
        let planned = 0;
        let failure = null;
        for (const item of stacks) {
          if (left <= 0) break;
          const take = Math.min(item.count, left);
          try {
            await window.withdraw(item.type, null, take);
            planned += take;
            left -= take;
          } catch (error) {
            failure = error;
            break;
          }
        }
        const after = containerCount(window, first);
        const got = before !== null && after !== null
          ? Math.max(0, before - after) : planned;
        if (got > 0) {
          taken += got;
          moved += `取出 ${name}×${got}；`;
        }
        if (got < wanted) {
          skippedTake.push({ name, count: wanted - got,
            reason: failure ? roomReason(failure) : '背包放不下' });
        }
      }
      const missingPut = [];
      const skippedPut = [];
      for (const name of namesOf(this.args.put)) {
        const stacks = bot.inventory.items().filter((item) => item.name === name);
        if (!stacks.length) {
          missingPut.push(name);
          missing.push(name);
          continue;
        }
        const wanted = stacks.reduce((sum, item) => sum + item.count, 0);
        const first = stacks[0];
        const before = containerCount(window, first);
        let planned = 0;
        let failure = null;
        for (const item of stacks) {
          const room = containerRoom(window, item);
          if (room <= 0) break;
          const take = Math.min(item.count, room);
          try {
            await window.deposit(item.type, null, take);
            planned += take;
          } catch (error) {
            failure = error;
            break;
          }
        }
        const after = containerCount(window, first);
        const storedNow = before !== null && after !== null
          ? Math.max(0, after - before) : planned;
        if (storedNow > 0) {
          stored += storedNow;
          moved += `存入 ${name}×${storedNow}；`;
        }
        if (storedNow < wanted) {
          skippedPut.push({ name, count: wanted - storedNow,
            reason: failure ? roomReason(failure) : NO_CONTAINER_ROOM });
        }
      }
      if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
      const state = furnaceStateOf(window, block);
      const note = missing.length ? `；缺 ${[...new Set(missing)].join('、')}` : '';
      const blocked = [
        skippedPut.length ? `没存下 ${skippedPut.length} 种` : '',
        skippedTake.length ? `没取出 ${skippedTake.length} 种` : '',
      ].filter(Boolean).join('、');
      const movedNote = moved ? `；${moved.replace(/；$/, '')}` : '';
      const burn = state.burning === undefined ? ''
        : (state.burning ? `；在烧，燃料还剩 ${state.fuelSeconds} 秒` : '；炉子没在烧');
      const full = wantsPut && stored === 0 && skippedPut.length > 0;
      const head = full
        ? `${block.name} 满了，一件也没存进去，换一个容器或先放新箱子`
        : `打开${block.name}：${items.length} 种物品`;
      return {
        ok: true,
        data: {
          headline: `${head}${burn}${movedNote}${blocked ? `；${blocked}` : ''}${note}`,
          position: vecOf(block),
          window: window.type || '',
          items,
          taken, stored, full,
          missingTake, missingPut, skippedTake, skippedPut,
          empty: missing.length > 0,
          ...state,
        },
      };
    } finally {
      try { window.close(); } catch (error) { /* 已关闭 */ }
    }
  }
}

// 右键可及距离，与 DIG_REACH 同一套眼高基准
const USE_REACH = 4.5;

// 右键前的走近距离与时限，走不到就报够不着
const USE_APPROACH_RANGE = 3;
const USE_APPROACH_MS = 6000;

// 右键实体时按名字查找的半径，单位格
const USE_ENTITY_SCAN = 32;

// 右键后等待界面弹出的时间，单位毫秒
const USE_WINDOW_WAIT_MS = 400;

/** 方块状态签名，名字加方块属性，属性变化即视为状态变化。 */
function blockSignature(block) {
  if (!block) return '';
  const props = typeof block.getProperties === 'function' ? block.getProperties() : null;
  return props ? `${block.name}:${JSON.stringify(props)}` : String(block.name || '');
}

/** 右键后等待界面，有则记下名字并关闭，残留界面会挡住后续动作。 */
async function settleWindow(bot, waitMs = USE_WINDOW_WAIT_MS) {
  await pause(waitMs);
  const window = bot.currentWindow;
  if (!window) return '';
  const label = window.title
    || String(window.type || '').replace('minecraft:', '')
    || '界面';
  try {
    await bot.closeWindow(window);
  } catch (error) { /* 已经关了 */ }
  return label;
}

class UseOp extends Op {
  async execute() {
    const bot = this.ctx.bot;
    // 手持盛装的桶时先按倒桶处理，不看右键方块
    const effect = bucketEffect(bot.heldItem);
    if (effect) {
      const dest = pourTarget(bot, this.args);
      // 喝奶与落点无关，其余要走到右键范围内视线才够得着
      if (!effect.drink) await this.approach(bot, dest, bot.heldItem.name);
      const poured = await pourBucket(bot, bot.heldItem, dest);
      if (poured) return poured;
    }
    // 有 name 走实体，有坐标走方块，都不给则用手中物品
    if (this.args.position === undefined && this.args.x === undefined) {
      const named = nameOf(this.args, ENTITY_KEYS);
      return named ? this.useEntity(bot, named) : this.useHeld(bot);
    }
    return this.useBlock(bot);
  }

  async useBlock(bot) {
    const missed = notFoundResult(this.args);
    if (missed) return missed;
    const dest = point(this.args);
    const block = bot.blockAt(dest);
    if (!block) throw new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 不在已加载的区块里`);
    if (liquidOf(block)) return this.useLiquid(bot, dest, block);
    if (block.boundingBox === 'empty') {
      return { ok: false, code: 'no_effect',
        reason: `(${dest.x}, ${dest.y}, ${dest.z}) 是 ${block.name}，右键它没有可交互的东西；`
          + '要在这格放东西用 place，要放倒液体用 use 配上装满的桶' };
    }
    await this.approach(bot, dest, block.name);
    const before = blockSignature(block);
    await bot.lookAt(block.position.offset(0.5, 0.5, 0.5), true);
    await bot.activateBlock(block);
    const window = await settleWindow(bot);
    const after = bot.blockAt(dest);
    const changed = Boolean(after) && blockSignature(after) !== before;
    if (!window && !changed && !isInteractive(block.name)) {
      return { ok: false, code: 'no_effect',
        reason: `(${dest.x}, ${dest.y}, ${dest.z}) 的 ${block.name} 右键没有反应：`
          + '它不响应右键，手上这件物品也对它无效' };
    }
    const note = window
      ? `，弹出了 ${window}（已关掉；要存取东西用 container）` : '';
    return { ok: true, data: {
      headline: `用了 ${block.name}${note}`,
      action: 'block',
      target: block.name,
      position: vecOf(block),
      window: window || '',
      changed,
    } };
  }

  /** 对着液体右键，手拿空桶时装桶；只有源头能装满。 */
  async useLiquid(bot, dest, block) {
    const liquid = liquidOf(block);
    const spot = `(${dest.x}, ${dest.y}, ${dest.z})`;
    if (!isSource(block)) {
      return { ok: false, code: 'not_source',
        reason: `${spot} 是流动的 ${liquid}，只有源头能装满桶；`
          + '用 find_blocks 取 source:true 的坐标再 use' };
    }
    const held = bot.heldItem;
    if (!held || held.name !== EMPTY_BUCKET) {
      return { ok: false, code: 'item_missing',
        reason: `${spot} 是 ${liquid}，装桶要手上拿空桶 ${EMPTY_BUCKET}；`
          + `现在拿的是 ${held ? held.name : '空手'}` };
    }
    await this.approach(bot, dest, block.name);
    const filled = await fillBucket(bot, block, spot);
    if (!filled.ok) return filled;
    return { ok: true, data: {
      headline: `装到 ${filled.item}×${filled.count}，来自 ${spot} 的 ${filled.liquid}`,
      action: 'liquid',
      item: filled.item,
      count: filled.count,
      liquid: filled.liquid,
      position: vecOf(block),
    } };
  }

  /** 对着实体右键，走 activateEntity。 */
  async useEntity(bot, wanted) {
    const pick = () => Object.values(bot.entities || {})
      .filter((entity) => entity && entity.name === wanted && entity.position
        && bot.entity.position.distanceTo(entity.position) <= USE_ENTITY_SCAN)
      .sort((left, right) => bot.entity.position.distanceTo(left.position)
        - bot.entity.position.distanceTo(right.position))[0];
    let target = pick();
    if (!target) throw new Error(`${USE_ENTITY_SCAN} 格内没有 ${wanted}`);
    let stopped = null;
    if (!this.inReach(bot, target.position)) {
      stopped = await walkNear(this.ctx, target.position, USE_APPROACH_RANGE,
        this.within(USE_APPROACH_MS));
      // 动物会走动，按走完后的位置重新取最近的一只
      target = pick() || target;
    }
    if (!this.inReach(bot, target.position)) {
      throw new Error(this.unreachable(bot, target.position, wanted, stopped));
    }
    await bot.lookAt(target.position.offset(0, (target.height || 1) * 0.5, 0), true);
    await bot.activateEntity(target);
    return { ok: true, data: {
      headline: `用了 ${wanted}`,
      action: 'entity',
      target: wanted,
      position: vecOf(target),
    } };
  }

  /** 手上物品右键，不校验结果，回执中 verified 为 false。 */
  async useHeld(bot) {
    const held = bot.heldItem;
    if (!held) {
      return { ok: false, code: 'empty_hand',
        reason: '空手右键没有效果；要交互就传方块坐标，要放生物或倒液体先 equip 对应的桶' };
    }
    await bot.activateItem();
    return { ok: true, data: {
      headline: `用了手上的 ${held.name}`,
      action: 'item',
      target: held.name,
      verified: false,
    } };
  }

  inReach(bot, dest) {
    return bot.entity.position.distanceTo(dest) <= USE_REACH;
  }

  /** 够不着先走近，仍够不着则抛出带诊断的错误。 */
  async approach(bot, dest, label) {
    if (this.inReach(bot, dest)) return;
    const stopped = await walkNear(this.ctx, dest, USE_APPROACH_RANGE,
      this.within(USE_APPROACH_MS));
    if (!this.inReach(bot, dest)) {
      throw new Error(this.unreachable(bot, dest, label, stopped));
    }
  }

  /** 走不到时的错误文本，含 walkTo 诊断与取整后的坐标。 */
  unreachable(bot, dest, label, stopped) {
    const spot = `${Math.floor(dest.x)}, ${Math.floor(dest.y)}, ${Math.floor(dest.z)}`;
    const dy = Math.round(dest.y - bot.entity.position.y);
    const why = stopped && stopped.message ? stopped.message : '停在附近但还差一点';
    if (Math.abs(dy) < VERTICAL_HINT_MIN) return `(${spot}) 的 ${label} 够不着：${why}`;
    const route = dy > 0 ? '用 pillar 垫高或分段 goto 升上去' : '先逐格挖通再分段 goto 降下去';
    return `(${spot}) 的 ${label} 在${dy > 0 ? '上' : '下'}方 ${Math.abs(dy)} 格，`
      + `这段走不过去：${route}`;
  }
}

module.exports = { DigOp, PlaceOp, CollectOp, FillOp, DigAreaOp, PlaceManyOp, PillarOp, PickupOp, EquipOp, TossOp, ContainerOp, UseOp };
