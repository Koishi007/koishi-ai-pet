'use strict';

const test = require('node:test');
const assert = require('node:assert');
const Vec3 = require('vec3');

const { VoxelSnapshotOp } = require('../src/games/minecraft/ops/voxel');
const { OPS, catalog } = require('../src/games/minecraft/ops');

/** 假 bot：y<64 是石头，(2,64,-12) 未加载，其余空气。 */
function stubCtx(overrides) {
  const entity = {
    position: new Vec3(10.5, 64, -3.2),
    yaw: 0, pitch: 0, eyeHeight: 1.62,
    ...(overrides || {}),
  };
  return {
    bot: {
      entity,
      blockAt(point) {
        if (point.y < 64) return { name: 'stone' };
        if (point.y === 64 && point.x === 2 && point.z === -12) return null;
        return { name: 'air' };
      },
    },
  };
}

async function snapshot(args, overrides) {
  const op = new VoxelSnapshotOp('voxel_snapshot', stubCtx(overrides), args || {}, {});
  await op.run();
  assert.strictEqual(op.status, 'done', op.error);
  return op.data;
}

test('调色板去重，空气为 0，未加载为 65535', async () => {
  const data = await snapshot({ radius: 8, height: 8 });
  assert.deepStrictEqual(data.origin, { x: 2, y: 60, z: -12 });
  assert.deepStrictEqual(data.size, { x: 16, y: 8, z: 16 });
  assert.deepStrictEqual(data.palette, ['air', 'stone']);

  const buf = Buffer.from(data.voxels, 'base64');
  assert.strictEqual(buf.length, 16 * 8 * 16 * 2);
  const at = (x, y, z) => buf.readUInt16LE((x + 16 * (z + 16 * y)) * 2);
  assert.strictEqual(at(0, 0, 0), 1);
  assert.strictEqual(at(0, 4, 0), 65535);
  assert.strictEqual(at(1, 4, 0), 0);
  assert.strictEqual(at(15, 7, 15), 0);
});

test('相机在眼高，视角与 mineflayer 公式一致', async () => {
  const data = await snapshot({ radius: 8, height: 8 });
  assert.strictEqual(data.camera.position.y, 65.62);
  assert.ok(Math.abs(data.camera.view.z + 1) < 1e-9);

  const turned = await snapshot({ radius: 8, height: 8 }, { yaw: Math.PI / 2 });
  assert.ok(Math.abs(turned.camera.view.x + 1) < 1e-9);

  const up = await snapshot({ radius: 8, height: 8 }, { pitch: Math.PI / 4 });
  assert.ok(Math.abs(up.camera.view.y - Math.sin(Math.PI / 4)) < 1e-9);
});

test('采样范围夹在上下限内', async () => {
  const data = await snapshot({ radius: 999, height: 999 });
  assert.strictEqual(data.size.x, 96);
  assert.strictEqual(data.size.y, 64);
});

test('未连上服务器报 not_connected', async () => {
  const op = new VoxelSnapshotOp('voxel_snapshot', {}, {}, {});
  await op.run();
  assert.strictEqual(op.toResult().code, 'not_connected');
});

test('voxel_snapshot 不可从脚本调，目录仍全量', () => {
  assert.strictEqual(OPS.voxel_snapshot.async, false);
  assert.strictEqual(OPS.voxel_snapshot.scriptable, false);
  const entry = catalog().find((op) => op.name === 'voxel_snapshot');
  assert.strictEqual(entry.scriptable, false);
  assert.strictEqual(catalog().length, Object.keys(OPS).length);
});
