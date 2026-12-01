'use strict';

const test = require('node:test');
const assert = require('node:assert');

const { snapshotOf, compile } = require('../src/games/minecraft/wait');

function fakeBot(overrides) {
  const options = overrides || {};
  return {
    username: 'me',
    health: options.health === undefined ? 20 : options.health,
    food: options.food === undefined ? 20 : options.food,
    oxygenLevel: options.oxygen === undefined ? 20 : options.oxygen,
    time: { timeOfDay: options.daytime === false ? 14000 : 1000 },
    entity: { position: { x: 0, y: 64, z: 0, distanceTo: () => 2 }, effects: {} },
    players: options.players || {},
    entities: options.entities || {},
    inventory: { items: () => options.items || [] },
  };
}

function fakeCtx(bot) {
  return { bot, tasks: { snapshot: () => ({ op: '', state: '' }) } };
}

test('快照读出血量、饱食度与背包计数', () => {
  const ctx = fakeCtx(fakeBot({ health: 8, food: 12, items: [{ name: 'bread', count: 3 }] }));
  const snap = snapshotOf(ctx);
  assert.strictEqual(snap.health, 8);
  assert.strictEqual(snap.food, 12);
  assert.strictEqual(snap.inventory.bread, 3);
});

test('枚举条件 health.min', () => {
  const ctx = fakeCtx(fakeBot({ health: 18 }));
  const snap = snapshotOf(ctx);
  const cond = compile({ type: 'health', min: 16 });
  assert.strictEqual(cond.ok, true);
  assert.strictEqual(cond.check(snap), true);
  assert.strictEqual(cond.check(snapshotOf(fakeCtx(fakeBot({ health: 8 })))), false);
});

test('枚举条件 item 要求持有数量', () => {
  const cond = compile({ type: 'item', name: 'bread', count: 2 });
  assert.strictEqual(cond.check(snapshotOf(
    fakeCtx(fakeBot({ items: [{ name: 'bread', count: 1 }] })))), false);
  assert.strictEqual(cond.check(snapshotOf(
    fakeCtx(fakeBot({ items: [{ name: 'bread', count: 2 }] })))), true);
});

test('枚举条件 drop 在距离内才算', () => {
  const dropAt = (distance) => ({
    position: { x: 0, y: 64, z: 0 },
    getDroppedItem: () => ({ name: 'bread', count: 1 }),
  });
  const bot = fakeBot();
  bot.entity.position.distanceTo = (position) => (position.distance === undefined
    ? 2 : position.distance);
  // 两个掉落物：一个 3 格，一个 9 格；距离由实体的 distance 字段决定
  bot.entities = {
    near: { position: { x: 1, y: 64, z: 0, distance: 3 }, getDroppedItem: () => ({ name: 'bread', count: 1 }) },
    far: { position: { x: 2, y: 64, z: 0, distance: 9 }, getDroppedItem: () => ({ name: 'bread', count: 1 }) },
  };
  const snap = snapshotOf(fakeCtx(bot));
  assert.strictEqual(snap.drops.length, 2);
  assert.strictEqual(compile({ type: 'drop', name: 'bread', maxDistance: 6 }).check(snap), true);
  assert.strictEqual(compile({ type: 'drop', maxDistance: 1 }).check(snap), false);
  assert.strictEqual(compile({ type: 'drop', name: 'apple' }).check(snap), false);
});

test('枚举条件 daytime 按布尔比较', () => {
  const night = snapshotOf(fakeCtx(fakeBot({ daytime: false })));
  assert.strictEqual(compile({ type: 'daytime', value: false }).check(night), true);
  assert.strictEqual(compile({ type: 'daytime', value: true }).check(night), false);
});

test('表达式按 path/op/value 比较', () => {
  const snap = snapshotOf(fakeCtx(fakeBot({ health: 18 })));
  const cond = compile({ path: 'health', op: 'gte', value: 16 });
  assert.strictEqual(cond.check(snap), true);
  assert.strictEqual(compile({ path: 'health', op: 'lt', value: 10 }).check(snap), false);
});

test('表达式能读背包与玩家距离', () => {
  const bot = fakeBot({ items: [{ name: 'bread', count: 5 }] });
  bot.players = { KoiLull: { entity: { position: { x: 1, y: 64, z: 0 } } } };
  const snap = snapshotOf(fakeCtx(bot));
  assert.strictEqual(compile({ path: 'inventory.bread', op: 'gte', value: 3 }).check(snap), true);
  assert.strictEqual(
    compile({ path: 'players.KoiLull.distance', op: 'lte', value: 5 }).check(snap), true);
});

test('未知条件类型与未知路径都报错', () => {
  assert.match(compile({ type: 'nope' }).reason, /条件类型不认识/);
  assert.match(compile({ path: 'mana', op: 'gte', value: 1 }).reason, /路径不认识/);
  assert.match(compile({ path: 'health', op: 'like', value: 1 }).reason, /比较符不认识/);
});

test('缺必需参数的条件当场报错', () => {
  assert.match(compile({ type: 'item' }).reason, /少了 name/);
  assert.match(compile({ type: 'player' }).reason, /少了 name/);
});
