'use strict';

const test = require('node:test');
const assert = require('node:assert');
const Vec3 = require('vec3');

const { call } = require('../src/games/minecraft/ops');

function harvestBot(drop) {
  const wheat = {
    name: 'wheat',
    boundingBox: 'empty',
    position: new Vec3(1, 64, 0),
    getProperties: () => ({ age: 7 }),
  };
  const collected = [];
  const bot = {
    entity: { position: new Vec3(0, 64, 0) },
    entities: drop ? { 9: drop } : {},
    inventory: { items: () => [] },
    registry: { blocksByName: {} },
    blockAt: (position) => (position.x === 1 && position.y === 64 && position.z === 0 ? wheat : null),
    findBlocks: ({ matching }) => (matching(wheat) ? [wheat.position] : []),
    dig: async () => {},
    pathfinder: { setGoal() {}, stop() {} },
    on() {},
    removeListener() {},
    collectBlock: {
      collect: async (targets) => { collected.push(targets); },
      cancelTask: () => {},
    },
  };
  return { bot, collected };
}

test('harvest 收完顺手捡起掉落的作物', async () => {
  const drop = {
    position: new Vec3(1, 64, 0),
    getDroppedItem: () => ({ name: 'wheat', count: 1 }),
  };
  const { bot, collected } = harvestBot(drop);
  const result = await call({ bot, state: {}, emit: () => {} }, 'harvest', { crop: 'wheat' });
  assert.equal(result.ok, true);
  assert.equal(result.data.count, 1);
  assert.deepEqual(result.data.cells, [{ x: 1, y: 63, z: 0, crop: 'wheat' }]);
  assert.equal(collected.length, 1);
  assert.deepEqual(collected[0], [drop]);
  // 插件 resolve 不代表掉落物已进背包，按实体是否消失报数
  assert.equal(result.data.picked, 0);
  assert.equal(result.data.left, 1);
});

test('harvest 掉落物消失后才算捡到', async () => {
  const drop = {
    position: new Vec3(1, 64, 0),
    getDroppedItem: () => ({ name: 'wheat', count: 1 }),
  };
  const { bot } = harvestBot(drop);
  bot.collectBlock.collect = async () => { delete bot.entities[9]; };
  const result = await call({ bot, state: {}, emit: () => {} }, 'harvest', { crop: 'wheat' });
  assert.equal(result.data.picked, 1);
  assert.equal(result.data.left, 0);
});

test('harvest 不捡别的作物掉落物', async () => {
  const drop = {
    position: new Vec3(1, 64, 0),
    getDroppedItem: () => ({ name: 'carrot', count: 1 }),
  };
  const { bot, collected } = harvestBot(drop);
  await call({ bot, state: {}, emit: () => {} }, 'harvest', { crop: 'wheat' });
  assert.equal(collected.length, 0);
});
