'use strict';

const test = require('node:test');
const assert = require('node:assert');
const Vec3 = require('vec3');
const mcData = require('minecraft-data')('1.21.1');
const Item = require('prismarine-item')('1.21.1');

const { call } = require('../src/games/minecraft/ops');

function stack(name, count = 1) {
  const def = mcData.itemsByName[name];
  return new Item(def.id, name, count, 0, null);
}

function makeBot(items, extra) {
  const anvil = { name: 'anvil', position: new Vec3(1, 64, 0), boundingBox: 'block' };
  return {
    entity: { position: new Vec3(0, 64, 0) },
    inventory: { items: () => items },
    experience: { level: 10 },
    game: { gameMode: 'survival' },
    registry: mcData,
    blockAt: () => anvil,
    findBlocks: () => [anvil.position],
    ...extra,
  };
}

function makeCtx(bot) {
  return { bot, state: {}, emit: () => {} };
}

function anvilWindow(log) {
  return {
    close() { log.push('close'); },
    async combine(one, two, name) { log.push(['combine', one.name, two.name, name || '']); },
    async rename(one, name) { log.push(['rename', one.name, name || '']); },
  };
}

test('anvil 用材料修补同名工具', async () => {
  const log = [];
  const bot = makeBot([stack('iron_pickaxe'), stack('iron_ingot')], {
    openAnvil: async () => anvilWindow(log),
  });
  const result = await call(makeCtx(bot), 'anvil', { item: 'iron_pickaxe' });
  assert.equal(result.ok, true);
  assert.equal(result.data.with, 'iron_ingot');
  assert.equal(result.data.cost, 1);
  assert.deepEqual(log.find((row) => Array.isArray(row)),
    ['combine', 'iron_pickaxe', 'iron_ingot', '']);
});

test('anvil 经验不足时不开界面', async () => {
  let opened = 0;
  const bot = makeBot([stack('iron_pickaxe'), stack('iron_ingot')], {
    experience: { level: 0 },
    openAnvil: async () => { opened += 1; return anvilWindow([]); },
  });
  const result = await call(makeCtx(bot), 'anvil', { item: 'iron_pickaxe' });
  assert.equal(result.ok, false);
  assert.match(result.reason, /经验/);
  assert.equal(opened, 0);
});

test('anvil 只给 name 时走改名', async () => {
  const log = [];
  const bot = makeBot([stack('iron_pickaxe')], {
    openAnvil: async () => anvilWindow(log),
  });
  const result = await call(makeCtx(bot), 'anvil',
    { item: 'iron_pickaxe', name: '一把好镐' });
  assert.equal(result.ok, true);
  assert.deepEqual(log.find((row) => Array.isArray(row)), ['rename', 'iron_pickaxe', '一把好镐']);
});

test('smith 按 1.20 的三个槽放入并取出成品', async () => {
  const placed = [];
  const window = { inventoryStart: 4, inventoryEnd: 40, slots: [], close() {} };
  const bot = makeBot([
    stack('diamond_pickaxe'), stack('netherite_ingot'),
    stack('netherite_upgrade_smithing_template'),
  ], {
    blockAt: () => ({ name: 'smithing_table', position: new Vec3(1, 64, 0) }),
    openBlock: async () => window,
    transfer: async ({ destStart }) => {
      placed.push(destStart);
      if (destStart === 2) window.slots[3] = stack('netherite_pickaxe');
    },
    putAway: async (slot) => { window.taken = slot; },
  });
  const result = await call(makeCtx(bot), 'smith', { item: 'diamond_pickaxe' });
  assert.equal(result.ok, true);
  assert.equal(result.data.item, 'netherite_pickaxe');
  assert.deepEqual(placed, [0, 1, 2]);
  assert.equal(window.taken, 3);
});

test('smith 缺模板时先报缺什么', async () => {
  const bot = makeBot([stack('diamond_pickaxe'), stack('netherite_ingot')], {
    blockAt: () => ({ name: 'smithing_table', position: new Vec3(1, 64, 0) }),
    openBlock: async () => ({ inventoryStart: 4, inventoryEnd: 40, slots: [], close() {} }),
  });
  const result = await call(makeCtx(bot), 'smith', { item: 'diamond_pickaxe' });
  assert.equal(result.ok, false);
  assert.match(result.reason, /netherite_upgrade_smithing_template/);
});