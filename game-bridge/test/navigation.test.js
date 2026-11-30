'use strict';

const test = require('node:test');
const assert = require('node:assert');
const Vec3 = require('vec3');

const { blocksView, bearingName } = require('../src/games/minecraft/navigation');

function botAt(x, z) {
  return { entity: { position: new Vec3(x, 64, z) } };
}

function ownerAt(x, z, yaw) {
  return { position: new Vec3(x, 64, z), yaw };
}

test('主人面朝北时，正前方 2 格内算挡视线', () => {
  assert.equal(blocksView(botAt(0, -1.5), ownerAt(0, 0, 0)), true);
});

test('站在主人身后不算挡视线', () => {
  assert.equal(blocksView(botAt(0, 1.5), ownerAt(0, 0, 0)), false);
});

test('正前方但超过 2 格不算挡视线', () => {
  assert.equal(blocksView(botAt(0, -3), ownerAt(0, 0, 0)), false);
});

test('正侧方不算挡视线', () => {
  assert.equal(blocksView(botAt(1.5, 0), ownerAt(0, 0, 0)), false);
});

test('主人面朝西时，-x 方向算前方', () => {
  assert.equal(blocksView(botAt(-1.5, 0), ownerAt(0, 0, Math.PI / 2)), true);
  assert.equal(blocksView(botAt(1.5, 0), ownerAt(0, 0, Math.PI / 2)), false);
});

test('压在同一格上不计', () => {
  assert.equal(blocksView(botAt(0, 0), ownerAt(0, 0, 0)), false);
});

test('缺位置时不报错', () => {
  assert.equal(blocksView({}, ownerAt(0, 0, 0)), false);
  assert.equal(blocksView(botAt(0, -1.5), {}), false);
});

test('角度换成八方位', () => {
  assert.equal(bearingName(0), '东');
  assert.equal(bearingName(Math.PI / 4), '东南');
  assert.equal(bearingName(Math.PI / 2), '南');
  assert.equal(bearingName(Math.PI), '西');
  assert.equal(bearingName(-Math.PI / 2), '北');
});

test('超出圈的角度折回一圈内', () => {
  assert.equal(bearingName(Math.PI * 2 + Math.PI), '西');
  assert.equal(bearingName(-Math.PI * 2), '东');
});
