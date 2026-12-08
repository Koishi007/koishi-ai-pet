'use strict';

const test = require('node:test');
const assert = require('node:assert');
const Vec3 = require('vec3');

const { call } = require('../src/games/minecraft/ops');

function liquidBot(blocks, inventory, options) {
  const opts = options || {};
  const bot = {
    entity: { position: new Vec3(0, 64, 0) },
    entities: {},
    inventory: { items: () => inventory.slice() },
    registry: { blocksByName: { water: { name: 'water' }, lava: { name: 'lava' } } },
    blockAt: (position) => blocks[`${position.x},${position.y},${position.z}`] || null,
    findBlock: ({ matching }) => (opts.nearest ? opts.nearest.filter(matching)[0] || null : null),
    pathfinder: { setGoal() {}, stop() {} },
    on() {},
    removeListener() {},
    equip: async () => { bot.equipped = true; },
    lookAt: async () => {},
    activateBlock: async () => {
      if (opts.fill) bot.inventory = { items: () => inventory.concat([{ name: opts.fill, count: 1, slot: 40 }]) };
    },
  };
  return bot;
}

function ctxOf(bot) {
  return { bot, state: {}, emit: () => {} };
}

function liquidBlock(name, level) {
  return {
    name,
    boundingBox: 'empty',
    position: new Vec3(1, 63, 0),
    getProperties: () => (level === undefined ? {} : { level }),
  };
}

test('take_liquid 对着水源装成 water_bucket', async () => {
  const water = liquidBlock('water', 0);
  const bot = liquidBot({ '1,63,0': water }, [{ name: 'bucket', count: 1, slot: 9 }],
    { fill: 'water_bucket', nearest: [water] });
  const result = await call(ctxOf(bot), 'take_liquid', { liquid: 'water', maxDistance: 8 });
  assert.equal(result.ok, true);
  assert.equal(result.data.item, 'water_bucket');
  assert.equal(result.data.liquid, 'water');
});

test('take_liquid 对着岩浆装成 lava_bucket', async () => {
  const lava = liquidBlock('lava', 0);
  const bot = liquidBot({ '1,63,0': lava }, [{ name: 'bucket', count: 1, slot: 9 }],
    { fill: 'lava_bucket', nearest: [lava] });
  const result = await call(ctxOf(bot), 'take_liquid', { liquid: 'lava' });
  assert.equal(result.ok, true);
  assert.equal(result.data.item, 'lava_bucket');
});

test('take_liquid 拒绝流动的液体', async () => {
  const flowing = liquidBlock('water', 3);
  const bot = liquidBot({ '1,63,0': flowing }, [{ name: 'bucket', count: 1, slot: 9 }],
    { nearest: [flowing] });
  const result = await call(ctxOf(bot), 'take_liquid', { liquid: 'water' });
  assert.equal(result.ok, false);
  assert.equal(result.code, 'not_source');
});

test('take_liquid 没有空桶时给 item_missing', async () => {
  const water = liquidBlock('water', 0);
  const bot = liquidBot({ '1,63,0': water }, [], { nearest: [water] });
  const result = await call(ctxOf(bot), 'take_liquid', { liquid: 'water' });
  assert.equal(result.ok, false);
  assert.equal(result.code, 'item_missing');
});

test('take_liquid 目标格不是液体时给 not_liquid', async () => {
  const stone = { name: 'stone', boundingBox: 'block', position: new Vec3(1, 63, 0) };
  const bot = liquidBot({ '1,63,0': stone }, [{ name: 'bucket', count: 1, slot: 9 }]);
  const result = await call(ctxOf(bot), 'take_liquid', { x: 1, y: 63, z: 0 });
  assert.equal(result.ok, false);
  assert.equal(result.code, 'not_liquid');
});

test('take_liquid 附近没有液体时给 not_found', async () => {
  const bot = liquidBot({}, [{ name: 'bucket', count: 1, slot: 9 }]);
  const result = await call(ctxOf(bot), 'take_liquid', {});
  assert.equal(result.ok, false);
  assert.equal(result.code, 'not_found');
});

test('take_liquid 装不上时报 fill_failed 并说明手上拿着什么', async () => {
  const water = liquidBlock('water', 0);
  const bot = liquidBot({ '1,63,0': water }, [{ name: 'bucket', count: 1, slot: 9 }],
    { nearest: [water] });
  const result = await call(ctxOf(bot), 'take_liquid', { liquid: 'water' });
  assert.equal(result.ok, false);
  assert.equal(result.code, 'fill_failed');
});

test('take_liquid 自动挑选跳过流动水，直接走向源头', async () => {
  const flowing = liquidBlock('water', 3);
  const source = { ...liquidBlock('water', 0), position: new Vec3(2, 63, 0) };
  const bot = liquidBot({}, [{ name: 'bucket', count: 1, slot: 9 }],
    { fill: 'water_bucket', nearest: [flowing, source] });
  const result = await call(ctxOf(bot), 'take_liquid', { liquid: 'water' });
  assert.equal(result.ok, true);
  assert.deepEqual(result.data.position, { x: 2, y: 63, z: 0 });
});

test('use 对着水源用空桶装成 water_bucket', async () => {
  const water = liquidBlock('water', 0);
  const bot = liquidBot({ '1,63,0': water }, [{ name: 'bucket', count: 1, slot: 9 }],
    { fill: 'water_bucket' });
  const result = await call(ctxOf(bot), 'use', { x: 1, y: 63, z: 0 });
  assert.equal(result.ok, true);
  assert.equal(result.data.action, 'liquid');
  assert.equal(result.data.item, 'water_bucket');
});

test('use 对着流动水给 not_source', async () => {
  const flowing = liquidBlock('water', 3);
  const bot = liquidBot({ '1,63,0': flowing }, [{ name: 'bucket', count: 1, slot: 9 }]);
  const result = await call(ctxOf(bot), 'use', { x: 1, y: 63, z: 0 });
  assert.equal(result.ok, false);
  assert.equal(result.code, 'not_source');
});

test('use 装水没有空桶时给 item_missing', async () => {
  const water = liquidBlock('water', 0);
  const bot = liquidBot({ '1,63,0': water }, []);
  const result = await call(ctxOf(bot), 'use', { x: 1, y: 63, z: 0 });
  assert.equal(result.ok, false);
  assert.equal(result.code, 'item_missing');
});
