'use strict';

const test = require('node:test');
const assert = require('node:assert');

const { validateArgs, call } = require('../src/games/minecraft/ops');

test('坐标 op 接受上一个 op 的返回结构', () => {
  const block = { found: true, item: 'oak_log', position: { x: 1, y: 64, z: 2 }, headline: '最近的' };
  assert.equal(validateArgs('goto', { ...block, range: 2 }), null);
  assert.equal(validateArgs('dig', block), null);
  assert.equal(validateArgs('container', block), null);
  assert.equal(validateArgs('goto_block', block), null);
});

test('未声明 position 的 op 仍拒绝多余字段', () => {
  const invalid = validateArgs('attack', { name: 'zombie', position: { x: 1, y: 2, z: 3 } });
  assert.equal(invalid.code, 'bad_args');
});

test('until 传字符串当场报错', () => {
  const invalid = validateArgs('wait', { until: 'day' });
  assert.equal(invalid.code, 'bad_args');
});

test('wait 的 mode 只收 any 与 all', () => {
  const until = [{ type: 'daytime', value: true }];
  assert.equal(validateArgs('wait', { until, mode: 'time' }).code, 'bad_args');
  assert.equal(validateArgs('wait', { until, mode: 'all' }), null);
});

test('wait 没有条件当场报错', () => {
  assert.equal(validateArgs('wait', { until: [] }).code, 'bad_args');
});

test('数字参数收到非数字当场报错，数字字符串放行', () => {
  assert.equal(validateArgs('goto', { x: 'abc', y: 64, z: 0 }).code, 'bad_args');
  assert.equal(validateArgs('goto', { x: '12', y: 64, z: 0 }), null);
});

test('数字字符串同样查范围', () => {
  assert.equal(validateArgs('goto', { x: '999999999', y: 64, z: 0 }).code, 'bad_args');
  assert.equal(validateArgs('goto', { x: 1, y: '999', z: 0 }).code, 'bad_args');
});

test('任意 op 都认 timeoutMs，其他多余参数照旧拒绝', () => {
  assert.equal(validateArgs('craft', { item: 'stick', timeoutMs: 5000 }), null);
  assert.equal(validateArgs('place', { x: 1, y: 64, z: 0, block: 'dirt', timeoutMs: 5000 }), null);
  assert.equal(validateArgs('craft', { item: 'stick', bogus: 1 }).code, 'bad_args');
});

test('look_at 摊开传三个数字按 x/y/z 对齐', () => {
  assert.equal(validateArgs('look_at', { x: 822, y: 74, z: -1383 }), null);
  assert.equal(validateArgs('look_at', { x: '822', y: '74', z: '-1383' }), null);
});

test('look_at 传玩家名照旧放行', () => {
  assert.equal(validateArgs('look_at', { name: 'Yearn4Kiss' }), null);
  assert.equal(validateArgs('look_at', { position: { x: 1, y: 64, z: 2 } }), null);
});

test('look_at 坐标越界当场拒绝', () => {
  assert.equal(validateArgs('look_at', { x: 822, y: 999, z: -1383 }).code, 'bad_args');
  assert.equal(validateArgs('look_at', { x: 822, y: 74, z: 1e9 }).code, 'bad_args');
});

function furnaceCtx() {
  const position = { x: 0, y: 64, z: 0 };
  const window = {
    type: 'minecraft:furnace',
    containerItems: () => [{ name: 'charcoal', count: 2, slot: 2 }],
    withdraw: async () => {},
    close: () => {},
  };
  return {
    bot: {
      entity: { position: { x: 0, y: 64, z: 0 } },
      inventory: { items: () => [] },
      blockAt: () => ({ name: 'furnace', boundingBox: 'block', position }),
      openBlock: async () => window,
    },
    state: {},
    emit: () => {},
  };
}

test('container 能打开熔炉并列出炉里的东西', async () => {
  const result = await call(furnaceCtx(), 'container', { x: 0, y: 64, z: 0, take: 'charcoal' });
  assert.equal(result.ok, true);
  assert.equal(result.data.window, 'minecraft:furnace');
  assert.deepEqual(result.data.items, [{ name: 'charcoal', count: 2 }]);
  assert.equal(result.data.taken, 2);
});

test('container 不让往熔炉里存东西', async () => {
  const ctx = furnaceCtx();
  ctx.bot.inventory = { items: () => [{ name: 'dirt', type: 1, count: 3, slot: 0 }] };
  const result = await call(ctx, 'container', { x: 0, y: 64, z: 0, put: 'dirt' });
  assert.equal(result.ok, false);
  assert.equal(result.code, 'not_storage');
});

function stateCtx(oxygen, items) {
  const bot = {
    username: 'KoiLull',
    entity: { position: { x: 0, y: 64, z: 0 }, equipment: {} },
    health: 20,
    food: 20,
    foodSaturation: 5,
    inventory: { items: () => items || [], emptySlotCount: () => 30 },
    entities: {},
    players: {},
    time: { timeOfDay: 6000 },
    heldItem: null,
  };
  if (oxygen !== undefined) bot.oxygenLevel = oxygen;
  return { bot, state: {}, emit: () => {} };
}

test('state 没有氧气条时省掉 oxygenLevel 字段', async () => {
  const result = await call(stateCtx(), 'state', {});
  assert.equal(result.ok, true);
  assert.equal('oxygenLevel' in result.data, false);
});

test('state 有氧气条时给出 oxygenLevel', async () => {
  const result = await call(stateCtx(5), 'state', {});
  assert.equal(result.data.oxygenLevel, 5);
});

test('state 的 counts 把同名多堆聚合成一个数', async () => {
  const items = [
    { name: 'cobblestone', count: 64, slot: 10 },
    { name: 'cobblestone', count: 64, slot: 37 },
    { name: 'iron_ingot', count: 7, slot: 11 },
  ];
  const result = await call(stateCtx(undefined, items), 'state', {});
  assert.equal(result.data.counts.cobblestone, 128);
  assert.equal(result.data.counts.iron_ingot, 7);
});

