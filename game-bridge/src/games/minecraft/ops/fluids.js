'use strict';

/** 液体类 op：把水、岩浆这类液体装进对应的桶。 */

const { requireBot, pointOf, vecOf, notFoundResult, unknownBlock } = require('../util');
const { walkNear } = require('../navigation');
const perception = require('../perception');
const { pause } = require('../primitives');
const { Op } = require('../../../runtime/op');

// 液体方块名 → 装满后的容器物品；方块名只按真实 id 写，流动与源头共用同一个名字
const LIQUID_ITEMS = {
  water: 'water_bucket',
  lava: 'lava_bucket',
};

// 不传坐标时扫液体的默认半径
const LIQUID_RADIUS = 32;

// 装填的等待上限：交互包发出后服务端要同步背包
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

/** 只有源头能装满桶：流动的液体 level 大于 0。 */
function isSource(block) {
  const props = block && typeof block.getProperties === 'function' ? block.getProperties() : {};
  return props.level === undefined || Number(props.level) === 0;
}

/** 背包里的空容器；不指定就用 bucket。 */
function emptyContainer(bot, wanted) {
  const items = (bot.inventory && bot.inventory.items()) || [];
  const name = wanted || 'bucket';
  return items.find((item) => item.name === name) || null;
}

/** 等背包里出现指定物品；服务端同步有延迟，靠事件而不是固定 sleep。 */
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

class TakeLiquidOp extends Op {
  async execute() {
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const bot = this.ctx.bot;
    const missed = notFoundResult(this.args, '要取液体的坐标');
    if (missed) return missed;
    const wanted = String(this.args.liquid || '').trim();
    const radius = Number(this.args.maxDistance || LIQUID_RADIUS);

    let target = null;
    if (this.args.position != null || this.args.x != null) {
      const point = pointOf(this.args);
      const block = bot.blockAt(point);
      if (!block) return { ok: false, code: 'no_block', reason: '该坐标没有方块' };
      if (!liquidOf(block)) {
        return { ok: false, code: 'not_liquid',
          reason: `(${point.x}, ${point.y}, ${point.z}) 是 ${block.name}，不是液体` };
      }
      target = block;
    } else {
      for (const name of (wanted ? [wanted] : ['water', 'lava'])) {
        if (unknownBlock(bot, name)) continue;
        const block = bot.findBlock({
          matching: (candidate) => candidate && liquidOf(candidate) === name,
          maxDistance: radius,
        });
        if (block) { target = block; break; }
      }
      if (!target) {
        return { ok: false, code: 'not_found',
          reason: `${radius} 格内没有${wanted || '水或岩浆'}` };
      }
    }

    const liquid = liquidOf(target);
    const product = containerFor(liquid);
    const spot = `(${target.position.x}, ${target.position.y}, ${target.position.z})`;
    if (!isSource(target)) {
      return { ok: false, code: 'not_source',
        reason: `${spot} 是流动的 ${liquid}，只有源头能装满桶` };
    }

    const item = emptyContainer(bot, String(this.args.item || '').trim());
    if (!item) {
      return { ok: false, code: 'item_missing',
        reason: `背包里没有装${liquid}的空桶，先备一只 bucket` };
    }
    await walkNear(this.ctx, target.position, 4, this.within(8000));
    const gap = bot.entity.position.distanceTo(target.position);
    if (gap > 5) {
      return { ok: false, code: 'too_far',
        reason: `走不到 ${liquid} 旁边，还差 ${Math.round(gap)} 格，够不着` };
    }

    await bot.equip(item, 'hand');
    // 对着液体源用一次手：桶在水里换成水桶，在岩浆里换成岩浆桶
    await bot.lookAt(target.position.offset(0.5, 0.5, 0.5), true);
    await bot.activateBlock(target);
    const filled = await waitForItem(bot, product, this.within(FILL_TIMEOUT_MS));
    if (!filled) {
      const held = bot.heldItem ? bot.heldItem.name : '空手';
      return { ok: false, code: 'fill_failed',
        reason: `${spot} 对着 ${liquid} 用了 ${item.name}，背包里没出现 ${product}`
          + `（手上现在是 ${held}），确认目标是源头且上方有空位` };
    }
    await pause(150);
    if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
    return { ok: true, data: {
      headline: `装到 ${filled.name}×${filled.count}，来自 ${spot} 的 ${liquid}`,
      item: filled.name,
      count: filled.count,
      liquid,
      position: vecOf(target),
    } };
  }
}

module.exports = { TakeLiquidOp, LIQUID_ITEMS, liquidOf, containerFor, isSource };
