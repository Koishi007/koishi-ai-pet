'use strict';

/** 方块与物品类 op：挖、放、采、填、捡、装备、丢弃、存取。 */

const Vec3 = require('vec3');
const {
  vecOf, requireBot, itemByName, findNearestBlock, findPlayerEntity, isEdible, waitFor,
  waitForGoal, unknownBlock, haltPath, swingAt, physicsStalled,
} = require('../util');
const perception = require('../perception');
const { surveyOf } = perception;
const recipes = require('../recipes');
const { checkCommand, looksFailed } = require('../commands');
const {
  waitReplies, placeAt, blocksSelf, hasSupport, cropAge, bestBlock, waitForClear,
  waitForGround, waitForAirborne, pause, placeCraftingTable, goalsNear,
  MATURE_AGE, CROP_NAMES, HOE, ANIMAL_FOOD, MAX_FILL, MAX_BONEMEAL, BUILD_PREFERENCE,
  GESTURE_HOLD_MS, GESTURE_GAP_MS, MAX_GESTURE_COUNT, PICKUP_RADIUS, PICKUP_TIMEOUT_MS,
} = require('../actions');
const { Op } = require('../../../runtime/op');

class DigOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const block = bot.blockAt(new Vec3(Number(this.args.x), Number(this.args.y), Number(this.args.z)));
    if (!block) throw new Error('该坐标没有方块');
    if (block.boundingBox === 'empty') {
      throw new Error(`(${Number(this.args.x)}, ${Number(this.args.y)}, ${Number(this.args.z)}) `
        + `是 ${block.name}，没有可挖的方块`);
    }
    // 工具插件按方块类型挑最快且不会损坏的镐/铲，省去模型自己判断
    if (bot.tool && typeof bot.tool.equipForBlock === 'function') {
      await bot.tool.equipForBlock(block, { requireHarvest: true }).catch(() => {});
    }
    await bot.dig(block);
    return { ok: true, data: { headline: `挖掉了 ${block.name}` } };
  }
}

class PlaceOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const x = Number(this.args.x);
    const y = Number(this.args.y);
    const z = Number(this.args.z);
    const item = itemByName(bot, String(this.args.item));
    if (!item) throw new Error(`背包里没有 ${this.args.item}`);
    const dest = new Vec3(x, y, z);
    if (bot.entity && bot.entity.position.distanceTo(dest) > 4.5) {
      throw new Error('离得太远，先走到 (x, y, z) 附近再放');
    }
    await placeAt(bot, item, dest);
    return { ok: true, data: { headline: `在 (${x}, ${y}, ${z}) 放了 ${item.name}` } };
  }
}

class CollectOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const name = String(this.args.block);
    const bad = unknownBlock(bot, name);
    if (bad) throw new Error(bad);
    const wanted = Math.max(1, Number(this.args.count || 1));
    const distance = Number(this.args.maxDistance || 48);
    if (!bot.collectBlock) throw new Error('采集插件未加载');
    // 一次取够：匹配函数会被用来预筛区块调色板，那里传进来的方块没有坐标，
    // 不能用坐标做去重，否则整段区块会被跳过
    const positions = bot.findBlocks({
      matching: (candidate) => candidate && candidate.name === name,
      maxDistance: distance,
      count: wanted,
    });
    const targets = positions.map((position) => bot.blockAt(position)).filter(Boolean);
    if (!targets.length) throw new Error(`${distance} 格内没找到 ${name}`);
    // 一个方块走不过去不该拖垮整批：逐个采，记成功的个数
    const timeout = Number(this.args.timeoutMs || 120000);
    const deadline = Date.now() + timeout;
    let done = 0;
    let lastError = null;
    for (const block of targets) {
      if (this.cancelled) throw new Error('已取消');
      if (Date.now() >= deadline) break;
      try {
        await bot.collectBlock.collect([block], {
          ignoreNoPath: true,
          timeout: Math.max(1000, deadline - Date.now()),
        });
        done += 1;
      } catch (error) {
        lastError = error;
      }
    }
    if (!done) throw lastError || new Error(`没采到 ${name}`);
    if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
    const note = done < targets.length ? `（${targets.length - done} 个走不过去）` : '';
    return { ok: true, data: { headline: `采集 ${done} 个 ${name}${note}` } };
  }
}

class FillOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const wanted = String(this.args.item);
    if (!itemByName(bot, wanted)) throw new Error(`背包里没有 ${wanted}`);
    const from = new Vec3(Number(this.args.x1), Number(this.args.y1), Number(this.args.z1));
    const to = new Vec3(Number(this.args.x2), Number(this.args.y2), Number(this.args.z2));
    const low = new Vec3(Math.min(from.x, to.x), Math.min(from.y, to.y), Math.min(from.z, to.z));
    const high = new Vec3(Math.max(from.x, to.x), Math.max(from.y, to.y), Math.max(from.z, to.z));
    const volume = (high.x - low.x + 1) * (high.y - low.y + 1) * (high.z - low.z + 1);
    if (volume > MAX_FILL) {
      throw new Error(`一次最多填 ${MAX_FILL} 格，这次是 ${volume} 格，分成几次来`);
    }
    const corner = bot.entity.position.distanceTo(low) <= 6
      || bot.entity.position.distanceTo(high) <= 6;
    if (!corner) throw new Error('先走到这片区域的边上再填');
    const targets = [];
    for (let y = low.y; y <= high.y; y += 1) {
      for (let x = low.x; x <= high.x; x += 1) {
        for (let z = low.z; z <= high.z; z += 1) {
          const block = bot.blockAt(new Vec3(x, y, z));
          if (block && block.boundingBox === 'empty') targets.push(new Vec3(x, y, z));
        }
      }
    }
    // 从下往上填：上层的格子才有下层可以靠着放
    targets.sort((left, right) => left.y - right.y);
    let placed = 0;
    const deferred = [];
    for (const dest of targets) {
      if (this.cancelled) throw new Error('已取消');
      const item = itemByName(bot, wanted);
      if (!item) break;
      if (!hasSupport(bot, dest)) {
        deferred.push(dest);
        continue;
      }
      try {
        await placeAt(bot, item, dest);
        placed += 1;
      } catch (error) { /* 单格失败继续，最后如实报数 */ }
    }
    // 第一遍没支撑的，等下层填好后补一遍；还不行才算跳过
    let skipped = 0;
    for (const dest of deferred) {
      if (this.cancelled) throw new Error('已取消');
      const item = itemByName(bot, wanted);
      if (!item) break;
      if (!hasSupport(bot, dest)) {
        skipped += 1;
        continue;
      }
      try {
        await placeAt(bot, item, dest);
        placed += 1;
      } catch (error) {
        skipped += 1;
      }
    }
    const note = skipped ? `，${skipped} 格没有支撑跳过` : '';
    return { ok: true, data: {
      headline: `填了 ${placed}/${targets.length} 格 ${wanted}${note}`,
      placed, skipped,
    } };
  }
}

class PillarOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const count = Math.min(16, Math.max(1, Number(this.args.count || 3)));
    const wanted = this.args.item ? String(this.args.item) : '';
    const chosen = wanted ? itemByName(bot, wanted) : bestBlock(bot);
    if (!chosen) throw new Error(wanted ? `背包里没有 ${wanted}` : '背包里没有能垫脚的方块');
    if (!(bot.registry && bot.registry.blocksByName && bot.registry.blocksByName[chosen.name])) {
      throw new Error(`${chosen.name} 不是方块，垫不了`);
    }
    const startY = bot.entity.position.y;
    let placed = 0;
    let stopReason = '';
    for (let i = 0; i < count; i += 1) {
      if (this.cancelled) { stopReason = '已取消'; break; }
      const item = itemByName(bot, chosen.name);
      if (!item) { stopReason = `方块用完了：${chosen.name}`; break; }
      await waitForGround(bot, 2000);
      await bot.equip(item, 'hand');
      // 脚踩在耕地、台阶这类非整格方块上时，按脚下实心块算目标格
      const standing = bot.blockAt(bot.entity.position.offset(0, -0.1, 0));
      if (!standing || standing.boundingBox === 'empty') {
        stopReason = '脚下没有能靠着的方块';
        break;
      }
      const dest = standing.position.offset(0, 1, 0);
      const occupied = bot.blockAt(dest);
      if (occupied && occupied.name !== 'air') {
        stopReason = `脚下那格是 ${occupied.name}，垫不上去`;
        break;
      }
      await bot.lookAt(dest.offset(0.5, 0.5, 0.5), true);
      bot.setControlState('jump', true);
      let ok = false;
      const deadline = Date.now() + 1500;
      try {
        while (!ok && Date.now() < deadline) {
          // 不 await：按住右键是连发，失败的那几次由 catch 吞掉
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
      placed, height,
    } };
  }
}

class PickupOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    if (!bot.collectBlock) throw new Error('采集插件未加载');
    const wanted = String(this.args.item || '').trim();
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
      throw new Error(wanted
        ? `${radius} 格内没有掉落物 ${wanted}`
        : `${radius} 格内没有掉落物`);
    }
    targets.sort((left, right) => left.distance - right.distance);
    const gained = new Map();
    let done = 0;
    let picked = 0;
    let lastError = null;
    for (const target of targets) {
      if (this.cancelled) throw new Error('已取消');
      if (!target.entity.isValid) continue;
      const timer = new Promise((resolve) => {
        const handle = setTimeout(() => resolve('timeout'), PICKUP_TIMEOUT_MS);
        if (handle.unref) handle.unref();
      });
      const outcome = await Promise.race([
        bot.collectBlock.collect([target.entity], { ignoreNoPath: true })
          .then(() => 'done', (error) => error),
        timer,
      ]);
      if (outcome === 'done') {
        done += 1;
        picked += target.count;
        gained.set(target.name, (gained.get(target.name) || 0) + target.count);
        continue;
      }
      lastError = outcome === 'timeout' ? new Error(`捡 ${target.name} 超时`) : outcome;
      haltPath(bot);
    }
    if (!done) throw lastError || new Error('一个也没捡起来');
    if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
    const detail = [...gained].map(([name, count]) => `${name}×${count}`).join('、');
    return { ok: true, data: { headline: `捡起 ${picked} 个：${detail}`, picked } };
  }
}

class EquipOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const item = itemByName(this.ctx.bot, String(this.args.item));
    if (!item) {
      return { ok: false, code: 'item_missing', reason: `背包里没有 ${this.args.item}` };
    }
    await this.ctx.bot.equip(item, 'hand');
    return { ok: true, data: { headline: `已装备 ${item.name}` } };
  }
}

class TossOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const item = itemByName(bot, String(this.args.item));
    if (!item) {
      return { ok: false, code: 'item_missing', reason: `背包里没有 ${String(this.args.item)}` };
    }
    const wanted = Number(this.args.count || 0);
    const count = wanted > 0 ? Math.min(wanted, item.count) : item.count;
    await bot.toss(item.type, null, count);
    if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
    return { ok: true, data: { headline: `丢出 ${item.name}×${count}` } };
  }
}

class ContainerOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const position = new Vec3(Number(this.args.x), Number(this.args.y), Number(this.args.z));
    const block = bot.blockAt(position);
    if (!block) throw new Error('该坐标没有方块');
    const box = await bot.openContainer(block);
    try {
      const items = box.containerItems().map((item) => ({
        name: item.name, count: item.count,
      }));
      let moved = '';
      if (this.args.take) {
        const wanted = box.containerItems()
          .filter((item) => item.name === String(this.args.take));
        for (const item of wanted) await box.withdraw(item.type, null, item.count);
        moved += `取出 ${this.args.take}×${wanted.reduce((sum, i) => sum + i.count, 0)}；`;
      }
      if (this.args.put) {
        const held = itemByName(bot, String(this.args.put));
        if (held) {
          await box.deposit(held.type, null, held.count);
          moved += `存入 ${this.args.put}×${held.count}；`;
        }
      }
      if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
      return {
        ok: true,
        data: {
          headline: `打开${block.name}：${items.length} 种物品${moved ? '；' + moved : ''}`,
          items,
        },
      };
    } finally {
      try { box.close(); } catch (error) { /* 已关闭 */ }
    }
  }
}

module.exports = { DigOp, PlaceOp, CollectOp, FillOp, PillarOp, PickupOp, EquipOp, TossOp, ContainerOp };
