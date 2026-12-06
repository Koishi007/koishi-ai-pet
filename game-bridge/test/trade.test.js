'use strict';

const test = require('node:test');
const assert = require('node:assert');
const Vec3 = require('vec3');

const { TradesOp, TradeOp } = require('../src/games/minecraft/ops/villagers');

function tradeRow(overrides = {}) {
  return {
    inputItem1: { name: 'emerald', count: 1 },
    realPrice: 1,
    hasItem2: false,
    outputItem: { name: 'book', count: 1 },
    nbTradeUses: 0,
    maximumNbTradeUses: 2,
    tradeDisabled: false,
    ...overrides,
  };
}

function fakeContext(trades, items) {
  const window = {
    trades,
    closed: false,
    traded: null,
    close() { window.closed = true; },
    trade: async (index, count) => { window.traded = { index, count }; },
  };
  const bot = {
    entity: { position: new Vec3(0, 64, 0) },
    entities: { 7: { name: 'villager', position: new Vec3(1, 64, 0) } },
    inventory: { items: () => items },
    currentWindow: null,
    window,
    openVillager: async () => window,
  };
  return { bot, settings: {}, state: {} };
}

test('trade 按剩余次数截断并报出付出与所得', async () => {
  const ctx = fakeContext([tradeRow()], [{ name: 'emerald', count: 4 }]);
  const op = new TradeOp('trade', ctx, { index: 0, count: 5 }, { timeoutMs: 5000 });
  await op.run();
  assert.equal(op.status, 'done');
  assert.deepEqual(ctx.bot.window.traded, { index: 0, count: 2 });
  assert.equal(ctx.bot.window.closed, true);
  assert.equal(op.data.count, 2);
  assert.equal(op.data.uses_left, 0);
  assert.deepEqual(op.data.got, { name: 'book', count: 2 });
  assert.deepEqual(op.data.gave, [{ name: 'emerald', count: 2 }]);
});

test('trade 缺料时不动手', async () => {
  const ctx = fakeContext([tradeRow({ realPrice: 3 })], [{ name: 'emerald', count: 1 }]);
  const op = new TradeOp('trade', ctx, { index: 0 }, { timeoutMs: 5000 });
  await op.run();
  assert.equal(op.status, 'failed');
  assert.match(op.error, /emerald/);
});

test('trades 列出序号与实际价格', async () => {
  const ctx = fakeContext([
    tradeRow(),
    tradeRow({ hasItem2: true, inputItem2: { name: 'book', count: 1 },
      outputItem: { name: 'emerald', count: 1 }, realPrice: 2 }),
  ], []);
  const op = new TradesOp('trades', ctx, {}, { timeoutMs: 5000 });
  await op.run();
  assert.equal(op.status, 'done');
  assert.equal(op.data.trades.length, 2);
  assert.equal(op.data.trades[1].index, 1);
  assert.deepEqual(op.data.trades[1].give,
    [{ name: 'emerald', count: 2 }, { name: 'book', count: 1 }]);
});

test('want 挑在售项时按主料价格取便宜的', async () => {
  const ctx = fakeContext([
    tradeRow({ outputItem: { name: 'book', count: 1 }, realPrice: 3 }),
    tradeRow({ outputItem: { name: 'book', count: 1 }, realPrice: 1 }),
  ], [{ name: 'emerald', count: 8 }]);
  const op = new TradeOp('trade', ctx, { want: 'book', count: 1 }, { timeoutMs: 5000 });
  await op.run();
  assert.equal(op.status, 'done');
  assert.equal(op.data.index, 1);
  assert.deepEqual(ctx.bot.window.traded, { index: 1, count: 1 });
});

test('want 没在售时报出在售清单', async () => {
  const ctx = fakeContext([tradeRow({ outputItem: { name: 'book', count: 1 } })],
    [{ name: 'emerald', count: 8 }]);
  const op = new TradeOp('trade', ctx, { want: 'bread' }, { timeoutMs: 5000 });
  await op.run();
  assert.equal(op.status, 'failed');
  assert.match(op.error, /bread/);
  assert.match(op.error, /book/);
});

test('trades 带回职业与等级', async () => {
  const ctx = fakeContext([tradeRow()], []);
  ctx.bot.registry = {
    entitiesByName: { villager: { metadataKeys: ['baby', 'villager_data'] } },
  };
  ctx.bot.entities[7].metadata = { 1: { villagerProfession: 9, level: 3 } };
  const op = new TradesOp('trades', ctx, {}, { timeoutMs: 5000 });
  await op.run();
  assert.equal(op.status, 'done');
  assert.equal(op.data.profession, 9);
  assert.equal(op.data.level, 3);
});

test('1.9 及更早的实体名首字母大写也能认出村民', async () => {
  const ctx = fakeContext([tradeRow()], [{ name: 'emerald', count: 2 }]);
  ctx.bot.entities[7].name = 'Villager';
  const op = new TradeOp('trade', ctx, { index: 0 }, { timeoutMs: 5000 });
  await op.run();
  assert.equal(op.status, 'done');
  assert.equal(op.data.count, 1);
});