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

// 形状盒按 1/16 格记，与游戏模型的网格一致
function box(x1, y1, z1, x2, y2, z2) {
  return [x1 / 16, y1 / 16, z1 / 16, x2 / 16, y2 / 16, z2 / 16];
}

const FULL_BOX = box(0, 0, 0, 16, 16, 16);

// 十字薄片：草、花、庄稼、树苗这类没有碰撞盒的植物
function cross(height) {
  return [box(7, 0, 0, 9, height, 16), box(0, 0, 7, 16, height, 9)];
}

// 无碰撞体积方块的视觉近似：碰撞盒给不出模型，按方块族补一组盒子
const VISUAL_SHAPES = {
  // 液体按实际液面高度收顶，水面下是空的
  water: [box(0, 0, 0, 16, 14, 16)],
  lava: [box(0, 0, 0, 16, 14, 16)],
  waterlogged: [box(0, 0, 0, 16, 14, 16)],
  // 火把与红石火把
  torch: [box(7, 0, 7, 9, 10, 9)],
  redstone_torch: [box(7, 0, 7, 9, 10, 9)],
  wall_torch: [box(7, 3, 5, 9, 13, 11)],
  redstone_wall_torch: [box(7, 3, 5, 9, 13, 11)],
  soul_torch: [box(7, 0, 7, 9, 10, 9)],
  soul_wall_torch: [box(7, 3, 5, 9, 13, 11)],
  // 贴地薄层
  snow: [box(0, 0, 0, 16, 2, 16)],
  redstone_wire: [box(0, 0, 0, 16, 1, 16)],
  tripwire: [box(0, 0, 0, 16, 1, 16)],
  rail: [box(0, 0, 0, 16, 1, 16)],
  powered_rail: [box(0, 0, 0, 16, 1, 16)],
  detector_rail: [box(0, 0, 0, 16, 1, 16)],
  activator_rail: [box(0, 0, 0, 16, 1, 16)],
  stone_pressure_plate: [box(0, 0, 0, 16, 1, 16)],
  light_weighted_pressure_plate: [box(0, 0, 0, 16, 1, 16)],
  heavy_weighted_pressure_plate: [box(0, 0, 0, 16, 1, 16)],
  // 贴面薄层：藤蔓、发光地衣、幽匿脉络
  vine: [box(0, 0, 0, 16, 16, 1)],
  glow_lichen: [box(0, 0, 0, 16, 16, 1)],
  sculk_vein: [box(0, 0, 0, 16, 16, 1)],
  cave_vines: cross(14),
  cave_vines_plant: cross(16),
  hanging_roots: cross(12),
  // 细柱：甘蔗、海带、海草
  sugar_cane: cross(16),
  kelp: cross(16),
  kelp_plant: cross(16),
  seagrass: cross(12),
  tall_seagrass: cross(16),
  // 立牌、悬挂牌、旗帜
  oak_sign: [box(1, 0, 7, 15, 16, 9)],
  banner: [box(0, 0, 7, 16, 16, 9)],
  // 按钮
  button: [box(5, 6, 0, 11, 10, 2)],
  // 蜘蛛网
  cobweb: [box(1, 1, 1, 15, 15, 15)],
  // 不占画面的方块
  structure_void: [],
  end_portal: [],
  end_gateway: [],
};

// 名称到近似形状的后缀规则；顺序有意义，先匹配到的先用
const VISUAL_RULES = [
  [/_sapling$/, cross(12)],
  [/^mangrove_propagule$/, cross(8)],
  [/_coral$/, cross(10)],
  [/_coral_fan$/, cross(10)],
  [/_coral_wall_fan$/, [box(2, 2, 0, 14, 14, 3)]],
  [/_banner$/, VISUAL_SHAPES.banner],
  [/_sign$/, VISUAL_SHAPES.oak_sign],
  [/_wall_sign$/, [box(2, 4, 0, 14, 12, 2)]],
  [/_hanging_sign$/, [box(2, 2, 7, 14, 16, 9)]],
  [/_button$/, VISUAL_SHAPES.button],
  [/_pressure_plate$/, [box(0, 0, 0, 16, 1, 16)]],
  [/_torch$/, VISUAL_SHAPES.torch],
];

/** 无碰撞盒的方块取视觉近似；表里没有的一律按十字薄片处理。 */
function visualShapeOf(name) {
  const fixed = VISUAL_SHAPES[name];
  if (fixed) return fixed;
  for (const [pattern, shapes] of VISUAL_RULES) {
    if (pattern.test(name)) return shapes;
  }
  return cross(14);
}

/** 方块的实际形状：有碰撞盒用碰撞盒，没有就取视觉近似。 */
function shapeOf(block) {
  const shapes = block.shapes;
  if (Array.isArray(shapes) && shapes.length) return shapes;
  return visualShapeOf(block.name);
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
    // 形状集按内容去重：整格、十字薄片、各种薄层各存一份
    const shapeSets = [[]];
    const shapeKeys = new Map([['', 0]]);
    const shapeOfPalette = [0];
    const ids = new Map();
    const voxels = new Uint16Array(sx * sy * sz);
    const point = new Vec3(0, 0, 0);

    const shapeIdFor = (block) => {
      const shapes = shapeOf(block);
      const key = JSON.stringify(shapes);
      const known = shapeKeys.get(key);
      if (known !== undefined) return known;
      const id = shapeSets.length;
      shapeSets.push(shapes);
      shapeKeys.set(key, id);
      return id;
    };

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
              shapeOfPalette.push(shapeIdFor(block));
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
      // 与 palette 等长的形状集下标；shapeSets[0] 是空集，空气与未加载都用它
      shapeOf: shapeOfPalette,
      shapeSets,
      camera: {
        position: { x: pos.x, y: pos.y + eyeHeight, z: pos.z },
        view,
      },
    } };
  }
}

module.exports = { VoxelSnapshotOp, FULL_BOX };
