'use strict';

const test = require('node:test');
const assert = require('node:assert');
const Vec3 = require('vec3');

const { envSnapshot } = require('../src/games/minecraft/snapshot');

function makeBot(overrides) {
  const entity = {
    position: new Vec3(0, 64, 0),
    velocity: new Vec3(0, 0, 0),
    yaw: 0,
    pitch: 0,
    onGround: true,
    isInWater: false,
    isInLava: false,
    isValid: true,
    equipment: {},
  };
  const blockAt = (position) => {
    const point = position.floored();
    return point.y <= 63
      ? { name: 'stone', position: point.clone(), boundingBox: 'block' }
      : { name: 'air', position: point.clone(), boundingBox: 'empty' };
  };
  const bot = {
    entity,
    health: 20,
    food: 20,
    foodSaturation: 5,
    oxygenLevel: 300,
    experience: { level: 3, points: 10 },
    game: { dimension: 'overworld', gameMode: 'survival', difficulty: 'normal' },
    time: { age: 1200, timeOfDay: 6000 },
    isRaining: false,
    thunderState: 0,
    entities: { 1: entity },
    inventory: {
      items: () => [
        { name: 'iron_pickaxe', count: 1, slot: 36 },
        { name: 'apple', count: 3, slot: 37 },
      ],
      slots: { 36: {}, 37: {} },
    },
    heldItem: { name: 'iron_pickaxe', count: 1 },
    blockAt,
    findBlocks: () => [],
    canDigBlock: () => true,
    blockAtCursor: () => ({ name: 'chest', position: new Vec3(2, 64, 0) }),
    entityAtCursor: () => null,
    currentWindow: null,
    pathfinder: { goal: null, path: [] },
    canSeeEntity: () => true,
    username: 'pet',
  };
  return Object.assign(bot, overrides || {});
}

const ctx = {};

test('标准快照给出八块结构', () => {
  const snap = envSnapshot(makeBot(), ctx, 'standard');

  assert.strictEqual(snap.meta.mode, 'standard');
  assert.strictEqual(snap.meta.dimension, 'overworld');
  assert.strictEqual(snap.agent.position.y, 64);
  assert.strictEqual(snap.agent.ground_distance, 0);
  assert.strictEqual(snap.agent.movement_state, 'idle');
  assert.strictEqual(snap.world.time.isDay, true);
  assert.strictEqual(snap.entities.length, 0);
  assert.strictEqual(snap.blocks.local.cells.length, 289);
  assert.strictEqual(snap.blocks.local.rows.length, 17);
  assert.strictEqual(snap.blocks.local.cells[144].glyph, '@');
  assert.strictEqual(snap.blocks.local.cells[145].glyph, '.');
  assert.strictEqual(snap.blocks.local.cells[145].walkable, true);
  assert.strictEqual(snap.inventory.has_pickaxe, true);
  assert.strictEqual(snap.inventory.has_food, true);
  assert.strictEqual(snap.interaction.looking_at.name, 'chest');
  assert.strictEqual(snap.interaction.can_dig, true);
  assert.deepStrictEqual(snap.hazards.hazards, []);
  assert.strictEqual(snap.hazards.safe_to_move, true);
});

test('lite 模式不带方块、背包与交互', () => {
  const snap = envSnapshot(makeBot(), ctx, 'lite');
  assert.strictEqual(snap.meta.mode, 'lite');
  assert.strictEqual(snap.blocks, undefined);
  assert.strictEqual(snap.inventory, undefined);
  assert.strictEqual(snap.interaction, undefined);
});

test('未进世界时返回不可用快照', () => {
  const snap = envSnapshot({ entity: null }, ctx, 'standard');
  assert.strictEqual(snap.meta.completeness, 'unavailable');
  assert.strictEqual(snap.agent, null);
});

