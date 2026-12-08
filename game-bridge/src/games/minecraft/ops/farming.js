'use strict';

/** 农业类 op：开垦、播种、收割、催熟与繁殖。 */

const Vec3 = require('vec3');
const { itemByName, waitForGoal, nameOf, vecOf } = require('../util');
const { plane, points } = require('../structures');
const perception = require('../perception');
const {
  cropAge, pause, goalsNear, pickupDrops, HARVEST_PICKUP_RADIUS,
  MATURE_AGE, CROP_NAMES, CROP_DROPS, HOE, ANIMAL_FOOD, MAX_BONEMEAL,
} = require('../primitives');
const { Op } = require('../../../runtime/op');

// 判定「附近没有可耕地」时附带的现场说明，区分开没地和水面、路面这些
const UNTILLABLE = /^(dirt_path|grass_path|gravel|cobblestone|stone|water|lava|farmland)$/;

// 作物方块名与种子物品名不同源：harvest 返回方块名，plant 要物品名
const CROP_SEEDS = {
  wheat: 'wheat_seeds', carrots: 'carrot', potatoes: 'potato', beetroots: 'beetroot_seeds',
};
const CROP_BLOCKS = {
  wheat_seeds: 'wheat', carrot: 'carrots', potato: 'potatoes', beetroot_seeds: 'beetroots',
};

// 草方块或土上方的草类植物：锄地前清掉，其他方块压着就跳过这格
const CLEARABLE = /^(short_grass|grass|tall_grass|fern|large_fern)$/;

// 能锄的三种地面
const SOIL = /^(grass_block|dirt|farmland)$/;

// area 只给 x/z，纵向以脚下那块方块为基准上下看几层
const AREA_DOWN = 3;
const AREA_UP = 4;

// 一次调用最多处理这么多格，其余坐标进 rest，由下一次调用接着做
const MAX_FARM_CELLS = 64;

/** 把作物方块名换成种子物品名。 */
function seedName(bot, asked) {
  if (itemByName(bot, asked)) return asked;
  return CROP_SEEDS[asked] || asked;
}

/** 脚下周边是什么地面，用于说明为什么开不了垦；看不出返回空串。 */
function nearbyGround(bot) {
  const here = bot.entity.position.floored();
  const seen = new Map();
  for (const [dx, dz] of [[0, 0], [1, 0], [-1, 0], [0, 1], [0, -1]]) {
    // 从脚下一路往下找第一块实体，被垫高或站在半砖上都取得到
    for (let dy = 0; dy >= -4; dy -= 1) {
      const block = bot.blockAt(here.offset(dx, dy, dz));
      if (!block || !block.name) break;
      if (block.boundingBox === 'empty') continue;
      seen.set(block.name, (seen.get(block.name) || 0) + 1);
      break;
    }
  }
  const names = [...seen.keys()].filter((name) => UNTILLABLE.test(name));
  if (!names.length) return '';
  return `；脚下地面是 ${names.join('、')}`;
}

class TillOp extends Op {
  async execute() {
    const bot = this.ctx.bot;
    const hoe = bot.inventory.items().find((item) => HOE.test(item.name));
    const { bounds, cells, skip } = farmPlan(this.args);
    const targets = targetsOf(bot, bounds, cells, skip);
    if (!targets.length) {
      throw new Error(`给定范围里没有可锄的地面${nearbyGround(bot)}；`
        + `纵向看脚下这块方块往下 ${AREA_DOWN} 格到往上 ${AREA_UP} 格，`
        + '要草方块、土或耕地，上方压着别的方块的不算');
    }
    const done = await processCells(this, targets,
      (position) => prepareCell(this, bot, position, hoe));
    if (!done.ok) {
      const why = done.skipped.length
        ? `：${done.skipped.slice(0, 3).map((one) => one.reason).join('；')}` : '';
      throw new Error(`一格也没锄成${why}`);
    }
    if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
    const parts = [
      done.tilled ? `锄成 ${done.tilled} 格耕地` : '',
      done.ok - done.tilled ? `${done.ok - done.tilled} 格已经是耕地` : '',
      done.skipped.length ? `跳过 ${done.skipped.length} 格` : '',
      done.rest.length ? `还有 ${done.rest.length} 格下次接着做` : '',
    ].filter(Boolean);
    return { ok: true, data: {
      headline: parts.join('，') + (done.expired ? '（到时限）' : ''),
      tilled: done.tilled,
      already: done.ok - done.tilled,
      skipped: done.skipped,
      rest: done.rest,
      timedOut: done.expired,
    } };
  }
}

