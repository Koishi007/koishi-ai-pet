'use strict';

/** 农业类 op：开垦、播种、收割、催熟与繁殖。 */

const { itemByName, waitForGoal, nameOf, pointOf, vecOf } = require('../util');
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
    if (!hoe) throw new Error('背包里没有锄头');
    const candidates = [];
    for (const block of bot.findBlocks({
      matching: (candidate) => candidate && (candidate.name === 'grass_block' || candidate.name === 'dirt'),
      maxDistance: 4,
      count: 6,
    }) || []) {
      const soil = bot.blockAt(block);
      if (!soil) continue;
      const above = bot.blockAt(soil.position.offset(0, 1, 0));
      // 上方是作物或别的方块就锄不动，换下一块
      if (!above || above.name !== 'air') continue;
      candidates.push(soil);
    }
    if (!candidates.length) throw new Error(`4 格内没有上方空着的草方块或土${nearbyGround(bot)}`);
    await bot.equip(hoe, 'hand');
    for (const soil of candidates.slice(0, 3)) {
      await bot.lookAt(soil.position.offset(0.5, 0.5, 0.5), true);
      await bot.activateBlock(soil);
      await new Promise((resolve) => setTimeout(resolve, 300));
      const after = bot.blockAt(soil.position);
      if (after && after.name === 'farmland') {
        return { ok: true, data: {
          headline: `开垦了 (${soil.position.x}, ${soil.position.y}, ${soil.position.z})`,
          position: vecOf(soil),
        } };
      }
    }
    const last = bot.blockAt(candidates[0].position);
    throw new Error(`锄了 ${Math.min(3, candidates.length)} 块地都没变成耕地，`
      + `最后一块是 ${last ? last.name : '未知'}：确认手里拿着锄头`);
  }
}

class PlantOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const asked = nameOf(this.args);
    const name = seedName(bot, asked);
    const seeds = itemByName(bot, name);
    if (!seeds) throw new Error(`背包里没有 ${asked}`);
    const spot = this.args.position ? pointOf(this.args) : null;
    const ground = spot ? bot.blockAt(spot) : null;
    if (spot && (!ground || ground.name !== 'farmland')) {
      throw new Error(`(${spot.x}, ${spot.y}, ${spot.z}) 不是耕地`);
    }
    const farmlands = spot ? [spot] : (bot.findBlocks({
      matching: (block) => block && block.name === 'farmland',
      maxDistance: 4,
      count: 6,
    }) || []);
    const free = farmlands.map((position) => bot.blockAt(position))
      .filter((block) => block && (bot.blockAt(block.position.offset(0, 1, 0)) || {}).name === 'air');
    if (!free.length) {
      if (spot) throw new Error(`(${spot.x}, ${spot.y}, ${spot.z}) 的耕地上方不是空的`);
      throw new Error(farmlands.length
        ? `4 格内 ${farmlands.length} 块耕地都种着作物`
        : '4 格内没有耕地');
    }
    await bot.equip(seeds, 'hand');
    for (const soil of free.slice(0, 3)) {
      await bot.lookAt(soil.position.offset(0.5, 0.5, 0.5), true);
      await bot.activateBlock(soil);
      await new Promise((resolve) => setTimeout(resolve, 300));
      const grown = bot.blockAt(soil.position.offset(0, 1, 0));
      if (grown && grown.name !== 'air') {
        return { ok: true, data: {
          headline: `在 (${soil.position.x}, ${soil.position.y}, ${soil.position.z}) 种下 ${name}，`
            + `上面现在是 ${grown.name}`,
          item: name,
          position: vecOf(soil),
        } };
      }
    }
    throw new Error(`试了 ${Math.min(3, free.length)} 块耕地都没种上 ${name}`);
  }
}

/** 找地、锄开、种下：把反复失败的三步合成一个动作。 */
class SowOp extends Op {
  async execute() {

    const bot = this.ctx.bot;
    const wanted = nameOf(this.args, 'seed');
    const seeds = wanted ? itemByName(bot, seedName(bot, wanted))
      : bot.inventory.items().find((item) => /_seeds$/.test(item.name));
    if (!seeds) throw new Error('背包里没有种子');
    const hoe = bot.inventory.items().find((item) => HOE.test(item.name));
    if (!hoe) throw new Error('背包里没有锄头');
    const range = Number(this.args.maxDistance || 16);
    const spots = [];
    for (const position of bot.findBlocks({
      matching: (candidate) => candidate
        && (candidate.name === 'grass_block' || candidate.name === 'dirt'),
      maxDistance: range,
      count: 12,
    }) || []) {
      const soil = bot.blockAt(position);
      if (!soil) continue;
      const above = bot.blockAt(soil.position.offset(0, 1, 0));
      if (!above || above.name !== 'air') continue;
      spots.push(soil);
    }
    if (!spots.length) throw new Error(`${range} 格内没有上方空着的草方块或土${nearbyGround(bot)}`);
    let lastError = null;
    let expired = false;
    for (const soil of spots.slice(0, 4)) {
      if (this.remainingMs() <= 0) { expired = true; break; }
      try {
        bot.pathfinder.setGoal(goalsNear(soil.position.x, soil.position.y,
          soil.position.z, 2));
        await waitForGoal(bot, this.within(20000));
        await bot.equip(hoe, 'hand');
        await bot.lookAt(soil.position.offset(0.5, 1, 0.5), true);
        await bot.activateBlock(soil);
        await pause(400);
        const tilled = bot.blockAt(soil.position);
        if (!tilled || tilled.name !== 'farmland') throw new Error('没锄成耕地');
        await bot.equip(seeds, 'hand');
        await bot.lookAt(tilled.position.offset(0.5, 1, 0.5), true);
        await bot.activateBlock(tilled);
        await pause(400);
        const grown = bot.blockAt(tilled.position.offset(0, 1, 0));
        if (!grown || grown.name === 'air') throw new Error('种下后上方还是空的');
        this.note(`在 (${tilled.position.x}, ${tilled.position.y}, ${tilled.position.z}) 锄地并种下 ${seeds.name}`);
        return { ok: true, data: {
          headline: `种下 ${seeds.name}`,
          item: seeds.name,
          position: vecOf(tilled),
        } };
      } catch (error) {
        lastError = error;
        this.note(`(${soil.position.x}, ${soil.position.y}, ${soil.position.z}) 没成：${error.message}`);
      }
    }
    throw lastError || new Error(expired ? '到时限没种下，地块还在原处' : '没有找到能种下的地块');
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

module.exports = { TillOp, PlantOp, SowOp, HarvestOp, BonemealOp, BreedOp };



