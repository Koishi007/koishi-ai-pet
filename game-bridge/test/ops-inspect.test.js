'use strict';

const test = require('node:test');
const assert = require('node:assert');
const Vec3 = require('vec3');

const { call } = require('../src/games/minecraft/ops');

/** 按坐标表返回方块；表里没有的坐标当空气。 */
function inspectBot(solid) {
  const table = new Map(Object.entries(solid));
  const bot = {
    entity: { position: new Vec3(5.5, 64, 5.5) },
    registry: { blocksByName: { cobblestone: { name: 'cobblestone' } } },
    blockAt: (position) => {
      const found = table.get(`${position.x},${position.y},${position.z}`);
      if (found) return { position, ...found };
      return { position, name: 'air', boundingBox: 'empty' };
    },
  };
  return bot;
}

function ctxOf(bot) {
  return { bot, state: {}, emit: () => {} };
}

function block(name) {
  return { name, boundingBox: name === 'air' ? 'empty' : 'block' };
}

function codesOf(cell) {
  return cell.blockers.map((one) => one.code);
}

test('inspect 六面全空时报没有支撑', async () => {
  const result = await call(ctxOf(inspectBot({})), 'inspect', { x: 4, y: 64, z: 4 });
  assert.equal(result.ok, true);
  const cell = result.data.cells[0];
  assert.equal(cell.air, true);
  assert.equal(cell.placeable, false);
  assert.deepEqual(codesOf(cell), ['no_support']);
  assert.ok(cell.hint);
});

test('inspect 只有工作台与门能靠时判为放不上', async () => {
  const bot = inspectBot({
    '3,64,4': block('crafting_table'),
    '5,64,4': block('acacia_door'),
  });
  const result = await call(ctxOf(bot), 'inspect', { x: 4, y: 64, z: 4 });
  const cell = result.data.cells[0];
  assert.equal(cell.placeable, false);
  assert.deepEqual(cell.support, ['east', 'west']);
  const blocked = cell.blockers.filter((one) => one.code === 'interactive_support');
  assert.deepEqual(blocked.map((one) => one.direction), ['east', 'west']);
  assert.deepEqual(blocked.map((one) => one.block), ['acacia_door', 'crafting_table']);
});

test('inspect 有普通方块能靠时判为可放', async () => {
  const bot = inspectBot({
    '3,64,4': block('crafting_table'),
    '4,65,4': block('oak_planks'),
  });
  const result = await call(ctxOf(bot), 'inspect', { x: 4, y: 64, z: 4 });
  const cell = result.data.cells[0];
  assert.equal(cell.placeable, true);
  assert.deepEqual(cell.blockers, []);
  assert.deepEqual(cell.support, ['up', 'west']);
  assert.equal(cell.faces.up, 'oak_planks');
});

test('inspect 目标格被占时报 occupied', async () => {
  const bot = inspectBot({ '4,64,4': block('cobblestone') });
  const result = await call(ctxOf(bot), 'inspect', { x: 4, y: 64, z: 4 });
  const cell = result.data.cells[0];
  assert.equal(cell.air, false);
  assert.equal(cell.placeable, false);
  assert.ok(codesOf(cell).includes('occupied'));
});

test('inspect 目标是自己站的格时报 self_position', async () => {
  const bot = inspectBot({ '0,65,0': block('oak_planks') });
  bot.entity.position = new Vec3(0.5, 64, 0.5);
  const result = await call(ctxOf(bot), 'inspect', { x: 0, y: 64, z: 0 });
  assert.deepEqual(codesOf(result.data.cells[0]), ['self_position']);
});

test('inspect 读不到区块时报未加载', async () => {
  const bot = { entity: { position: new Vec3(0, 64, 0) }, blockAt: () => null };
  const result = await call(ctxOf(bot), 'inspect', { x: 4, y: 64, z: 4 });
  assert.ok(codesOf(result.data.cells[0]).includes('unloaded'));
});

test('inspect 站位太远时报够不着，但结构上仍可放', async () => {
  const bot = inspectBot({ '4,63,4': block('stone') });
  bot.entity.position = new Vec3(30, 64, 30);
  const result = await call(ctxOf(bot), 'inspect', { x: 4, y: 64, z: 4 });
  const cell = result.data.cells[0];
  assert.equal(cell.placeable, true);
  assert.ok(codesOf(cell).includes('out_of_reach'));
  assert.ok(cell.hint);
});

test('inspect 一次查多格', async () => {
  const bot = inspectBot({ '4,63,4': block('stone') });
  const result = await call(ctxOf(bot), 'inspect', {
    position: [[4, 64, 4], { x: 6, y: 64, z: 4 }],
  });
  assert.equal(result.data.count, 2);
  assert.deepEqual(result.data.cells.map((one) => one.placeable), [true, false]);
});

test('inspect 的三元数字组按一格算', async () => {
  const bot = inspectBot({ '4,63,4': block('stone') });
  const result = await call(ctxOf(bot), 'inspect', { position: [4, 64, 4] });
  assert.equal(result.data.count, 1);
  assert.equal(result.data.cells[0].placeable, true);
});