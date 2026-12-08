'use strict';

/** 液体类 op：把水、岩浆这类液体装进对应的桶。 */

const { requireBot, vecOf, notFoundResult, unknownBlock } = require('../util');
const { point } = require('../structures');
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

/** 半径内最近的液体；onlySource 为真时只认源头。 */
function findLiquid(bot, liquid, maxDistance, onlySource = false) {
  return bot.findBlock({
    matching: (candidate) => Boolean(candidate) && liquidOf(candidate) === liquid
      && (!onlySource || isSource(candidate)),
    maxDistance,
  }) || null;
}

/** 方块坐标：报错与回执统一用这一种写法。 */
function spotOf(block) {
  return `(${block.position.x}, ${block.position.y}, ${block.position.z})`;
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

/** 空桶对着液体源装填：调用方负责走位，这里换桶、右键、等背包。 */
async function fillBucket(bot, block, spot, wantedItem = '') {
  const liquid = liquidOf(block);
  const product = containerFor(liquid);
  const item = emptyContainer(bot, wantedItem);
  if (!item) {
    return { ok: false, code: 'item_missing',
      reason: `背包里没有装${liquid}的空桶，先备一只 bucket` };
  }
  await bot.equip(item, 'hand');
  await bot.lookAt(block.position.offset(0.5, 0.5, 0.5), true);
  await bot.activateBlock(block);
  const filled = await waitForItem(bot, product, FILL_TIMEOUT_MS);
  if (!filled) {
    const held = bot.heldItem ? bot.heldItem.name : '空手';
    return { ok: false, code: 'fill_failed',
      reason: `${spot} 对着 ${liquid} 用了 ${item.name}，背包里没出现 ${product}`
        + `（手上现在是 ${held}），确认目标是源头且上方有空位` };
  }
  return { ok: true, item: filled.name, count: filled.count, liquid };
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
    const wantedItem = String(this.args.item || '').trim();

    let target = null;
    if (this.args.position != null || this.args.x != null) {
      const at = point(this.args);
      const block = bot.blockAt(at);
      if (!block) return { ok: false, code: 'no_block', reason: '该坐标没有方块' };
      const liquid = liquidOf(block);
      if (!liquid) {
        return { ok: false, code: 'not_liquid',
          reason: `(${at.x}, ${at.y}, ${at.z}) 是 ${block.name}，不是液体` };
      }
      if (!isSource(block)) {
        const source = findLiquid(bot, liquid, radius, true);
        const hint = source
          ? `；最近的 ${liquid} 源头在 ${spotOf(source)}`
          : `；${radius} 格内没有源头，扩大 maxDistance 或换处找`;
        return { ok: false, code: 'not_source',
          reason: `${spotOf(block)} 是流动的 ${liquid}，只有源头能装满桶${hint}` };
      }
      target = block;
    } else {
      for (const name of (wanted ? [wanted] : ['water', 'lava'])) {
        if (unknownBlock(bot, name)) continue;
        const source = findLiquid(bot, name, radius, true);
        if (source) { target = source; break; }
        const flowing = findLiquid(bot, name, radius);
        if (flowing) {
          return { ok: false, code: 'not_source',
            reason: `${radius} 格内只有流动的 ${name}，没有源头；`
              + `最近的 ${name} 在 ${spotOf(flowing)}，扩大 maxDistance 或换处找` };
        }
      }
      if (!target) {
        return { ok: false, code: 'not_found',
          reason: `${radius} 格内没有${wanted || '水或岩浆'}` };
      }
    }

    const liquid = liquidOf(target);
    const spot = spotOf(target);
    await walkNear(this.ctx, target.position, 4, this.within(8000));
    const gap = bot.entity.position.distanceTo(target.position);
    if (gap > 5) {
      return { ok: false, code: 'too_far',
        reason: `走不到 ${liquid} 旁边，还差 ${Math.round(gap)} 格，够不着` };
    }

    const filled = await fillBucket(bot, target, spot, wantedItem);
    if (!filled.ok) return filled;
    await pause(150);
    if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
    return { ok: true, data: {
      headline: `装到 ${filled.item}×${filled.count}，来自 ${spot} 的 ${filled.liquid}`,
      item: filled.item,
      count: filled.count,
      liquid: filled.liquid,
      position: vecOf(target),
    } };
  }
}

module.exports = { TakeLiquidOp, LIQUID_ITEMS, liquidOf, containerFor, isSource, fillBucket };
