'use strict';

/** 村民交易：查交易项与成交。 */

const { vecOf, pointOf, isVillager } = require('../util');
const { walkNear } = require('../navigation');
const perception = require('../perception');
const { Op } = require('../../../runtime/op');

// 村民的搜索半径、可开界面的距离与走近时限
const VILLAGER_SCAN = 32;
const VILLAGER_REACH = 4.5;
const VILLAGER_APPROACH_MS = 10000;
// 开界面后等交易表同步的上限
const TRADE_READY_MS = 5000;
// 给了坐标时认多近的村民是目标
const VILLAGER_PICK = 4;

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

/** 最近的村民；给了坐标就取那附近的。游商实体类型不同，openVillager 不接受。 */
function findVillager(bot, args) {
  const rows = Object.values(bot.entities || {})
    .filter((entity) => isVillager(entity) && entity.position);
  const nearest = (list) => list.reduce((best, entity) => {
    const distance = bot.entity.position.distanceTo(entity.position);
    return !best || distance < best.distance ? { entity, distance } : best;
  }, null);
  if (args.position !== undefined || args.x !== undefined) {
    const dest = pointOf(args);
    const pick = nearest(rows.filter((entity) =>
      entity.position.distanceTo(dest) <= VILLAGER_PICK));
    if (!pick) throw new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 附近 ${VILLAGER_PICK} 格内没有村民`);
    return pick.entity;
  }
  const maxDistance = Math.max(2, Number(args.maxDistance) || VILLAGER_SCAN);
  const pick = nearest(rows.filter((entity) =>
    bot.entity.position.distanceTo(entity.position) <= maxDistance));
  if (!pick) throw new Error(`${maxDistance} 格内没有村民`);
  return pick.entity;
}

/** 走到能开界面的距离；走不到才报，带寻路给的原因。 */
async function approach(op, bot, entity) {
  if (bot.entity.position.distanceTo(entity.position) <= VILLAGER_REACH) return;
  const stopped = await walkNear(op.ctx, entity.position, 3, op.within(VILLAGER_APPROACH_MS));
  if (bot.entity.position.distanceTo(entity.position) <= VILLAGER_REACH) return;
  const spot = `${Math.floor(entity.position.x)}, ${Math.floor(entity.position.y)}, `
    + `${Math.floor(entity.position.z)}`;
  const why = stopped && stopped.message ? stopped.message : '停在附近但还差一点';
  throw new Error(`村民 (${spot}) 够不着：${why}`);
}

/** 开交易界面并等交易表同步；超时或失败时先把半开的窗口关掉。 */
async function openTradeWindow(bot, entity, timeoutMs) {
  try {
    return await withDeadline(bot.openVillager(entity), timeoutMs,
      '打开交易界面超时：村民可能走开了，或服务端没回交易表');
  } catch (error) {
    const opened = bot.currentWindow;
    if (opened) {
      try { opened.close(); } catch (closeError) { /* 已经关了 */ }
    }
    throw error;
  }
}

/** 一项交易的实际价格：第一格按需求浮动的价，第二格按原价。 */
function priceOf(trade) {
  const rows = [{ name: trade.inputItem1.name, count: Number(trade.realPrice) || 0 }];
  if (trade.hasItem2) {
    rows.push({ name: trade.inputItem2.name, count: Number(trade.inputItem2.count) || 0 });
  }
  return rows;
}

/** 交易表压成回执行：序号、付出、得到、已用次数。 */
function tradesOf(window) {
  return (window.trades || []).map((trade, index) => ({
    index,
    give: priceOf(trade),
    get: { name: trade.outputItem.name, count: Number(trade.outputItem.count) || 0 },
    uses: Number(trade.nbTradeUses) || 0,
    max: Number(trade.maximumNbTradeUses) || 0,
    disabled: Boolean(trade.tradeDisabled),
  }));
}

/** 背包里按名字数一数，忽略附魔与药水的变体。 */
function ownedCount(bot, name) {
  return (bot.inventory.items() || [])
    .filter((item) => item.name === name)
    .reduce((sum, item) => sum + item.count, 0);
}

/** 村民的职业与等级；1.19.4 以前的版本没有这组元数据，取不到就返回空对象。 */
function villagerInfo(bot, entity) {
  const registry = (bot.registry && bot.registry.entitiesByName) || {};
  const keys = (registry[entity.name] || {}).metadataKeys;
  const index = Array.isArray(keys) ? keys.indexOf('villager_data') : -1;
  if (index < 0) return {};
  const raw = (entity.metadata || {})[index];
  if (!raw) return {};
  const value = Array.isArray(raw)
    ? { villagerProfession: raw[1], level: raw[2] } : raw;
  const info = {};
  const profession = Number(value.villagerProfession);
  const level = Number(value.level);
  if (Number.isFinite(profession)) info.profession = profession;
  if (Number.isFinite(level) && level > 0) info.level = level;
  return info;
}

/** 按 want 挑在售项：主料最便宜的优先，同价取序号小的；没给 want 才用 index。 */
function pickTrade(trades, args) {
  const want = String(args.want || '').trim();
  if (!want) {
    const index = Number(args.index);
    if (!Number.isInteger(index) || index < 0) {
      throw new Error('要写 index 或 want：index 是 trades 回执里的序号，want 是想得到的物品名');
    }
    const row = trades[index];
    if (!row) throw new Error(`这个村民只有 ${trades.length} 项交易，没有序号 ${index}`);
    return row;
  }
  const hits = trades.filter((row) => row.get.name === want);
  if (!hits.length) {
    const sells = [...new Set(trades.map((row) => row.get.name))].join('、');
    throw new Error(`这个村民不卖 ${want}；在售：${sells || '无'}`);
  }
  const price = (row) => (row.give[0] ? row.give[0].count : 0);
  return hits.reduce((best, row) => {
    if (!best) return row;
    if (price(row) !== price(best)) return price(row) < price(best) ? row : best;
    return row.index < best.index ? row : best;
  }, null);
}

class TradesOp extends Op {
  async execute() {
    const bot = this.ctx.bot;
    const entity = findVillager(bot, this.args);
    await approach(this, bot, entity);
    let window = null;
    try {
      window = await openTradeWindow(bot, entity, Math.min(TRADE_READY_MS, this.remainingMs()));
      const trades = tradesOf(window);
      if (!trades.length) throw new Error('这个村民的交易表是空的');
      return { ok: true, data: {
        headline: `村民有 ${trades.length} 项交易`,
        position: vecOf(entity),
        ...villagerInfo(bot, entity),
        trades,
      } };
    } finally {
      if (window) {
        try { window.close(); } catch (error) { /* 已经关了 */ }
      }
    }
  }
}

class TradeOp extends Op {
  async execute() {
    const bot = this.ctx.bot;
    const entity = findVillager(bot, this.args);
    await approach(this, bot, entity);
    let window = null;
    try {
      window = await openTradeWindow(bot, entity, Math.min(TRADE_READY_MS, this.remainingMs()));
      const trades = tradesOf(window);
      const trade = pickTrade(trades, this.args);
      const index = trade.index;
      if (trade.disabled || trade.uses >= trade.max) {
        throw new Error(`第 ${index} 项已经交易满 ${trade.uses}/${trade.max} 次，换一项或换村民`);
      }
      const left = trade.max - trade.uses;
      const count = Math.min(Math.max(1, Number(this.args.count) || 1), left);
      this.checkStock(bot, trade, count);
      await window.trade(index, count);
      if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
      const gave = trade.give.map((row) => ({ name: row.name, count: row.count * count }));
      const got = { name: trade.get.name, count: trade.get.count * count };
      return { ok: true, data: {
        headline: `交易 ${count} 次：给 ${gave.map((row) => `${row.name}×${row.count}`)
          .join('、')}，得 ${got.name}×${got.count}`,
        index, count, gave, got, uses_left: left - count,
        position: vecOf(entity),
        ...villagerInfo(bot, entity),
      } };
    } finally {
      if (window) {
        try { window.close(); } catch (error) { /* 已经关了 */ }
      }
    }
  }

  /** 交易前先数背包，缺料时报出缺多少、有多少。 */
  checkStock(bot, trade, count) {
    const lack = trade.give
      .map((row) => ({ name: row.name, need: row.count * count, have: ownedCount(bot, row.name) }))
      .filter((row) => row.have < row.need);
    if (!lack.length) return;
    throw new Error(`材料不够：${lack.map((row) =>
      `${row.name}×${row.need}（有 ${row.have}）`).join('、')}`);
  }
}

module.exports = { TradesOp, TradeOp };