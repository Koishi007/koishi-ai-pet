'use strict';

const test = require('node:test');
const assert = require('node:assert');
const Vec3 = require('vec3');

const { call } = require('../src/games/minecraft/ops');

function makeBot(collectImpl, entities) {
  const world = { gone: false };
  const at = (name, box) => ({ name, boundingBox: box, position: new Vec3(1, 64, 0) });
  const bot = {
    entity: { position: new Vec3(0, 64, 0), isValid: true },
    entities: entities || {},
    inventory: { items: () => [] },
    registry: { blocksByName: { stone: { name: 'stone' } } },
    blockAt: () => (world.gone ? at('air', 'empty') : at('stone', 'block')),
    dig: async () => { world.gone = true; },
    findBlocks: () => [new Vec3(1, 64, 0)],
    pathfinder: { stop: () => {}, setGoal: () => {} },
    collectBlock: {
      collect: async (...args) => {
        await collectImpl(...args);
        world.gone = true;
      },
      cancelTask: () => {
        bot.cancelled = (bot.cancelled || 0) + 1;
      },
    },
  };
  return bot;
}

function ctxOf(bot) {
  return { bot, state: {}, emit: () => {} };
}

test('collect 一个也没采到时报失败并取消插件任务', async () => {
  const bot = makeBot(() => new Promise(() => {}));
  const result = await call(ctxOf(bot), 'collect', {
    block: 'stone', count: 1, maxDistance: 8, timeoutMs: 100,
  });
  assert.equal(result.ok, false);
  assert.equal(result.code, 'collect_timeout');
  assert.equal(bot.cancelled, 1);
});

test('collect 正常采完返回数量', async () => {
  let calls = 0;
  const bot = makeBot(async () => { calls += 1; });
  const result = await call(ctxOf(bot), 'collect', {
    block: 'stone', count: 1, maxDistance: 8, timeoutMs: 5000,
  });
  assert.equal(result.data.count, 1);
  assert.equal(result.data.timedOut, false);
  assert.equal(calls, 1);
});

test('collect 结束后补一次拾取掉落物', async () => {
  const calls = [];
  const drop = {
    position: new Vec3(1, 64, 0),
    getDroppedItem: () => ({ name: 'stone', count: 1 }),
  };
  const bot = makeBot(async (targets) => { calls.push(targets); }, { 7: drop });
  const result = await call(ctxOf(bot), 'collect', {
    block: 'stone', count: 1, maxDistance: 8, timeoutMs: 5000,
  });
  assert.equal(result.data.count, 1);
  assert.equal(calls.length, 2);
  assert.deepEqual(calls[1], [drop]);
});
