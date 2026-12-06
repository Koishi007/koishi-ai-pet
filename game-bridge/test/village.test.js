'use strict';

const test = require('node:test');
const assert = require('node:assert');

const { pickVillage, clusterPoints } = require('../src/games/minecraft/village');

const point = (x, y, z, kind, weight) => ({ x, y, z, kind, weight });

function house(offsetX) {
  return [
    point(offsetX, 64, 0, 'bed', 2),
    point(offsetX + 3, 64, 2, 'bed', 2),
    point(offsetX + 1, 64, 1, 'villager', 4),
  ];
}

test('村民加两张床认作村庄并给出中心坐标', () => {
  const found = pickVillage(house(0), { x: 40, y: 64, z: 0 });
  assert.ok(found);
  assert.equal(found.members.beds, 2);
  assert.equal(found.members.villagers, 1);
  assert.ok(Math.abs(found.center.x - 1) <= 1);
  assert.equal(found.inside, false);
  assert.ok(found.distance >= 38 && found.distance <= 40);
});

test('站在簇内算正在村庄', () => {
  const found = pickVillage(house(0), { x: 1, y: 64, z: 1 });
  assert.ok(found);
  assert.equal(found.inside, true);
});

test('孤零零的床与职业方块不算村庄', () => {
  assert.equal(pickVillage([point(0, 64, 0, 'bed', 2)], { x: 0, y: 64, z: 0 }), null);
  assert.equal(pickVillage([
    point(0, 64, 0, 'bed', 2),
    point(1, 64, 0, 'job_site', 1.5),
    point(2, 64, 0, 'job_site', 1.5),
  ], { x: 0, y: 64, z: 0 }), null);
});

test('相距很远的两组特征分成两个簇', () => {
  const groups = clusterPoints([...house(0), ...house(200)]);
  assert.equal(groups.length, 2);
});