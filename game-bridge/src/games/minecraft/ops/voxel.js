'use strict';

/** 体素快照：把 bot 周围的方块区域采样成紧凑数组，供 Python 端渲染第一人称视图。 */

const Vec3 = require('vec3');
const { requireBot } = require('../util');
const { Op } = require('../../../runtime/op');

const AIR_NAMES = new Set(['air', 'cave_air', 'void_air']);
// 未加载区块的标记 id，渲染端画成不透明未知色
const UNKNOWN_ID = 65535;

function clampInt(value, fallback, min, max) {
  const n = Math.round(Number(value));
  if (!Number.isFinite(n)) return fallback;
  return Math.min(max, Math.max(min, n));
}

class VoxelSnapshotOp extends Op {
  async execute() {
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const bot = this.ctx.bot;
    const radius = clampInt(this.args.radius, 24, 8, 48);
    const height = clampInt(this.args.height, 32, 8, 64);
    const pos = bot.entity.position;
    const sx = radius * 2;
    const sy = height;
    const sz = radius * 2;
    const ox = Math.floor(pos.x) - radius;
    const oy = Math.floor(pos.y) - Math.floor(height / 2);
    const oz = Math.floor(pos.z) - radius;

    // palette[0] 固定 air；voxels 存调色板下标，x 变化最快
    const palette = ['air'];
    const ids = new Map();
    const voxels = new Uint16Array(sx * sy * sz);
    const point = new Vec3(0, 0, 0);
    for (let y = 0; y < sy; y += 1) {
      for (let z = 0; z < sz; z += 1) {
        for (let x = 0; x < sx; x += 1) {
          point.set(ox + x, oy + y, oz + z);
          const block = bot.blockAt(point, false);
          let id;
          if (!block) {
            id = UNKNOWN_ID;
          } else if (AIR_NAMES.has(block.name)) {
            id = 0;
          } else {
            id = ids.get(block.name);
            if (id === undefined) {
              id = palette.length;
              ids.set(block.name, id);
              palette.push(block.name);
            }
          }
          voxels[x + sx * (z + sz * y)] = id;
        }
      }
    }

    const eyeHeight = Number(bot.entity.eyeHeight) || 1.62;
    const yaw = Number(bot.entity.yaw) || 0;
    const pitch = Number(bot.entity.pitch) || 0;
    // 与 mineflayer ray_trace.js getViewDirection 同式，pitch 正值为抬头
    const view = {
      x: -Math.sin(yaw) * Math.cos(pitch),
      y: Math.sin(pitch),
      z: -Math.cos(yaw) * Math.cos(pitch),
    };
    return { ok: true, data: {
      headline: `体素快照 ${sx}×${sy}×${sz}，${palette.length - 1} 种方块`,
      origin: { x: ox, y: oy, z: oz },
      size: { x: sx, y: sy, z: sz },
      palette,
      voxels: Buffer.from(voxels.buffer).toString('base64'),
      camera: {
        position: { x: pos.x, y: pos.y + eyeHeight, z: pos.z },
        view,
      },
    } };
  }
}

module.exports = { VoxelSnapshotOp };
