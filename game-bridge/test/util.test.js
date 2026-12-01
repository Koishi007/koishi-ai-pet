'use strict';

/** 名字参数按语义域取值：实体与物品各自一套同义词，避免互串。 */

const test = require('node:test');
const assert = require('node:assert');

const { nameOf, ENTITY_KEYS, ITEM_KEYS } = require('../src/games/minecraft/util');

const BOTH = { name: 'Yearn4Kiss', item: 'armadillo_scute' };

test('实体域取 name，不取 item', () => {
  assert.strictEqual(nameOf(BOTH, ENTITY_KEYS), 'Yearn4Kiss');
});

test('物品域显式指定 item 时不取 name', () => {
  assert.strictEqual(nameOf(BOTH, 'item', ITEM_KEYS), 'armadillo_scute');
});

test('实体域不把物品名当玩家名', () => {
  assert.strictEqual(nameOf({ item: 'armadillo_scute' }, ENTITY_KEYS), '');
});

test('只有 name 的物品类 op 仍能取到', () => {
  assert.strictEqual(nameOf({ name: 'stone' }), 'stone');
  assert.strictEqual(nameOf({ name: 'oak_log' }, ITEM_KEYS), 'oak_log');
});
