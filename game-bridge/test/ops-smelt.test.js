'use strict';

const test = require('node:test');
const assert = require('node:assert');
const { EventEmitter } = require('node:events');
const Vec3 = require('vec3');

const { call } = require('../src/games/minecraft/ops');

function makeBot(outputs, inventory, options) {
  const settings = options || {};
  const bot = new EventEmitter();
  bot.entity = { position: new Vec3(0, 64, 0) };
  const furnaceBlock = { name: 'furnace', boundingBox: 'block', position: new Vec3(2, 64, 0) };
  bot.findBlock = ({ matching }) => (matching(furnaceBlock) ? furnaceBlock : null);
  bot.blockAt = () => furnaceBlock;
  bot.pathfinder = {
    goal: null,
    setGoal(goal) {
      this.goal = goal;
      setImmediate(() => bot.emit('goal_reached'));
    },
  };
  bot.inventory = { items: () => inventory };
  let inputPut = 0;
  let index = 0;
  const taken = [];
  const fuelled = [];
  bot.openFurnace = async () => ({
    putFuel: async (type, meta, count) => { fuelled.push(count); },
    putInput: async (type, meta, count) => { inputPut += count; },
    inputItem: () => (settings.inputInSlot
      ? { name: settings.inputInSlot, count: settings.inputCount || 1 }
      : (inputPut ? { name: 'raw_copper', count: inputPut } : null)),
    fuelItem: () => (settings.fuelInSlot ? { name: 'coal', count: 1 } : null),
    fuelSeconds: settings.fuelSeconds === undefined ? null : settings.fuelSeconds,
    progress: settings.progress === undefined ? null : settings.progress,
    outputItem: () => ((inputPut || settings.inputInSlot) ? (outputs[index] || null) : null),
    takeOutput: async () => {
      taken.push(outputs[index]);
      index += 1;
    },
    close: () => {},
  });
  bot.taken = taken;
  bot.fuelled = fuelled;
  bot.putCount = () => inputPut;
  return bot;
}

const COPPER = [
  { name: 'raw_copper', type: 1, count: 2, slot: 0 },
  { name: 'coal', type: 2, count: 4, slot: 1 },
];

function ctxOf(bot) {
  return { bot, state: {}, emit: () => {} };
}

test('smelt 循环取产出，taken 累加，remaining 为 0', async () => {
  const bot = makeBot([{ count: 1 }, { count: 1 }], COPPER);
  const result = await call(ctxOf(bot), 'smelt', { item: 'raw_copper', count: 2, fuel: 'coal' });
  assert.equal(result.ok, true);
  assert.equal(result.data.taken, 2);
  assert.equal(result.data.remaining, 0);
  assert.equal(result.data.stopped, 'done');
  assert.equal(bot.taken.length, 2);
});

test('smelt 的投入量按背包实际数量封顶', async () => {
  const bot = makeBot([{ count: 1 }, { count: 1 }], COPPER);
  const result = await call(ctxOf(bot), 'smelt', { item: 'raw_copper', count: 5 });
  assert.equal(result.data.taken, 2);
  assert.equal(result.data.remaining, 0);
});

test('smelt 不传 fuel 时从背包挑燃料并投进去', async () => {
  const bot = makeBot([{ count: 1 }], COPPER);
  const result = await call(ctxOf(bot), 'smelt', { item: 'raw_copper', count: 1 });
  assert.equal(result.ok, true);
  assert.equal(result.data.fuel, 'coal');
  assert.deepEqual(bot.fuelled, [1]);
});

test('smelt 背包没有燃料且炉子没在烧：报错，不投料', async () => {
  const bot = makeBot([], [{ name: 'raw_copper', type: 1, count: 2, slot: 0 }]);
  const result = await call(ctxOf(bot), 'smelt', { item: 'raw_copper', count: 1 });
  assert.equal(result.ok, false);
  assert.equal(bot.putCount(), 0);
});

test('smelt 炉子熄火就收手，不空等到时限', async () => {
  const bot = makeBot([], COPPER);
  const started = Date.now();
  const result = await call(ctxOf(bot), 'smelt', { item: 'raw_copper', count: 2 });
  const elapsed = Date.now() - started;
  assert.equal(result.ok, false);
  assert.equal(result.code, 'out_of_fuel');
  assert.ok(elapsed < 12000, `应提前收手，实际 ${elapsed}ms`);
});

test('smelt 背包没料但炉里有剩料时接着烧', async () => {
  const bot = makeBot([{ name: 'copper_ingot', count: 1 },
    { name: 'copper_ingot', count: 1 }, { name: 'copper_ingot', count: 1 }],
  [{ name: 'coal', type: 2, count: 4, slot: 1 }],
  { inputInSlot: 'raw_copper', inputCount: 2 });
  const result = await call(ctxOf(bot), 'smelt', { item: 'raw_copper', count: 2 });
  assert.equal(result.ok, true);
  assert.equal(result.data.taken, 2);
  assert.equal(result.data.cleared, 'copper_ingot×1');
  assert.equal(bot.putCount(), 0);
});

test('smelt 输入槽里有别的物品时先拒绝', async () => {
  const bot = makeBot([], COPPER, { fuelInSlot: true, inputInSlot: 'iron_ore' });
  const result = await call(ctxOf(bot), 'smelt', { item: 'raw_copper', count: 1 });
  assert.equal(result.ok, false);
  assert.equal(bot.putCount(), 0);
});