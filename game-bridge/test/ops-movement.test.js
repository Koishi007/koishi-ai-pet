'use strict';

const test = require('node:test');
const assert = require('node:assert');
const Vec3 = require('vec3');

const { FollowOp } = require('../src/games/minecraft/ops/movement');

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
    tasks: { current: null, snapshot: () => ({}) },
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
