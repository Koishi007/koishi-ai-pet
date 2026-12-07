'use strict';

const test = require('node:test');
const assert = require('node:assert');
const Vec3 = require('vec3');

const {
  blocksSelf, hasSupport, placeAt, placeCraftingTable,
} = require('../src/games/minecraft/primitives');

function botAt(x, y, z) {
  return { entity: { position: new Vec3(x, y, z) } };
}

function botWithBlocks(solid) {
  const set = new Set(solid.map(([x, y, z]) => `${x},${y},${z}`));
  return {
    entity: { position: new Vec3(0, 64, 0) },
    blockAt: (pos) => (set.has(`${pos.x},${pos.y},${pos.z}`)
      ? { name: 'stone', boundingBox: 'block' }
      : { name: 'air', boundingBox: 'empty' }),
  };
}

test('脚下那格算压在身上', () => {
  assert.equal(blocksSelf(botAt(10.5, 64, -3.2), new Vec3(10, 64, -4)), true);
});

test('头顶那格算压在身上', () => {
  assert.equal(blocksSelf(botAt(10.5, 64, -3.2), new Vec3(10, 65, -4)), true);
});

test('旁边一格不算', () => {
  assert.equal(blocksSelf(botAt(10.5, 64, -3.2), new Vec3(11, 64, -4)), false);
});

test('脚下方块不算', () => {
  assert.equal(blocksSelf(botAt(10.5, 64, -3.2), new Vec3(10, 63, -4)), false);
});

test('没位置时不拦', () => {
  assert.equal(blocksSelf({ entity: {} }, new Vec3(0, 0, 0)), false);
});

test('下方有实心块算有支撑', () => {
  assert.equal(hasSupport(botWithBlocks([[4, 63, 4]]), new Vec3(4, 64, 4)), true);
});

test('侧面有实心块也算支撑', () => {
  assert.equal(hasSupport(botWithBlocks([[5, 64, 4]]), new Vec3(4, 64, 4)), true);
});

test('六面全空算悬空', () => {
  assert.equal(hasSupport(botWithBlocks([]), new Vec3(4, 64, 4)), false);
});

test('读不到的邻格按没有支撑处理', () => {
  const bot = { blockAt: () => null };
  assert.equal(hasSupport(bot, new Vec3(0, 0, 0)), false);
});

function placeBot(solid, placeError) {
  const set = new Set(solid.map(([x, y, z]) => `${x},${y},${z}`));
  const bot = {
    entity: { position: new Vec3(0.5, 64, 0.5) },
    blockAt: (pos) => (set.has(`${pos.x},${pos.y},${pos.z}`)
      ? { name: 'stone', boundingBox: 'block' }
      : { name: 'air', boundingBox: 'empty' }),
    equip: async (item) => { bot.heldItem = item; },
    placeBlock: async () => { if (placeError) throw placeError; },
  };
  return bot;
}

test('placeAt 拦住压在自己身上的格子', async () => {
  await assert.rejects(placeAt(placeBot([]), { name: 'dirt' }, new Vec3(0, 64, 0)),
                       /压在自己身上/);
});

test('placeAt 六面全空时报没有参照块', async () => {
  await assert.rejects(placeAt(placeBot([]), { name: 'dirt' }, new Vec3(4, 64, 4)),
                       /四周没有可放置的参照块/);
});

test('placeAt 有参照块但服务器拒绝时带出原话', async () => {
  const bot = placeBot([[4, 63, 4]], new Error('Server refused to place'));
  await assert.rejects(placeAt(bot, { name: 'dirt' }, new Vec3(4, 64, 4)),
                       /Server refused to place/);
});

test('placeAt 先试普通方块的面，交互方块排最后', async () => {
  const names = { '3,64,4': 'crafting_table', '4,65,4': 'oak_planks' };
  const calls = [];
  const bot = {
    entity: { position: new Vec3(0.5, 64, 0.5) },
    blockAt: (position) => {
      const id = names[`${position.x},${position.y},${position.z}`];
      return id
        ? { name: id, boundingBox: 'block', position }
        : { name: 'air', boundingBox: 'empty', position };
    },
    equip: async (item) => { bot.heldItem = item; },
    placeBlock: async (ref) => {
      calls.push(`${ref.position.x},${ref.position.y},${ref.position.z}`);
      throw new Error('Server refused to place');
    },
  };
  await assert.rejects(placeAt(bot, { name: 'dirt' }, new Vec3(4, 64, 4)));
  assert.equal(calls[0], '4,65,4');
  assert.equal(calls[calls.length - 1], '3,64,4');
});

function tableBot(items, blocks, recipes) {
  const placed = new Map();
  const keyOf = (position) => `${position.x},${position.y},${position.z}`;
  const bot = {
    entity: { position: new Vec3(0.5, 64, 0.5) },
    inventory: { items: () => items.slice() },
    registry: { itemsByName: { crafting_table: { id: 1 } } },
    recipesFor: () => recipes || [],
    craft: async () => {},
    blockAt: (position) => {
      const key = keyOf(position);
      if (placed.has(key)) return { ...placed.get(key), position };
      const name = blocks[key] || 'air';
      return { name, boundingBox: name === 'air' ? 'empty' : 'block', position };
    },
    equip: async (item) => { bot.heldItem = item; },
    placeBlock: async (ref, face) => {
      const key = keyOf(ref.position.plus(face));
      placed.set(key, { name: 'crafting_table', boundingBox: 'block' });
    },
  };
  return bot;
}

test('没有台子也没有木板：说明材料不够，不返回 null', async () => {
  await assert.rejects(placeCraftingTable(tableBot([], {}, [])),
                       /没有木板或材料不够/);
});

test('脚边四格都被占：说明哪格是什么', async () => {
  const items = [{ name: 'crafting_table', count: 1 }];
  const blocks = {
    '1,64,0': 'stone', '-1,64,0': 'stone',
    '0,64,1': 'stone', '0,64,-1': 'stone',
  };
  await assert.rejects(placeCraftingTable(tableBot(items, blocks)),
                       /不是空格，那里是 stone/);
});

test('有空格且有支撑：放下工作台并返回方块', async () => {
  const items = [{ name: 'crafting_table', count: 1 }];
  const blocks = {
    '1,63,0': 'stone',
    '-1,64,0': 'stone', '0,64,1': 'stone', '0,64,-1': 'stone',
  };
  const placed = await placeCraftingTable(tableBot(items, blocks));
  assert.equal(placed.name, 'crafting_table');
});