test('敌对生物与低血量进风险列表', () => {
  const bot = makeBot({
    health: 6,
    entities: {
      1: botEntity(),
      2: {
        id: 2, name: 'creeper', type: 'mob', position: new Vec3(3, 64, 0),
        velocity: new Vec3(0, 0, 0), isValid: true,
      },
    },
  });
  const snap = envSnapshot(bot, ctx, 'standard');
  const types = snap.hazards.hazards.map((item) => item.type);
  assert.ok(types.includes('hostile_nearby'));
  assert.ok(types.includes('low_health'));
  assert.strictEqual(snap.hazards.safe_to_move, false);
});

test('气泡降到 6 且在水里才报溺水风险', () => {
  const bot = makeBot({ oxygenLevel: 6 });
  bot.entity.isInWater = true;
  const snap = envSnapshot(bot, ctx, 'standard');
  const types = snap.hazards.hazards.map((item) => item.type);
  assert.ok(types.includes('drowning'));
});

test('气泡还有 7 时不报溺水风险', () => {
  const bot = makeBot({ oxygenLevel: 7 });
  bot.entity.isInWater = true;
  const snap = envSnapshot(bot, ctx, 'standard');
  const types = snap.hazards.hazards.map((item) => item.type);
  assert.equal(types.includes('drowning'), false);
});

test('空槽只数主背包，合成格与护甲不算空位', () => {
  const slots = new Array(46).fill(null);
  for (let slot = 9; slot < 45; slot += 1) slots[slot] = { name: 'dirt', count: 64, slot };
  slots[0] = { name: 'crafting_table', count: 1, slot: 0 };
  slots[5] = { name: 'iron_helmet', count: 1, slot: 5 };
  slots[45] = { name: 'torch', count: 1, slot: 45 };
  const bot = makeBot({
    inventory: {
      items: () => slots.slice(9, 45),
      slots,
      emptySlotCount: () => slots.slice(9, 45).filter((item) => !item).length,
    },
  });

  const snap = envSnapshot(bot, ctx, 'standard');
  assert.strictEqual(snap.inventory.total_empty_slots, 0);
  assert.strictEqual(snap.inventory.full, true);
});

test('护甲、手持与逐堆物品各给各的剩余耐久', () => {
  const slots = new Array(46).fill(null);
  slots[5] = { name: 'iron_helmet', count: 1, slot: 5, maxDurability: 363, durabilityUsed: 100 };
  slots[36] = { name: 'iron_pickaxe', count: 1, slot: 36, maxDurability: 250, durabilityUsed: 200 };
  slots[37] = { name: 'iron_pickaxe', count: 1, slot: 37, maxDurability: 250, durabilityUsed: 40 };
  slots[38] = { name: 'dirt', count: 3, slot: 38 };
  slots[39] = { name: 'diamond_sword', count: 1, slot: 39, maxDurability: 1561, durabilityUsed: 0 };
  const bot = makeBot({
    inventory: { items: () => [slots[36], slots[37], slots[38], slots[39]], slots },
    heldItem: slots[36],
  });

  const snap = envSnapshot(bot, ctx, 'standard');
  assert.deepStrictEqual(snap.inventory.armor.head,
    { name: 'iron_helmet', durability: { left: 263, max: 363 } });
  assert.strictEqual(snap.inventory.armor.torso, null);
  assert.deepStrictEqual(snap.inventory.held_item.durability, { left: 50, max: 250 });

  const pickaxe = snap.inventory.items.find((row) => row.name === 'iron_pickaxe');
  assert.deepStrictEqual(pickaxe.durability.map((row) => row.left), [50, 210]);
  const dirt = snap.inventory.items.find((row) => row.name === 'dirt');
  assert.deepStrictEqual(dirt.durability, []);
  const sword = snap.inventory.items.find((row) => row.name === 'diamond_sword');
  assert.deepStrictEqual(sword.durability, [{ slot: 39, left: 1561, max: 1561 }]);
});

function botEntity() {
  return {
    id: 1, position: new Vec3(0, 64, 0), velocity: new Vec3(0, 0, 0),
    yaw: 0, pitch: 0, onGround: true, isValid: true, isInWater: false, isInLava: false,
    equipment: {},
  };
}