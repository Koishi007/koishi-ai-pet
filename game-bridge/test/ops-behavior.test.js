'use strict';

const test = require('node:test');
const assert = require('node:assert');
const Vec3 = require('vec3');

const { call } = require('../src/games/minecraft/ops');

function makeBot(overrides) {
  const bot = {
    entity: { position: new Vec3(0, 64, 0) },
    inventory: { items: () => [] },
    blockAt: () => null,
    findBlock: () => null,
    findBlocks: () => [],
    heldItem: null,
    registry: { blocksByName: { oak_door: { name: 'oak_door' }, acacia_door: { name: 'acacia_door' } } },
    ...overrides,
  };
  if (!overrides || !overrides.equip) {
    bot.equip = async (item) => { bot.heldItem = item; };
  }
  return bot;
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

test('container 一件也没存进去时标出容器已满', async () => {
  const position = new Vec3(1, 64, 0);
  const box = {
    containerItems: () => [],
    withdraw: async () => {},
    deposit: async () => { throw new Error('Destination full'); },
    close: () => {},
  };
  const bot = makeBot({
    findBlocks: () => [position],
    blockAt: () => chestAt(position),
    inventory: { items: () => [{ name: 'cobblestone', type: 1, count: 64, slot: 0 }] },
    openBlock: async () => box,
  });
  const result = await call(makeCtx(bot), 'container', { put: 'cobblestone' });
  assert.equal(result.ok, true);
  assert.equal(result.data.full, true);
  assert.equal(result.data.stored, 0);
});

test('find_blocks 按距离升序返回多处同名方块', async () => {
  const near = { name: 'chest', boundingBox: 'block', position: new Vec3(1, 64, 0) };
  const far = { name: 'chest', boundingBox: 'block', position: new Vec3(3, 64, 0) };
  const bot = makeBot({
    registry: { blocksByName: { chest: { name: 'chest' } } },
    findBlocks: () => [far.position, near.position],
    blockAt: (position) => (position.equals(far.position) ? far : near),
  });
  const result = await call(makeCtx(bot), 'find_blocks', { block: 'chest', count: 2 });
  assert.equal(result.ok, true);
  assert.equal(result.data.count, 2);
  assert.deepEqual(result.data.position, { x: 1, y: 64, z: 0 });
  assert.deepEqual(result.data.positions.map((row) => row.position),
    [{ x: 1, y: 64, z: 0 }, { x: 3, y: 64, z: 0 }]);
});

test('find_blocks 的逗号分隔名字同样收', async () => {
  const door = { name: 'oak_door', boundingBox: 'block', position: new Vec3(1, 64, 1) };
  const bot = makeBot({
    findBlocks: () => [door.position],
    blockAt: () => door,
  });
  const result = await call(makeCtx(bot), 'find_blocks', { block: 'oak_door,acacia_door' });
  assert.equal(result.data.found, true);
  assert.equal(result.data.item, 'oak_door');
});

test('find_blocks 没找到时 found 为 false、positions 为空', async () => {
  const result = await call(makeCtx(makeBot()), 'find_blocks', { block: 'oak_door' });
  assert.equal(result.ok, true);
  assert.equal(result.data.found, false);
  assert.equal(result.data.position, null);
  assert.deepEqual(result.data.positions, []);
});

test('place 背包里没有方块时给 item_missing', async () => {
  const bot = makeBot();
  const result = await call(makeCtx(bot), 'place', { x: 1, y: 64, z: 0, block: 'dirt' });
  assert.equal(result.ok, false);
  assert.equal(result.code, 'item_missing');
});

test('place 装不上方块时提前返回', async () => {
  let blocked = 0;
  const bot = makeBot({
    inventory: { items: () => [{ name: 'dirt', type: 2, count: 4, slot: 1 }] },
    blockAt: (spot) => ({ name: 'stone', boundingBox: 'block', position: spot }),
    equip: async () => {},
    placeBlock: async () => { blocked += 1; },
  });
  const result = await call(makeCtx(bot), 'place', { x: 1, y: 64, z: 0, block: 'dirt' });
  assert.equal(result.ok, false);
  assert.equal(result.code, 'equip_failed');
  assert.equal(blocked, 0);
});

test('equip 在主手切换没生效时按槽位重选快捷栏', async () => {
  const bot = makeBot({
    inventory: { items: () => [{ name: 'cobblestone', type: 1, count: 64, slot: 37 }] },
    equip: async () => {},
  });
  bot.setQuickBarSlot = (slot) => {
    bot.quickBarSlot = slot;
    bot.heldItem = bot.inventory.items()[0];
  };
  const result = await call(makeCtx(bot), 'equip', { item: 'cobblestone' });
  assert.equal(result.ok, true);
  assert.equal(bot.quickBarSlot, 1);
});

test('穿护甲后按护甲槽上的名字确认落位', async () => {
  const helmet = { name: 'iron_helmet', type: 1, count: 1, slot: 5 };
  const bot = makeBot({
    inventory: { items: () => [helmet], slots: { 5: helmet } },
    equip: async () => {},
  });
  const result = await call(makeCtx(bot), 'equip', { item: 'iron_helmet' });
  assert.equal(result.ok, true);
  assert.equal(result.data.slot, 'head');
});

test('fill 一格都没放上时报出原因', async () => {
  const bot = makeBot({
    inventory: { items: () => [{ name: 'cobblestone', type: 1, count: 8, slot: 36 }] },
    blockAt: () => ({ name: 'air', boundingBox: 'empty' }),
  });
  const result = await call(makeCtx(bot), 'fill',
    { x1: 0, y1: 64, z1: 0, x2: 2, y2: 64, z2: 0, block: 'cobblestone' });
  assert.equal(result.ok, false);
  assert.match(result.reason, /一格也没填上/);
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
  bot.equip = async (item) => { bot.heldItem = item; };
  bot.placeBlock = async () => {};
  bot.dig = async () => {};
  const result = await call({ bot, state: {}, emit: () => {} }, 'place',
    { x: 0, y: 64, z: 0, block: 'dirt' });
  assert.equal(moved, true);
  assert.equal(result.ok, true);
  assert.deepEqual(result.data.position, { x: 0, y: 64, z: 0 });
  assert.equal(result.data.replaced, '');
});


