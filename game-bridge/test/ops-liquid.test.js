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
    pathfinder: { setGoal() {}, stop() {} },
    on() {},
    removeListener() {},
    equip: async (item) => { bot.equipped = true; bot.heldItem = item; },
    lookAt: async () => {},
    activateBlock: async () => {},
    // 装桶走 use_item，服务端按视线射线找源头
    activateItem: async () => {
      if (opts.fill) bot.inventory = { items: () => inventory.concat([{ name: opts.fill, count: 1, slot: 40 }]) };
    },
  };
  bot.heldItem = inventory[0] || null;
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

// 倒桶用例的顶替：落点格先给空气，activateItem 之后改成对应方块
function pouringBot(options) {
  const opts = options || {};
  const holding = opts.holding || 'water_bucket';
  const world = {
    '1,63,0': solidBlock(opts.target || 'air'),
    '1,62,0': solidBlock('dirt'),
  };
  const inventory = [{ name: holding, count: 1, slot: 9 }];
  const bot = {
    entity: { position: new Vec3(0.5, 63, 0), yaw: 0, eyeHeight: 1.65 },
    entities: {},
    inventory: { items: () => inventory.slice() },
    registry: { blocksByName: {} },
    blockAt: (position) => world[`${position.x},${position.y},${position.z}`]
      || solidBlock('air'),
    equip: async (item) => { bot.heldItem = item; },
    lookAt: async () => {},
    pathfinder: { setGoal() {}, stop() {} },
    consume: async () => {
      if (opts.consume) inventory.splice(0, 1);
    },
    activateItem: async () => {
      bot.activated = true;
      if (opts.pourTo) world['1,63,0'] = solidBlock(opts.pourTo);
      if (opts.consume) inventory.splice(0, 1);
      if (opts.spawn) bot.entities[1] = { name: opts.spawn, position: new Vec3(1, 63, 0) };
    },
    on() {},
    removeListener() {},
  };
  bot.heldItem = { name: holding, count: 1, slot: 9 };
  return bot;
}

function solidBlock(name) {
  return {
    name,
    boundingBox: name === 'air' ? 'empty' : 'block',
    position: new Vec3(1, 63, 0),
    getProperties: () => ({}),
  };
}

test('use 对着水源用空桶装成 water_bucket', async () => {
  const water = liquidBlock('water', 0);
  const bot = liquidBot({ '1,63,0': water }, [{ name: 'bucket', count: 1, slot: 9 }],
    { fill: 'water_bucket' });
  const result = await call(ctxOf(bot), 'use', { x: 1, y: 63, z: 0 });
  assert.equal(result.ok, true);
  assert.equal(result.data.action, 'liquid');
  assert.equal(result.data.item, 'water_bucket');
  assert.equal(result.data.liquid, 'water');
});

test('use 对着流动液体给 not_source', async () => {
  const flowing = liquidBlock('water', 3);
  const bot = liquidBot({ '1,63,0': flowing }, [{ name: 'bucket', count: 1, slot: 9 }]);
  const result = await call(ctxOf(bot), 'use', { x: 1, y: 63, z: 0 });
  assert.equal(result.ok, false);
  assert.equal(result.code, 'not_source');
});

test('use 装桶时手上不是空桶给 item_missing', async () => {
  const water = liquidBlock('water', 0);
  const bot = liquidBot({ '1,63,0': water }, [{ name: 'stone', count: 1, slot: 9 }]);
  const result = await call(ctxOf(bot), 'use', { x: 1, y: 63, z: 0 });
  assert.equal(result.ok, false);
  assert.equal(result.code, 'item_missing');
});

test('拿水桶对着空格用 use 倒出水，落点变成 water', async () => {
  const bot = pouringBot({ pourTo: 'water', consume: true });
  const result = await call(ctxOf(bot), 'use', { x: 1, y: 63, z: 0 });
  assert.equal(result.ok, true);
  assert.equal(result.data.action, 'block');
  assert.equal(result.data.target, 'water');
  assert.equal(result.data.poured, true);
});

test('拿岩浆桶倒出 lava', async () => {
  const bot = pouringBot({ holding: 'lava_bucket', pourTo: 'lava', consume: true });
  const result = await call(ctxOf(bot), 'use', { x: 1, y: 63, z: 0 });
  assert.equal(result.ok, true);
  assert.equal(result.data.target, 'lava');
});

test('拿细雪桶倒出 powder_snow', async () => {
  const bot = pouringBot({ holding: 'powder_snow_bucket', pourTo: 'powder_snow', consume: true });
  const result = await call(ctxOf(bot), 'use', { x: 1, y: 63, z: 0 });
  assert.equal(result.ok, true);
  assert.equal(result.data.target, 'powder_snow');
});

test('倒完没出现方块时报 pour_failed，不假装成功', async () => {
  const bot = pouringBot({});
  const result = await call(ctxOf(bot), 'use', { x: 1, y: 63, z: 0 });
  assert.equal(result.ok, false);
  assert.equal(result.code, 'pour_failed');
});

test('落点被别的方块占着时报 occupied', async () => {
  const bot = pouringBot({ target: 'stone' });
  const result = await call(ctxOf(bot), 'use', { x: 1, y: 63, z: 0 });
  assert.equal(result.ok, false);
  assert.equal(result.code, 'occupied');
});

test('鱼桶对着水放出生物', async () => {
  const bot = pouringBot({
    holding: 'cod_bucket', target: 'water', spawn: 'cod', consume: true,
  });
  const result = await call(ctxOf(bot), 'use', { x: 1, y: 63, z: 0 });
  assert.equal(result.ok, true);
  assert.equal(result.data.action, 'entity');
  assert.equal(result.data.target, 'cod');
});

test('鱼桶对着陆地报 not_water', async () => {
  const bot = pouringBot({ holding: 'cod_bucket', target: 'air' });
  const result = await call(ctxOf(bot), 'use', { x: 1, y: 63, z: 0 });
  assert.equal(result.ok, false);
  assert.equal(result.code, 'not_water');
});

test('奶桶自己喝掉，不往世界里倒', async () => {
  const bot = pouringBot({ holding: 'milk_bucket', target: 'air', consume: true });
  const result = await call(ctxOf(bot), 'use', {});
  assert.equal(result.ok, true);
  assert.equal(result.data.action, 'drink');
});

test('空手右键时报 empty_hand', async () => {
  const bot = pouringBot({ target: 'air' });
  bot.heldItem = null;
  const result = await call(ctxOf(bot), 'use', {});
  assert.equal(result.ok, false);
  assert.equal(result.code, 'empty_hand');
});
