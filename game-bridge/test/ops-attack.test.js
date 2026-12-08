'use strict';

const test = require('node:test');
const assert = require('node:assert');
const Vec3 = require('vec3');

const { call } = require('../src/games/minecraft/ops');

function makeBot(entities, overrides) {
  const bot = {
    entity: { position: new Vec3(0, 64, 0) },
    entities: Object.fromEntries(entities.map((entity) => [entity.id, entity])),
    inventory: { items: () => [] },
    players: {},
    pathfinder: { setGoal() {}, stop() {} },
    lookAt: async () => {},
    attack: async () => {},
    setControlState: () => {},
    blockAt: () => ({ name: 'air', boundingBox: 'empty' }),
    ...overrides,
  };
  bot.equip = async (item) => { bot.equipped = item.name; };
  return bot;
}

function withWeapons(names) {
  const bot = makeBot([]);
  bot.inventory = { items: () => names.map((name) => ({ name, type: 1, count: 1 })) };
  return bot;
}

function makeCtx(bot) {
  return { bot, state: {}, emit: () => {} };
}

test('attack 拒绝打 warden', async () => {
  const bot = makeBot([{ id: 3, name: 'warden', position: new Vec3(3, 64, 0), isValid: true }]);
  const result = await call(makeCtx(bot), 'attack', { name: 'warden' });
  assert.equal(result.ok, false);
  assert.match(result.reason, /warden/);
});

test('苦力怕点燃后停手退开', async () => {
  const creeper = {
    id: 4, name: 'creeper', position: new Vec3(2, 64, 0), isValid: true,
    metadata: { 0: true },
  };
  const bot = makeBot([creeper], {
    registry: { entitiesByName: { creeper: { metadataKeys: ['is_ignited'] } } },
  });
  const result = await call(makeCtx(bot), 'attack', { name: 'creeper' });
  assert.equal(result.ok, true);
  assert.equal(result.data.retreated, true);
  assert.equal(result.data.hits, 0);
});

test('attack 换剑，即使背包里有更高级的斧', async () => {
  const bot = withWeapons(['diamond_axe', 'iron_sword']);
  await call(makeCtx(bot), 'attack', { name: 'zombie' });
  assert.equal(bot.equipped, 'iron_sword');
});

test('attack 同类里挑材质最高的，金排在石后面', async () => {
  const bot = withWeapons(['stone_sword', 'golden_sword']);
  await call(makeCtx(bot), 'attack', { name: 'zombie' });
  assert.equal(bot.equipped, 'stone_sword');
});

test('attack 没有剑时用斧', async () => {
  const bot = withWeapons(['iron_pickaxe', 'stone_axe']);
  await call(makeCtx(bot), 'attack', { name: 'zombie' });
  assert.equal(bot.equipped, 'stone_axe');
});

test('attack 不传 name 时没有敌对生物就返回空结果', async () => {
  const bot = makeBot([{ id: 9, name: 'cow', position: new Vec3(2, 64, 0), isValid: true }]);
  const result = await call(makeCtx(bot), 'attack', {});

  assert.equal(result.ok, true);
  assert.equal(result.data.hits, 0);
});

test('attack 挨打后转火攻击者', async () => {
  const zombie = { id: 1, name: 'zombie', position: new Vec3(1, 64, 0), isValid: true };
  const skeleton = { id: 2, name: 'skeleton', position: new Vec3(2, 64, 0), isValid: true };
  const hit = [];
  const bot = makeBot([zombie, skeleton], {
    attack: async (entity) => { hit.push(entity.name); },
  });
  const ctx = makeCtx(bot);
  ctx.lastHurt = { name: 'skeleton', entity: skeleton, at: Date.now() };

  const result = await call(ctx, 'attack', { name: 'zombie' }, { timeoutMs: 50 });

  assert.equal(result.ok, true);
  assert.equal(result.data.target, 'skeleton');
  assert.ok(hit.includes('skeleton'));
});