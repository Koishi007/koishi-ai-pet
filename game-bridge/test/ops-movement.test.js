'use strict';

const test = require('node:test');
const assert = require('node:assert');
const Vec3 = require('vec3');

const { FollowOp } = require('../src/games/minecraft/ops/movement');
const { goalsFor } = require('../src/games/minecraft/primitives');

function fakeCtx() {
  const target = {
    position: new Vec3(2, 64, 0), isValid: true, yaw: 0, name: 'player',
  };
  const bot = {
    entity: { position: new Vec3(0, 64, 0), onGround: true },
    players: { Owner: { entity: target } },
    pathfinder: { setGoal() {} },
    on() {}, removeListener() {},
  };
  return {
    bot,
    settings: {}, state: {},
  };
}

test('follow 搬迁后公共件引用齐全', async () => {
  const op = new FollowOp('follow', fakeCtx(), { name: 'Owner' }, {});
  const stop = setTimeout(() => op.cancel('测试停止'), 60);
  try {
    await op.run();
  } finally {
    clearTimeout(stop);
  }
  assert.doesNotMatch(op.error, /not defined/);
  assert.equal(op.status, 'cancelled');
});

function floorBot(surface) {
  return {
    blockAt: (position) => {
      if (position.y < 64) return { name: surface, boundingBox: 'block' };
      if (surface === 'water' && position.y === 63) return { name: 'water', boundingBox: 'empty' };
      return { name: 'air', boundingBox: 'empty' };
    },
  };
}

test('站得住的坐标按三维距离寻路', () => {
  const goal = goalsFor(floorBot('stone'), 10, 64, 20, 2);
  assert.equal(goal.constructor.name, 'GoalNear');
});

test('水面这类站不住的坐标只按水平距离寻路', () => {
  const goal = goalsFor(floorBot('water'), 10, 63, 20, 2);
  assert.equal(goal.constructor.name, 'GoalNearXZ');
});

test('埋在地下的实心方块按三维距离寻路', () => {
  // 目标格本身是矿石这类实心方块，站不上去；若退回水平判定，站地表就会误判为已到达
  const bot = {
    blockAt: (position) => (position.y <= 41
      ? { name: 'iron_ore', boundingBox: 'block' }
      : { name: 'air', boundingBox: 'empty' }),
  };
  const goal = goalsFor(bot, 818, 41, -1370, 3);
  assert.equal(goal.constructor.name, 'GoalNear');
});
