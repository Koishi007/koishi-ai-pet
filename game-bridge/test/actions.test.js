'use strict';

const test = require('node:test');
const assert = require('node:assert');
const Vec3 = require('vec3');

const { blocksSelf, hasSupport, placeAt } = require('../src/games/minecraft/actions');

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
  return {
    entity: { position: new Vec3(0.5, 64, 0.5) },
    blockAt: (pos) => (set.has(`${pos.x},${pos.y},${pos.z}`)
      ? { name: 'stone', boundingBox: 'block' }
      : { name: 'air', boundingBox: 'empty' }),
    equip: async () => {},
    placeBlock: async () => { if (placeError) throw placeError; },
  };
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
