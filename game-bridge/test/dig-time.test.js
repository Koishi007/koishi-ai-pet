'use strict';

const test = require('node:test');
const assert = require('node:assert');

const mcData = require('minecraft-data');
const prismarineBlock = require('prismarine-block');

const { digTime, toolMultiplier } = require('../src/games/minecraft/dig_time');

/** 某个版本的石头方块与数据表。 */
function stoneOf(version) {
  const data = mcData(version);
  const Block = prismarineBlock(version);
  const block = Block.fromStateId(data.blocksByName.stone.defaultState, 0);
  return { data, block };
}

test('现代与旧版数据算出的时长与内置实现一致', () => {
  for (const version of ['1.21.1', '1.16.5']) {
    const { data, block } = stoneOf(version);
    const pick = data.itemsByName.wooden_pickaxe.id;
    const builtin = block.digTime(pick, false, false, false, [], {});
    const ours = digTime(data, { type: pick, enchants: [] }, block, {});
    assert.strictEqual(ours, builtin, `${version} 的石头`);
  }
});

test('模组方块用描述符就能算，不依赖 prismarine 的方块对象', () => {
  const data = mcData('1.21.1');
  const pickaxes = new Set(['wooden_pickaxe', 'stone_pickaxe', 'iron_pickaxe',
    'golden_pickaxe', 'diamond_pickaxe', 'netherite_pickaxe']
    .map((name) => data.itemsByName[name].id));
  const modBlock = {
    hardness: 5,
    material: 'mineable/pickaxe',
    harvestTools: Object.fromEntries([...pickaxes].map((id) => [id, true])),
    canHarvest: (type) => pickaxes.has(type),
  };

  const pick = data.itemsByName.iron_pickaxe.id;
  const withTool = digTime(data, { type: pick, enchants: [] }, modBlock, {});
  const bare = digTime(data, null, modBlock, {});

  assert.ok(Number.isFinite(withTool) && withTool > 0);
  assert.ok(bare > withTool);
  assert.strictEqual(toolMultiplier(data, { type: pick }, modBlock), 6);
});

test('创造模式不耗时，挖不动的方块是 Infinity', () => {
  const { data, block } = stoneOf('1.21.1');
  const pick = { type: data.itemsByName.wooden_pickaxe.id, enchants: [] };
  assert.strictEqual(digTime(data, pick, block, { creative: true }), 0);
  assert.strictEqual(digTime(data, pick, { ...block, hardness: -1 }, {}), Infinity);
});

test('水下、水下速掘与挖掘疲劳各按原版的倍数走', () => {
  const { data, block } = stoneOf('1.21.1');
  const pick = { type: data.itemsByName.wooden_pickaxe.id, enchants: [] };
  const base = digTime(data, pick, block, {});

  const underwater = digTime(data, pick, block, { inWater: true });
  assert.ok(underwater > base * 4);

  const affinity = { ...pick, enchants: [{ name: 'aqua_affinity', lvl: 1 }] };
  assert.strictEqual(digTime(data, affinity, block, { inWater: true }), base);

  const fatigueId = data.effectsByName.MiningFatigue.id;
  const fatigued = digTime(data, pick, block, { effects: { [fatigueId]: { amplifier: 1 } } });
  assert.ok(fatigued > base * 5);
});