class PlantOp extends Op {
  async execute() {
    const bot = this.ctx.bot;
    const asked = nameOf(this.args);
    if (!asked) {
      throw new Error("plant 要给 item：种子物品名，例如 plant({item:'wheat_seeds', cells:[{x,y,z}]})");
    }
    const name = seedName(bot, asked);
    if (!itemByName(bot, name)) throw new Error(`背包里没有 ${asked}`);
    const { bounds, cells, skip } = farmPlan(this.args);
    // 只补种已有的空耕地，不锄地
    const targets = targetsOf(bot, bounds, cells, skip, (ground) => ground === 'farmland');
    if (!targets.length) {
      throw new Error('给定范围里没有可补种的耕地；'
        + `纵向看脚下这块方块往下 ${AREA_DOWN} 格到往上 ${AREA_UP} 格，`
        + '要耕地且上方是空的，草方块与土不在补种范围内');
    }
    const done = await processCells(this, targets,
      (position) => plantCell(this, bot, position, name));
    if (!done.ok) {
      const why = done.skipped.length
        ? `：${done.skipped.slice(0, 3).map((one) => one.reason).join('；')}` : '';
      throw new Error(`一株也没种上${why}`);
    }
    if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
    const parts = [
      `补种 ${done.ok} 格 ${name}`,
      done.skipped.length ? `跳过 ${done.skipped.length} 格` : '',
      done.rest.length ? `还有 ${done.rest.length} 格下次接着做` : '',
    ].filter(Boolean);
    return { ok: true, data: {
      headline: parts.join('，') + (done.expired ? '（到时限）' : ''),
      planted: done.ok,
      item: name,
      skipped: done.skipped,
      rest: done.rest,
      timedOut: done.expired,
    } };
  }
}

/** 去重与排除用的坐标键。 */
function keyOf(position) {
  return `${position.x},${position.y},${position.z}`;
}

/** 脚下那块方块的 y：站半砖或水面时也取得到脚下的实地面。 */
function footBase(bot) {
  const feet = bot.entity.position.floored();
  const under = bot.blockAt(feet.offset(0, -1, 0));
  return under && under.boundingBox !== 'empty' ? feet.y - 1 : feet.y;
}

/** 一列里从上往下找第一块可锄的地面：草类植物和别的方块都越过去。 */
function columnGround(bot, x, z, low, high) {
  for (let y = high; y >= low; y -= 1) {
    const block = bot.blockAt(new Vec3(x, y, z));
    if (!block || !SOIL.test(block.name)) continue;
    return block;
  }
  return null;
}

/** area 与 cells 二选一，skip 汇成排除集合；都不给就报错。 */
function farmPlan(args) {
  const cells = points(args.cells);
  const bounds = cells.length || !args.area ? null : plane(args.area);
  if (!bounds && !cells.length) {
    throw new Error('要给 area 或 cells：area 写 x1、z1、x2、z2 四个平面坐标，'
      + `cells 写 [{x,y,z}] 列表；纵向不用给，取脚下那块方块往下 ${AREA_DOWN} 格到往上 ${AREA_UP} 格`);
  }
  const skip = new Set(points(args.skip).map(keyOf));
  return { bounds, cells, skip };
}

/** 待处理的格：cells 直接用，area 逐列找地面；accept 只筛 area 找出来的地面。 */
function targetsOf(bot, bounds, cells, skip, accept) {
  const wanted = accept || ((name) => SOIL.test(name));
  const found = new Map();
  const add = (position) => {
    const key = `${position.x},${position.y},${position.z}`;
    if (skip.has(key) || found.has(key)) return;
    found.set(key, new Vec3(position.x, position.y, position.z));
  };
  if (cells.length) {
    for (const position of cells) add(position);
  } else {
    const base = footBase(bot);
    for (let x = bounds.low.x; x <= bounds.high.x; x += 1) {
      for (let z = bounds.low.z; z <= bounds.high.z; z += 1) {
        const ground = columnGround(bot, x, z, base - AREA_DOWN, base + AREA_UP);
        if (ground && wanted(ground.name)) add(ground.position);
      }
    }
  }
  return [...found.values()].sort((left, right) => (left.y - right.y)
    || (left.z - right.z) || (left.x - right.x));
}

