'use strict';

const test = require('node:test');
const assert = require('node:assert');
const Vec3 = require('vec3');

const { call } = require('../src/games/minecraft/ops');

/** 按坐标表返回方块；null 表示未加载，表里没有的当空气。 */
function scanBot(table) {
  const known = new Map(Object.entries(table));
  return {
    entity: { position: new Vec3(0.5, 64.5, 0.5) },
    registry: { blocksByName: { cobblestone: {}, acacia_stairs: {}, stone: {} } },
    blockAt: (position) => {
      const key = `${position.x},${position.y},${position.z}`;
      if (known.has(key)) {
        const name = known.get(key);
        return name === null ? null : { position, name };
      }
      return { position, name: 'air' };
    },
  };
}

function ctxOf(bot) {
  return { bot, state: {}, emit: () => {} };
}

const BOX = { x1: 0, y1: 0, z1: 0, x2: 3, y2: 0, z2: 0 };

test('scan_area 把缺口与别的方块分开报，未加载的格不算缺口', async () => {
  const bot = scanBot({
    '0,0,0': 'cobblestone',
    '1,0,0': 'acacia_stairs',
    '2,0,0': null,
  });
  const result = await call(ctxOf(bot), 'scan_area',
    { ...BOX, mode: 'expect', block: 'cobblestone' });

  assert.equal(result.ok, true);
  assert.equal(result.data.present, 1);
  // 坐标一律给 {x,y,z}：模型可以直接展开成 bot.place({...missing[0], block})
  assert.deepEqual(result.data.missing, [{ x: 3, y: 0, z: 0 }]);
  assert.deepEqual(result.data.extra,
    [{ position: { x: 1, y: 0, z: 0 }, name: 'acacia_stairs' }]);
  assert.equal(result.data.unloaded, 1);
  assert.equal(result.data.complete, false);
});

test('scan_area 把洞穴空气按空位算，列进缺口', async () => {
  const bot = scanBot({ '0,0,0': 'cave_air' });
  const result = await call(ctxOf(bot), 'scan_area',
    { ...BOX, mode: 'expect', block: 'cobblestone' });

  assert.equal(result.data.air, 4);
  assert.deepEqual(result.data.missing,
    [{ x: 0, y: 0, z: 0 }, { x: 1, y: 0, z: 0 },
     { x: 2, y: 0, z: 0 }, { x: 3, y: 0, z: 0 }]);
});

test('scan_area 体积超上限时三种模式都给出可照抄的切法', async () => {
  const box = { x1: 0, y1: 0, z1: 0, x2: 40, y2: 40, z2: 40 };

  for (const mode of ['summary', 'sparse', 'expect']) {
    const result = await call(ctxOf(scanBot({})), 'scan_area',
      { ...box, mode, block: 'cobblestone' });

    assert.equal(result.ok, false);
    assert.equal(result.code, 'volume_exceeded');
    assert.match(result.reason, /41×41×41 = 68921/);

    // 提示里那段调用必须真的能跑，模型照抄就能续扫
    const suggested = result.reason.match(
      /scan_area\(\{x1:(-?\d+),y1:(-?\d+),z1:(-?\d+),x2:(-?\d+),y2:(-?\d+),z2:(-?\d+)\}\)/);
    assert.ok(suggested, `${mode} 的提示里没有可照抄的调用`);
    const [, x1, y1, z1, x2, y2, z2] = suggested.map(Number);
    const volume = (x2 - x1 + 1) * (y2 - y1 + 1) * (z2 - z1 + 1);
    assert.ok(volume <= 32768, `${mode} 的第一段有 ${volume} 格，仍超上限`);

    const again = await call(ctxOf(scanBot({})), 'scan_area',
      { x1, y1, z1, x2, y2, z2, mode, block: 'cobblestone' });
    assert.equal(again.ok, true, `${mode} 照抄提示的调用没跑通`);
  }
});

test('scan_area 范围大到单轴切不开时提示收小范围', async () => {
  const result = await call(ctxOf(scanBot({})), 'scan_area',
    { x1: 0, y1: 0, z1: 0, x2: 199, y2: 199, z2: 199, mode: 'summary' });

  assert.equal(result.ok, false);
  assert.equal(result.code, 'volume_exceeded');
  assert.match(result.reason, /32×32×32/);
});

test('scan_area 的 expect 缺 block 时拒绝', async () => {
  const result = await call(ctxOf(scanBot({})), 'scan_area', { ...BOX, mode: 'expect' });

  assert.equal(result.ok, false);
  assert.equal(result.code, 'bad_args');
});

test('scan_area 带 block_names 时统计只算这些名字', async () => {
  const bot = scanBot({ '0,0,0': 'cobblestone', '1,0,0': 'stone' });
  const result = await call(ctxOf(bot), 'scan_area',
    { ...BOX, mode: 'summary', block_names: ['stone'] });

  assert.deepEqual(result.data.block_types, { stone: 1 });
});

test('scan_area 的 layout 按层给字符行与图例', async () => {
  const bot = scanBot({
    '0,0,0': 'cobblestone',
    '1,0,0': 'cobblestone',
    '0,1,0': 'acacia_stairs',
  });
  const result = await call(ctxOf(bot), 'scan_area', {
    x1: 0, y1: 0, z1: 0, x2: 1, y2: 1, z2: 0,
    mode: 'sparse', layout: { axis: 'y', at: [0, 1] },
  });

  assert.equal(result.ok, true);
  assert.deepEqual(result.data.layout.at, [0, 1]);
  assert.deepEqual(result.data.layout.rows, ['y=0 z=0 x0..1: CC', 'y=1 z=0 x0..1: A.']);
  assert.equal(result.data.layout.legend.C, 'cobblestone');
  assert.equal(result.data.layout.legend['.'], 'air');
});

test('scan_area 的 expect 用 block_names 一次核对多种材料', async () => {
  const bot = scanBot({
    '0,0,0': 'cobblestone',
    '1,0,0': 'acacia_stairs',
    '2,0,0': 'stone',
  });
  const result = await call(ctxOf(bot), 'scan_area',
    { ...BOX, mode: 'expect', block_names: ['cobblestone', 'acacia_stairs'] });

  assert.equal(result.ok, true);
  assert.equal(result.data.present, 2);
  assert.deepEqual(result.data.counts, { cobblestone: 1, acacia_stairs: 1 });
  assert.deepEqual(result.data.missing, [{ x: 3, y: 0, z: 0 }]);
  assert.deepEqual(result.data.extra,
    [{ position: { x: 2, y: 0, z: 0 }, name: 'stone' }]);
});