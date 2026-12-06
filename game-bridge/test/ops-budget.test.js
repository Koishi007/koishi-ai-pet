'use strict';

const test = require('node:test');
const assert = require('node:assert');

const { createOp } = require('../src/games/minecraft/ops');

const STRICT = {};

test('脚本内单步用声明的 timeout 作为预算', () => {
  const op = createOp('goto', STRICT, { x: 1, y: 64, z: 2 });
  assert.equal(op.timeoutMs, 10000);
});

test('模型传的 timeoutMs 覆盖声明值', () => {
  const op = createOp('goto', STRICT, { x: 1, y: 64, z: 2, timeoutMs: 5000 });
  assert.equal(op.timeoutMs, 5000);
});

test('声明 timeout 为 0 的 op 不设限', () => {
  const op = createOp('follow', STRICT, { name: 'KoiLull' });
  assert.equal(op.timeoutMs, 0);
  assert.equal(op.remainingMs(), Infinity);
});

test('remainingMs 按已消耗时间递减，within 取较小者', () => {
  const op = createOp('goto', STRICT, { x: 1, y: 64, z: 2 });
  op.startedAt = Date.now() - 6000;
  assert.ok(op.remainingMs() <= 4000 && op.remainingMs() > 3000);
  assert.ok(op.within(8000) <= 4000);
});