/** 走到格子 4 格内；已经够得着就不动。 */
async function walkNearCell(op, bot, position) {
  if (bot.entity.position.distanceTo(position) <= 4) return;
  bot.pathfinder.setGoal(goalsNear(position.x, position.y, position.z, 2));
  await waitForGoal(bot, op.within(12000));
}

/** 清掉目标格上方连着的草；压着别的方块或区块没加载返回原因。 */
async function clearAbove(bot, position) {
  for (let dy = 1; dy <= 3; dy += 1) {
    const above = bot.blockAt(position.offset(0, dy, 0));
    if (!above) return { ok: false, reason: '上方区块没加载' };
    if (above.name === 'air') return { ok: true };
    if (!CLEARABLE.test(above.name)) return { ok: false, reason: `上方是 ${above.name}` };
    await bot.dig(above, true);
  }
  return { ok: true };
}

/** 处理一格：清草、锄开。已经是耕地直接算成，失败返回原因。 */
async function prepareCell(op, bot, position, hoe) {
  let soil = bot.blockAt(position);
  if (!soil) return { ok: false, reason: '不在已加载的区块里' };
  if (!SOIL.test(soil.name)) return { ok: false, reason: `地面是 ${soil.name}` };
  // 锄头检查放在走路与清草之前：缺锄头时不该先清掉地面的草
  if (soil.name !== 'farmland' && !hoe) return { ok: false, reason: '背包里没有锄头' };
  await walkNearCell(op, bot, position);
  const opened = await clearAbove(bot, position);
  if (!opened.ok) return opened;
  soil = bot.blockAt(position);
  if (!soil) return { ok: false, reason: '不在已加载的区块里' };
  if (soil.name === 'farmland') return { ok: true, tilled: false };
  await bot.equip(hoe, 'hand');
  await bot.lookAt(position.offset(0.5, 1, 0.5), true);
  await bot.activateBlock(soil);
  await pause(400);
  const after = bot.blockAt(position);
  if (!after || after.name !== 'farmland') {
    return { ok: false, reason: `锄开没变成耕地，现在是 ${after ? after.name : '未知'}` };
  }
  return { ok: true, tilled: true };
}

/** 处理一格：清草、在已有耕地上播种。地面不是耕地就跳过。 */
async function plantCell(op, bot, position, seedItem) {
  let soil = bot.blockAt(position);
  if (!soil) return { ok: false, reason: '不在已加载的区块里' };
  if (soil.name !== 'farmland') return { ok: false, reason: `地面是 ${soil.name}` };
  await walkNearCell(op, bot, position);
  const opened = await clearAbove(bot, position);
  if (!opened.ok) return opened;
  soil = bot.blockAt(position);
  if (!soil || soil.name !== 'farmland') {
    return { ok: false, reason: `地面是 ${soil ? soil.name : '未知'}` };
  }
  const seeds = itemByName(bot, seedItem);
  if (!seeds) return { ok: false, reason: `${seedItem} 用完了` };
  await bot.equip(seeds, 'hand');
  await bot.lookAt(position.offset(0.5, 1, 0.5), true);
  await bot.activateBlock(soil);
  await pause(300);
  const grown = bot.blockAt(position.offset(0, 1, 0));
  if (!grown || grown.name === 'air') return { ok: false, reason: '种下后上方还是空的' };
  return { ok: true };
}

/** 处理一格：清草、锄开、播种。失败返回原因，由调用方汇总，不中断整批。 */
async function sowCell(op, bot, position, kit) {
  const prepared = await prepareCell(op, bot, position, kit.hoe);
  if (!prepared.ok) return prepared;
  const soil = bot.blockAt(position);
  if (!soil) return { ok: false, reason: '不在已加载的区块里' };
  const seeds = itemByName(bot, kit.seeds.name);
  if (!seeds) return { ok: false, tilled: prepared.tilled, reason: `${kit.seeds.name} 用完了` };
  await bot.equip(seeds, 'hand');
  await bot.lookAt(position.offset(0.5, 1, 0.5), true);
  await bot.activateBlock(soil);
  await pause(400);
  const grown = bot.blockAt(position.offset(0, 1, 0));
  if (!grown || grown.name === 'air') {
    return { ok: false, tilled: prepared.tilled, reason: '种下后上方还是空的' };
  }
  return { ok: true, tilled: prepared.tilled };
}

