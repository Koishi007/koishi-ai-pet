'use strict';

const test = require('node:test');
const assert = require('node:assert');

const { ALLOWED, MAX_LENGTH, checkCommand, looksFailed } = require('../src/games/minecraft/commands');

test('白名单内的动词通过', () => {
  for (const verb of ALLOWED) {
    assert.equal(checkCommand(`/${verb}`).ok, true, verb);
  }
});

test('必要的形式校验', () => {
  assert.equal(checkCommand('give @p dirt').ok, false);
  assert.equal(checkCommand('/').ok, false);
  assert.equal(checkCommand(`/give ${'x'.repeat(MAX_LENGTH)}`).ok, false);
});

test('白名单外的动词被拒', () => {
  for (const verb of ['fill', 'kill', 'gamerule', 'op', 'ban', 'deop', 'difficulty']) {
    const result = checkCommand(`/${verb} a b c`);
    assert.equal(result.ok, false, verb);
    assert.equal(result.verb, verb);
  }
});

test('选择器除 list 外一律拒绝', () => {
  assert.equal(checkCommand('/tp @a 0 0 0').ok, false);
  assert.equal(checkCommand('/give @p minecraft:dirt').ok, false);
  assert.equal(checkCommand('/setblock @e 0 0 0 stone').ok, false);
  assert.equal(checkCommand('/list @a').ok, true);
  assert.equal(checkCommand('/tp KoiLull 0 64 0').ok, true);
});

test('回执判失败', () => {
  assert.equal(looksFailed('Unknown item'), true);
  assert.equal(looksFailed('No player was found'), true);
  assert.equal(looksFailed('You do not have permission'), true);
  assert.equal(looksFailed('There is no structure with type "minecraft:village"'), true);
  assert.equal(looksFailed('There is no biome with type "minecraft:foo"'), true);
  assert.equal(looksFailed('...on_pickaxe{Damage:240} 1<--[HERE]'), true);
  assert.equal(looksFailed('The nearest minecraft:village_plains is at [-2096, ~, 736]'),
    false);
  assert.equal(looksFailed('The time is 1000'), false);
  assert.equal(looksFailed(''), false);
});