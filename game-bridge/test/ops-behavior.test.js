'use strict';

const test = require('node:test');
const assert = require('node:assert');
const Vec3 = require('vec3');

const { call } = require('../src/games/minecraft/ops');

function makeBot(overrides) {
  return {
    entity: { position: new Vec3(0, 64, 0) },
    inventory: { items: () => [] },
    blockAt: () => null,
    findBlock: () => null,
    findBlocks: () => [],
    registry: { blocksByName: { oak_door: { name: 'oak_door' }, acacia_door: { name: 'acacia_door' } } },
    ...overrides,
  };
}

function makeCtx(bot) {
  return { bot, state: {}, emit: () => {} };
}

function chestAt(position) {
  return { name: 'chest', boundingBox: 'block', position };
}

function emptyBox() {
  return {
    containerItems: () => [],
    withdraw: async () => {},
    deposit: async () => {},
    close: () => {},
  };
}

test('container 缺名字跳过，列在 missingTake 与 missingPut 里', async () => {
  const position = new Vec3(0, 64, 0);
  const withdrawn = [];
  const deposited = [];
  const box = {
    containerItems: () => [{ name: 'iron_ingot', type: 1, count: 2, slot: 0 }],
    withdraw: async (type, meta, count) => { withdrawn.push(count); },
    deposit: async (type, meta, count) => { deposited.push(count); },
    close: () => {},
  };
  const bot = makeBot({
    blockAt: () => chestAt(position),
    inventory: { items: () => [{ name: 'dirt', type: 2, count: 5, slot: 1 }] },
    openBlock: async () => box,
  });
  const result = await call(makeCtx(bot), 'container', {
    x: 0, y: 64, z: 0, take: ['gold_ingot', 'iron_ingot'], put: ['dirt', 'sand'],
  });
  assert.equal(result.ok, true);
  assert.deepEqual(result.data.missingTake, ['gold_ingot']);
  assert.deepEqual(result.data.missingPut, ['sand']);
  assert.equal(result.data.taken, 2);
  assert.equal(result.data.stored, 5);
  assert.deepEqual(withdrawn, [2]);
  assert.deepEqual(deposited, [5]);
});

test('container 不传坐标时找最近的容器并走过去', async () => {
  const position = new Vec3(1, 64, 0);
  const bot = makeBot({
    findBlocks: () => [position],
    blockAt: () => chestAt(position),
    openBlock: async () => emptyBox(),
  });
  const result = await call(makeCtx(bot), 'container', {});
  assert.equal(result.ok, true);
  assert.deepEqual(result.data.position, { x: 1, y: 64, z: 0 });
});

test('container 附近没有容器时给 no_container', async () => {
  const result = await call(makeCtx(makeBot()), 'container', {});
  assert.equal(result.ok, false);
  assert.equal(result.code, 'no_container');
});

test('find_block 收多个名字，返回最近的一个', async () => {
  const door = { name: 'acacia_door', boundingBox: 'block', position: new Vec3(2, 64, 1) };
  const bot = makeBot({
    findBlock: ({ matching }) => (matching(door) ? door : null),
  });
  const result = await call(makeCtx(bot), 'find_block', { block: ['oak_door', 'acacia_door'] });
  assert.equal(result.ok, true);
  assert.equal(result.data.found, true);
  assert.equal(result.data.item, 'acacia_door');
  assert.deepEqual(result.data.position, { x: 2, y: 64, z: 1 });
});

test('find_block 的逗号分隔名字同样收', async () => {
  const door = { name: 'oak_door', boundingBox: 'block', position: new Vec3(1, 64, 1) };
  const bot = makeBot({
    findBlock: ({ matching }) => (matching(door) ? door : null),
  });
  const result = await call(makeCtx(bot), 'find_block', { block: 'oak_door,acacia_door' });
  assert.equal(result.data.found, true);
  assert.equal(result.data.item, 'oak_door');
});

test('find_block 没找到时 found 为 false、position 为 null', async () => {
  const result = await call(makeCtx(makeBot()), 'find_block', { block: 'oak_door' });
  assert.equal(result.ok, true);
  assert.equal(result.data.found, false);
  assert.equal(result.data.position, null);
});

test('goto 收到 found:false 时给 not_found，不报坐标不完整', async () => {
  const result = await call(makeCtx(makeBot()), 'goto', { found: false, item: 'oak_door' });
  assert.equal(result.ok, false);
  assert.equal(result.code, 'not_found');
});

test('place 目标格被占时挖掉原方块再放，位置仍是目标格', async () => {
  const dest = new Vec3(1, 64, 0);
  const dug = [];
  let occupied = true;
  const bot = makeBot({
    inventory: { items: () => [{ name: 'dirt', type: 2, count: 4, slot: 1 }] },
    blockAt: (spot) => {
      if (spot.x === dest.x && spot.y === dest.y && spot.z === dest.z) {
        return occupied
          ? { name: 'grass_block', boundingBox: 'block', position: dest }
          : { name: 'air', boundingBox: 'empty', position: dest };
      }
      return { name: 'stone', boundingBox: 'block', position: spot };
    },
    equip: async () => {},
    dig: async (block) => { dug.push(block.name); occupied = false; },
    placeBlock: async () => {},
  });
  const result = await call(makeCtx(bot), 'place', { x: 1, y: 64, z: 0, block: 'dirt' });
  assert.equal(result.ok, true);
  assert.deepEqual(result.data.position, { x: 1, y: 64, z: 0 });
  assert.equal(result.data.replaced, 'grass_block');
  assert.deepEqual(dug, ['grass_block']);
});

test('place 遇到箱子不挖掉', async () => {
  const dug = [];
  const bot = makeBot({
    inventory: { items: () => [{ name: 'dirt', type: 2, count: 4, slot: 1 }] },
    blockAt: (spot) => ({ name: 'chest', boundingBox: 'block', position: spot }),
    equip: async () => {},
    dig: async (block) => { dug.push(block.name); },
    placeBlock: async () => {},
  });
  const result = await call(makeCtx(bot), 'place', { x: 1, y: 64, z: 0, block: 'dirt' });
  assert.equal(result.ok, false);
  assert.deepEqual(dug, []);
});

test('place 目标是脚下那格时先走开再放', async () => {
  const { EventEmitter } = require('node:events');
  const bot = new EventEmitter();
  bot.entity = { position: new Vec3(0, 64, 0) };
  let moved = false;
  bot.pathfinder = {
    goal: null,
    setGoal() {
      moved = true;
      bot.entity.position = new Vec3(1.5, 64, 0.5);
      setImmediate(() => bot.emit('goal_reached'));
    },
  };
  const solid = (name, position) => ({ name, boundingBox: 'block', position });
  const empty = (position) => ({ name: 'air', boundingBox: 'empty', position });
  bot.blockAt = (spot) => {
    if (spot.y === 63) return solid('stone', spot);
    if (spot.y >= 64) return empty(spot);
    return solid('stone', spot);
  };
  bot.inventory = { items: () => [{ name: 'dirt', type: 2, count: 4, slot: 1 }] };
  bot.equip = async () => {};
  bot.placeBlock = async () => {};
  bot.dig = async () => {};
  const result = await call({ bot, state: {}, emit: () => {} }, 'place',
    { x: 0, y: 64, z: 0, block: 'dirt' });
  assert.equal(moved, true);
  assert.equal(result.ok, true);
  assert.deepEqual(result.data.position, { x: 0, y: 64, z: 0 });
  assert.equal(result.data.replaced, '');
});