/** 逐格执行：到时限或超过单次上限时，剩下的坐标进 rest。 */
async function processCells(op, targets, handle) {
  const work = targets.slice(0, MAX_FARM_CELLS);
  const rest = targets.slice(MAX_FARM_CELLS).map((one) => vecOf({ position: one }));
  const skipped = [];
  let ok = 0;
  let tilled = 0;
  let expired = false;
  for (let index = 0; index < work.length; index += 1) {
    if (op.cancelled) throw new Error('已取消');
    if (op.remainingMs() <= 1000) {
      expired = true;
      for (const left of work.slice(index)) rest.push(vecOf({ position: left }));
      break;
    }
    const position = work[index];
    let outcome;
    try {
      outcome = await handle(position);
    } catch (error) {
      outcome = { ok: false, reason: error && error.message ? error.message : '没做成' };
    }
    // 锄开但没种上的格同样计入 tilled
    if (outcome.tilled) tilled += 1;
    if (outcome.ok) ok += 1;
    else skipped.push({ ...vecOf({ position }), reason: outcome.reason });
  }
  return { ok, tilled, skipped, rest, expired };
}

/** 给 water 列出的格放水：挖开那格，装备水桶对着坑底倒；没有桶只记失败，不拦播种。 */
async function fillWater(op, bot, positions) {
  const out = { placed: 0, failed: [] };
  for (const position of positions) {
    if (op.remainingMs() <= 1000) {
      out.failed.push({ ...vecOf({ position }), reason: '到时限' });
      continue;
    }
    const bucket = itemByName(bot, 'water_bucket');
    if (!bucket) {
      out.failed.push({ ...vecOf({ position }), reason: '背包里没有 water_bucket' });
      continue;
    }
    try {
      await walkNearCell(op, bot, position);
      const here = bot.blockAt(position);
      if (here && here.name.includes('water')) { out.placed += 1; continue; }
      // 只挖目标这一格，坑底留着当倒水的参照面
      if (here && here.boundingBox !== 'empty') await bot.dig(here, true);
      await bot.equip(bucket, 'hand');
      await bot.lookAt(position.offset(0.5, 0, 0.5), true);
      await bot.activateItem();
      await pause(400);
      const after = bot.blockAt(position);
      if (after && after.name.includes('water')) out.placed += 1;
      else {
        out.failed.push({ ...vecOf({ position }),
          reason: `倒水后这里是 ${after ? after.name : '未知'}` });
      }
    } catch (error) {
      out.failed.push({ ...vecOf({ position }),
        reason: error && error.message ? error.message : '没放上水' });
    }
  }
  return out;
}

