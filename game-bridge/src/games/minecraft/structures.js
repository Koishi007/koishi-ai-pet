'use strict';

/** op 入参的数据结构：多种写法归一成 ops 内部用的表示。 */

const { Vec3 } = require('vec3');

const POINT_HINT = '坐标不完整：写 {x, y, z}、{position:{x,y,z}}，'
  + '或直接把上一个 op 的 position / 实体传进来';

/** 收进来的值转成数字；数组按位置取，对象按键取。 */
function numeric(value, key, index) {
  const raw = Array.isArray(value) ? value[index] : (value || {})[key];
  return Number(raw);
}

/** 坐标：`point(x, y, z)` 三个数，或 `{x,y,z}`、`{position:{x,y,z}}`、`[x,y,z]`、Vec3 与带 position 的实体。 */
function point(source, y, z) {
  const p = typeof source === 'number' ? { x: source, y, z }
    : (Array.isArray(source) ? { x: source[0], y: source[1], z: source[2] }
      : ((source && source.position) || source || {}));
  const out = new Vec3(Number(p.x), Number(p.y), Number(p.z));
  if (!Number.isFinite(out.x) || !Number.isFinite(out.y) || !Number.isFinite(out.z)) {
    throw new Error(POINT_HINT);
  }
  return out;
}

/** 某一角的坐标：角键 `x1`、`x2` 这类缺了就取同轴的 `x`。 */
function corner(area, n) {
  return new Vec3(
    Number(area[`x${n}`] !== undefined ? area[`x${n}`] : area.x),
    Number(area[`y${n}`] !== undefined ? area[`y${n}`] : area.y),
    Number(area[`z${n}`] !== undefined ? area[`z${n}`] : area.z),
  );
}

/** 长方体：`args.area` 写六个角坐标 `{x1,y1,z1,x2,y2,z2}`，或把六个键平铺在 `args` 上；缺的角键取同轴 `x`、`y`、`z`，两角无序，返回正包围盒 `{low, high}`。 */
function box(args) {
  const src = args || {};
  const area = src.area !== undefined ? src.area : src;
  if (!area || typeof area !== 'object' || Array.isArray(area)) {
    throw new Error(`area 要写六个角坐标 {x1,y1,z1,x2,y2,z2}，收到 ${JSON.stringify(area)}`);
  }
  const from = corner(area, 1);
  const to = corner(area, 2);
  if (![from, to].every((v) => Number.isFinite(v.x) && Number.isFinite(v.y) && Number.isFinite(v.z))) {
    throw new Error(`area 要写六个角坐标 {x1,y1,z1,x2,y2,z2}，收到 ${JSON.stringify(area)}`);
  }
  return {
    low: new Vec3(Math.min(from.x, to.x), Math.min(from.y, to.y), Math.min(from.z, to.z)),
    high: new Vec3(Math.max(from.x, to.x), Math.max(from.y, to.y), Math.max(from.z, to.z)),
  };
}

/** 平面区域：`{x1,z1,x2,z2}` 只给 x 与 z；两角无序，返回 `{low:{x,z}, high:{x,z}}`。 */
function plane(area) {
  const src = area && typeof area === 'object' && !Array.isArray(area) ? area : {};
  const values = ['x1', 'z1', 'x2', 'z2'].map((key) => Math.round(Number(src[key])));
  if (values.some((value) => !Number.isFinite(value))) {
    throw new Error(`area 只认 x1、z1、x2、z2 四个数，收到 ${JSON.stringify(area)}`);
  }
  const [x1, z1, x2, z2] = values;
  return {
    low: { x: Math.min(x1, x2), z: Math.min(z1, z2) },
    high: { x: Math.max(x1, x2), z: Math.max(z1, z2) },
  };
}

/** 坐标列表：每项写法同 `point`；有残缺条目就报出是哪一个。 */
function points(value) {
  if (value === undefined || value === null) return [];
  if (!Array.isArray(value)) throw new Error('坐标列表要用数组，每项写 {x,y,z} 三个数');
  return value.map((one) => {
    try {
      const p = point(one);
      return new Vec3(Math.floor(p.x), Math.floor(p.y), Math.floor(p.z));
    } catch (error) {
      throw new Error(`坐标列表里有不完整的条目：${JSON.stringify(one)}`);
    }
  });
}

/** 各轴半径：数组 `[rx,ry,rz]` 或 `{x,y,z}`；负数与小数归到非负整数，缺省 8×4×8。 */
function radii(value, fallback = [8, 4, 8]) {
  const read = (key, index) => {
    const n = Math.round(numeric(value, key, index));
    return Number.isFinite(n) ? Math.max(0, n) : fallback[index];
  };
  return [read('x', 0), read('y', 1), read('z', 2)];
}

/** 层号清单：收数字或数组，只保留 `low` 到 `high` 之间的层，去重后升序。 */
function levels(value, low, high) {
  const raw = Array.isArray(value) ? value : [value];
  const out = [];
  for (const one of raw) {
    if (one === undefined || one === null) continue;
    const n = Math.round(Number(one));
    if (!Number.isFinite(n) || n < low || n > high || out.includes(n)) continue;
    out.push(n);
  }
  return out.sort((left, right) => left - right);
}

/** 方块名清单：收数组，也收逗号或空格分隔的一串。 */
function blockNames(value) {
  if (Array.isArray(value)) {
    return value.map((one) => String(one).trim()).filter(Boolean);
  }
  if (typeof value === 'string') {
    return value.split(/[,，\s]+/).map((one) => one.trim()).filter(Boolean);
  }
  return [];
}

module.exports = { point, box, plane, points, radii, levels, blockNames };