/** 按给定范围或坐标逐格锄地播种：自己挑地会散，位置一律由调用方给。 */
class SowOp extends Op {
  async execute() {
    const bot = this.ctx.bot;
    const wanted = nameOf(this.args, 'seed');
    const seeds = wanted ? itemByName(bot, seedName(bot, wanted))
      : bot.inventory.items().find((item) => /_seeds$/.test(item.name));
    if (!seeds) throw new Error('背包里没有种子');
    // 锄头只在需要锄地时用，空耕地补种没有锄头也能做
    const hoe = bot.inventory.items().find((item) => HOE.test(item.name));
    const { bounds, cells, skip } = farmPlan(this.args);
    const water = points(this.args.water);
    // 水坑不种东西
    for (const one of water) skip.add(keyOf(one));
    const targets = targetsOf(bot, bounds, cells, skip);
    if (!targets.length) {
      throw new Error(`给定范围里没有可种的地面${nearbyGround(bot)}；`
        + `纵向看脚下这块方块往下 ${AREA_DOWN} 格到往上 ${AREA_UP} 格，`
        + '要草方块、土或空耕地，上方压着别的方块的不算');
    }
    const filled = await fillWater(this, bot, water);
    const done = await processCells(this, targets,
      (position) => sowCell(this, bot, position, { seeds, hoe }));
    if (!done.ok) {
      const why = done.skipped.length
        ? `：${done.skipped.slice(0, 3).map((one) => one.reason).join('；')}` : '';
      throw new Error(`一株也没种下${why}`);
    }
    if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
    const parts = [
      `种下 ${done.ok} 格 ${seeds.name}`,
      done.tilled ? `新锄 ${done.tilled} 格` : '',
      filled.placed ? `放水 ${filled.placed} 格` : '',
      filled.failed.length ? `放水失败 ${filled.failed.length} 格` : '',
      done.skipped.length ? `跳过 ${done.skipped.length} 格` : '',
      done.rest.length ? `还有 ${done.rest.length} 格下次接着做` : '',
    ].filter(Boolean);
    return { ok: true, data: {
      headline: parts.join('，') + (done.expired ? '（到时限）' : ''),
      planted: done.ok,
      tilled: done.tilled,
      water: filled,
      skipped: done.skipped,
      rest: done.rest,
      timedOut: done.expired,
    } };
  }
}

class HarvestOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const cropArg = nameOf(this.args, 'crop');
    const crop = cropArg ? (CROP_BLOCKS[cropArg] || cropArg) : '';
    const wanted = crop ? [crop] : CROP_NAMES;
    const distance = Number(this.args.maxDistance || 16);
    const mature = [];
    for (const name of wanted) {
      const maxAge = MATURE_AGE[name];
      if (maxAge === undefined) continue;
      const positions = bot.findBlocks({
        matching: (block) => block && block.name === name,
        maxDistance: distance,
        count: 16,
      }) || [];
      for (const position of positions) {
        const block = bot.blockAt(position);
        if (!block) continue;
        const age = cropAge(block);
        if (Number.isFinite(age) && age >= maxAge - 1) mature.push(block);
      }
    }
    if (!mature.length) throw new Error(`${distance} 格内没有成熟的作物`);
    let done = 0;
    let expired = false;
    let attempted = 0;
    let lastError = null;
    const harvested = new Map();
    for (const target of mature) {
      if (this.cancelled) throw new Error('已取消');
      if (this.remainingMs() <= 0) { expired = true; break; }
      const live = bot.blockAt(target.position);
      if (!live || live.name !== target.name) continue;
      attempted += 1;
      try {
        if (bot.entity.position.distanceTo(live.position) > 4) {
          bot.pathfinder.setGoal(goalsNear(live.position.x, live.position.y, live.position.z, 2));
          await waitForGoal(bot, this.within(12000));
        }
        await bot.dig(live, true);
        done += 1;
        harvested.set(live.name, (harvested.get(live.name) || 0) + 1);
      } catch (error) {
        lastError = error;
      }
    }
    if (!done && !expired) {
      if (!attempted) throw new Error(`找到 ${mature.length} 株成熟作物，动手前都已经没了`);
      const why = lastError && lastError.message ? `：${lastError.message}` : '';
      throw new Error(`找到 ${attempted} 株成熟作物，一株也没收下来${why}`);
    }
    // 自动捡起掉落物
    const drops = [...harvested.keys()].flatMap((name) => CROP_DROPS[name] || [name]);
    const pickup = await pickupDrops(bot, HARVEST_PICKUP_RADIUS, this.within(8000), drops);
    if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
    const items = [...harvested.entries()].map(([name, count]) => ({ name, count }));
    const detail = items.map((one) => `${one.name}×${one.count}`).join('、');
    const bagFull = typeof bot.inventory.emptySlotCount === 'function'
      && bot.inventory.emptySlotCount() === 0;
    const pickedNote = pickup.picked ? `，捡起 ${pickup.picked} 件掉落物` : '';
    const leftNote = pickup.left
      ? `，还有 ${pickup.left} 件没捡起${bagFull ? '：背包没有空位' : '：走过去也够不着'}`
      : '';
    return { ok: true, data: {
      headline: `收了 ${done} 株作物${detail ? `：${detail}` : ''}`
        + `${expired ? '（到时限）' : ''}${pickedNote}${leftNote}`,
      count: done,
      picked: pickup.picked,
      left: pickup.left,
      item: crop || (items[0] ? items[0].name : ''),
      items,
      timedOut: expired,
    } };
  }
}

class BonemealOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    if (!itemByName(bot, 'bone_meal')) throw new Error('背包里没有 bone_meal');
    const budget = Math.min(MAX_BONEMEAL, Math.max(1, Number(this.args.count || 3)));
    const radius = 8;
    const targets = [];
    for (const name of CROP_NAMES) {
      const positions = bot.findBlocks({
        matching: (block) => block && block.name === name,
        maxDistance: radius,
        count: 16,
      }) || [];
      for (const position of positions) {
        const block = bot.blockAt(position);
        const age = cropAge(block);
        if (!block || !Number.isFinite(age) || age >= MATURE_AGE[name]) continue;
        targets.push({
          position,
          name,
          before: age,
          maxAge: MATURE_AGE[name],
          distance: bot.entity.position.distanceTo(position),
        });
      }
    }
    if (!targets.length) throw new Error(`${radius} 格内没有没熟的作物`);
    targets.sort((left, right) => left.distance - right.distance);
    let used = 0;
    let index = 0;
    let expired = false;
    while (used < budget && index < targets.length) {
      if (this.cancelled) break;
      if (this.remainingMs() <= 0) { expired = true; break; }
      const powder = itemByName(bot, 'bone_meal');
      if (!powder) break;
      const target = targets[index];
      const live = bot.blockAt(target.position);
      if (!live || live.name !== target.name) { index += 1; continue; }
      const age = cropAge(live);
      if (!Number.isFinite(age) || age >= target.maxAge) { index += 1; continue; }
      if (bot.entity.position.distanceTo(live.position) > 4.5) {
        bot.pathfinder.setGoal(
          goalsNear(live.position.x, live.position.y, live.position.z, 2));
        await waitForGoal(bot, this.within(10000));
        if (this.cancelled) break;
      }
      await bot.equip(powder, 'hand');
      await bot.lookAt(live.position.offset(0.5, 0.5, 0.5), true);
      await bot.activateBlock(live);
      used += 1;
      await pause(250);
    }
    if (!used && !expired) throw new Error('一个骨粉也没撒出去');
    const grown = [];
    for (const target of targets) {
      const after = cropAge(bot.blockAt(target.position));
      if (!Number.isFinite(after) || after <= target.before) continue;
      grown.push(`${target.name} ${target.before}→${after}`);
    }
    if (!grown.length) {
      throw new Error(`撒了 ${used} 个骨粉，作物没有生长`);
    }
    const detail = grown.slice(0, 4).join('、');
    return { ok: true, data: {
      headline: `撒了 ${used} 个骨粉，${grown.length} 株生长：${detail}${expired ? '（到时限）' : ''}`,
      count: used,
      used, grown: grown.length, timedOut: expired,
    } };
  }
}

class BreedOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const kind = nameOf(this.args, 'animal') || 'cow';
    const foodName = nameOf(this.args) || ANIMAL_FOOD[kind] || 'wheat';
    const food = itemByName(bot, foodName);
    if (!food) throw new Error(`背包里没有 ${foodName}`);
    const targets = Object.values(bot.entities)
      .filter((entity) => entity && entity.name === kind && entity.position
        && bot.entity.position.distanceTo(entity.position) <= 8)
      .sort((left, right) => bot.entity.position.distanceTo(left.position)
        - bot.entity.position.distanceTo(right.position))
      .slice(0, 2);
    if (targets.length < 2) throw new Error(`8 格内不到两只 ${kind}`);
    await bot.equip(food, 'hand');
    for (const target of targets) {
      await bot.lookAt(target.position.offset(0, target.height || 1, 0), true);
      await bot.activateEntity(target);
      await new Promise((resolve) => setTimeout(resolve, 400));
    }
    return { ok: true, data: {
      headline: `喂了 ${targets.length} 只 ${kind}，等它们生小只`,
      target: kind,
      item: foodName,
      count: targets.length,
    } };
  }
}

module.exports = {
  TillOp, PlantOp, SowOp, HarvestOp, BonemealOp, BreedOp, AREA_DOWN, AREA_UP,
};



