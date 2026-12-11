'use strict';

/** 查询类 op，生命周期由基类管理。 */

const { Vec3 } = require('vec3');
const { requireBot, unknownBlock, nameOf, vecOf, findPlayerEntity,
  notFoundResult, TREE_BLOCK, treeLike, ENTITY_KEYS } = require('../util');
const { point, box, radii, levels, blockNames } = require('../structures');
const perception = require('../perception');
const recipes = require('../recipes');
const { checkCommand, looksFailed } = require('../commands');
const { waitReplies, pause, placeReport } = require('../primitives');
const { abortRunning } = require('../running');
const { liquidOf, isSource, liquidLevel } = require('./fluids');
const { Op } = require('../../../runtime/op');

// 服务器单行聊天上限 256 字符，超出部分被截掉
const CHAT_LIMIT = 256;
// 切段发送的间隔，毫秒
const CHAT_GAP_MS = 300;

// 一次最多查几格，与 find_blocks 的 count 上限一致
const MAX_INSPECT = 32;

// 矿脉最多返回的格数与默认的跟脉范围
const MAX_VEIN = 200;
const VEIN_DEFAULT_RADIUS = 16;
const VEIN_DEFAULT_COUNT = 64;
const EMPTY_BLOCKS = new Set(['air', 'cave_air', 'void_air']);

/** 按上限切段，优先在句读处断开，切不动就硬切。 */
function splitChat(text) {
  const value = String(text || '');
  if (value.length <= CHAT_LIMIT) return [value];
  const parts = [];
  let rest = value;
  while (rest.length > CHAT_LIMIT) {
    const window = rest.slice(0, CHAT_LIMIT);
    const cut = Math.max(window.lastIndexOf('。'), window.lastIndexOf('！'),
      window.lastIndexOf('？'), window.lastIndexOf('\n'), window.lastIndexOf('，'));
    const at = cut > CHAT_LIMIT / 2 ? cut + 1 : CHAT_LIMIT;
    parts.push(rest.slice(0, at));
    rest = rest.slice(at);
  }
  if (rest) parts.push(rest);
  return parts;
}

class StateOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const bot = this.ctx.bot;
    const held = bot.heldItem || null;
    return { ok: true, data: {
      name: bot.username,
      position: vecOf(bot.entity),
      health: bot.health,
      food: bot.food,
      saturation: typeof bot.foodSaturation === 'number' ? bot.foodSaturation : null,
      // 陆地上没有氧气条，字段省略
      ...(typeof bot.oxygenLevel === 'number' ? { oxygenLevel: bot.oxygenLevel } : {}),
      experience: bot.experience
        ? { level: bot.experience.level || 0, points: bot.experience.points || 0 } : null,
      time: bot.time && typeof bot.time.timeOfDay === 'number'
        ? { timeOfDay: bot.time.timeOfDay, isDay: bot.time.timeOfDay < 13000 } : null,
      inventory: perception.snapshotInventory(bot),
      counts: perception.inventoryCounts(bot),
      empty_slots: bot.inventory && typeof bot.inventory.emptySlotCount === 'function'
        ? bot.inventory.emptySlotCount() : null,
      held_item: held ? { name: held.name, count: held.count,
        durability: perception.itemDurability(held) } : null,
      armor: perception.armorState(bot),
      vehicle: bot.vehicle
        ? { name: bot.vehicle.name || '', position: vecOf(bot.vehicle) }
        : null,
      entities: perception.nearbyEntities(bot),
      players_online: perception.onlinePlayers(bot),
    } };
  }
}

class PlayersOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const names = Object.keys(this.ctx.bot.players || {});
    return { ok: true, data: {
      headline: `在线 ${names.length} 人：${names.join('、')}`,
      count: names.length,
      players: names,
    } };
  }
}

class LookOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    await this.ctx.bot.look(Number(this.args.yaw) || 0, Number(this.args.pitch) || 0, true);
    return { ok: true, data: { headline: '已转向' } };
  }
}

/** 转头看向玩家或生物头部，或某个坐标点。 */
class LookAtOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const bot = this.ctx.bot;
    const args = this.args || {};
    const wanted = nameOf(args, ENTITY_KEYS);
    if (wanted) {
      const lower = wanted.toLowerCase();
      const target = findPlayerEntity(bot, wanted)
        || Object.values(bot.entities).find(
          (entity) => entity !== bot.entity && String(entity.name || '').toLowerCase() === lower,
        );
      if (!target || !target.position) {
        return { ok: false, code: 'no_target', reason: `附近找不到 ${wanted}` };
      }
      await bot.lookAt(target.position.offset(0, target.height || 1.6, 0), true);
      return { ok: true, data: { headline: `转头看向 ${wanted}` } };
    }
    const missed = notFoundResult(args);
    if (missed) return missed;
    const target = point(args);
    await bot.lookAt(target, true);
    return { ok: true, data: { headline: '转头看向指定坐标' } };
  }
}

class ScoreboardOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const bot = this.ctx.bot;
    const boards = bot.scoreboards ? Object.values(bot.scoreboards) : [];
    const rows = [];
    for (const board of boards) {
      for (const item of Object.values(board.items || {})) {
        rows.push({ board: board.name || '', name: item.name || '', value: item.value });
      }
    }
    const sidebar = bot.scoreboard
      ? Object.values(bot.scoreboard.items || {}).map((item) => ({
        name: item.name || '', value: item.value }))
      : [];
    return { ok: true, data: {
      headline: sidebar.length || rows.length
        ? `计分板 ${sidebar.length + rows.length} 行` : '当前没有计分板',
      sidebar,
      rows: rows.slice(0, 20),
    } };
  }
}

class ReadSignOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const missed = notFoundResult(this.args);
    if (missed) return missed;
    const position = point(this.args);
    const block = this.ctx.bot.blockAt(position);
    if (!block) return { ok: false, code: 'no_block', reason: '该坐标没有方块' };
    if (!block.name || !block.name.includes('sign')) {
      return { ok: false, code: 'not_sign', reason: `这里是 ${block.name}` };
    }
    const sign = this.ctx.bot.blockAt(position, false);
    const text = sign && sign.signText
      ? sign.signText.map((line) => (line ? line.toString() : '')).filter(Boolean)
      : [];
    return { ok: true, data: {
      headline: text.length ? `牌上写着：${text.join(' / ')}` : '牌上是空的',
      position: vecOf(block),
      lines: text,
    } };
  }
}

/** 一个或多个名字：数组、逗号或空白分隔的字符串都收。 */
function nameList(value) {
  if (Array.isArray(value)) return value.map((item) => String(item).trim()).filter(Boolean);
  return String(value || '').split(/[,，\s]+/).filter(Boolean);
}

/** 一次查多处同种方块：按距离升序给出前 count 个坐标。 */
class FindBlocksOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const bot = this.ctx.bot;
    const names = nameList(this.args.block);
    if (!names.length) {
      return { ok: false, code: 'bad_args', reason: 'find_blocks 缺少方块名' };
    }
    // 未知的名字跳过，剩下能查的照常查；全不认识才报错
    const known = [];
    const skipped = [];
    for (const name of names) {
      if (unknownBlock(bot, name)) skipped.push(name);
      else known.push(name);
    }
    if (!known.length) {
      return { ok: false, code: 'unknown_block',
        reason: `${skipped.join('、')} 都不是方块名` };
    }
    const distance = Number(this.args.maxDistance || 32);
    const count = Math.min(32, Math.max(1, Number(this.args.count) || 5));
    const label = known.join('、');
    const skipNote = skipped.length ? `，跳过了不认识的 ${skipped.join('、')}` : '';
    // 多取几倍候选，再滤掉不属于树的同名方块
    const positions = bot.findBlocks({
      matching: (candidate) => candidate && known.includes(candidate.name),
      maxDistance: distance,
      count: Math.max(count * 4, 16),
    }) || [];
    const rows = positions
      .map((position) => bot.blockAt(position))
      .filter((block) => block && (!TREE_BLOCK.test(block.name) || treeLike(bot, block)))
      .map((block) => {
        const row = {
          name: block.name,
          position: vecOf(block),
          distance: Math.round(bot.entity.position.distanceTo(block.position) * 10) / 10,
        };
        // 液体行按 level 区分源头与流水
        if (liquidOf(block)) {
          row.source = isSource(block);
          row.level = liquidLevel(block);
        }
        return row;
      })
      .sort((left, right) => left.distance - right.distance)
      .slice(0, count);
    if (!rows.length) {
      return { ok: true, data: {
        headline: `${distance} 格内没找到 ${label}${skipNote}`,
        found: false,
        item: label,
        position: null,
        count: 0,
        positions: [],
        skipped,
      } };
    }
    return { ok: true, data: {
      headline: `${distance} 格内找到 ${rows.length} 处 ${label}${skipNote}`,
      found: true,
      item: rows[0].name,
      position: rows[0].position,
      count: rows.length,
      positions: rows,
      skipped,
    } };
  }
}

/** position 可给单个点或点的数组；全数字三元组按一个点算。 */
function cellsOf(value) {
  if (!Array.isArray(value)) return [value];
  return value.every((item) => typeof item === 'number') ? [value] : value;
}

/** 最近的一处目标方块：与 find_blocks 同一套筛选，只给最近的一个。 */
class NearestBlockOp extends Op {
  async execute() {
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const bot = this.ctx.bot;
    const names = nameList(this.args.block);
    if (!names.length) {
      return { ok: false, code: 'bad_args', reason: 'nearest_block 缺少方块名' };
    }
    const known = names.filter((name) => !unknownBlock(bot, name));
    if (!known.length) {
      return { ok: false, code: 'unknown_block', reason: `${names.join('、')} 都不是方块名` };
    }
    const distance = Number(this.args.maxDistance || 32);
    const label = known.join('、');
    const nearest = (bot.findBlocks({
      matching: (candidate) => candidate && known.includes(candidate.name),
      maxDistance: distance,
      count: 8,
    }) || [])
      .map((position) => bot.blockAt(position))
      .filter((block) => block && (!TREE_BLOCK.test(block.name) || treeLike(bot, block)))
      .map((block) => ({
        name: block.name,
        position: vecOf(block),
        distance: Math.round(bot.entity.position.distanceTo(block.position) * 10) / 10,
      }))
      .sort((left, right) => left.distance - right.distance)[0] || null;
    return { ok: true, data: {
      headline: nearest
        ? `最近的 ${nearest.name} 在 ${nearest.distance} 格`
        : `${distance} 格内没有 ${label}`,
      item: label,
      found: Boolean(nearest),
      nearest,
    } };
  }
}

/** 一条矿脉：从给点起沿同种方块连通，含对角，只读已加载的区块。 */
class VeinOp extends Op {
  async execute() {
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const bot = this.ctx.bot;
    const args = this.args || {};
    let start = null;
    if (args.position !== undefined) {
      try {
        start = point(args.position);
      } catch (error) {
        return { ok: false, code: 'bad_args', reason: error.message };
      }
    }
    if (!start) {
      return { ok: false, code: 'bad_args', reason: 'vein 要给 position：从哪一格开始跟' };
    }
    const origin = bot.blockAt(new Vec3(start.x, start.y, start.z));
    if (!origin || !origin.name) {
      return { ok: false, code: 'not_found',
        reason: `${start.x} ${start.y} ${start.z} 读不到方块，可能没加载` };
    }
    if (EMPTY_BLOCKS.has(origin.name)) {
      return { ok: false, code: 'bad_args', reason: `${origin.name} 没有可跟的脉` };
    }
    const wanted = origin.name;
    const radius = Math.min(32, Math.max(1, Number(args.radius) || VEIN_DEFAULT_RADIUS));
    const count = Math.min(MAX_VEIN, Math.max(1, Number(args.count) || VEIN_DEFAULT_COUNT));
    const seen = new Set();
    const queue = [new Vec3(start.x, start.y, start.z)];
    const blocks = [];
    let unloaded = false;
    while (queue.length && blocks.length < count) {
      const current = queue.shift();
      if (this.cancelled) throw new Error('已取消');
      for (let dx = -1; dx <= 1; dx += 1) {
        for (let dy = -1; dy <= 1; dy += 1) {
          for (let dz = -1; dz <= 1; dz += 1) {
            if (!dx && !dy && !dz) continue;
            const next = current.offset(dx, dy, dz);
            if (Math.abs(next.x - start.x) > radius || Math.abs(next.y - start.y) > radius
                || Math.abs(next.z - start.z) > radius) continue;
            const key = `${next.x},${next.y},${next.z}`;
            if (seen.has(key)) continue;
            seen.add(key);
            const block = bot.blockAt(next);
            if (block === null) {
              unloaded = true;
              continue;
            }
            if (block.name !== wanted) continue;
            blocks.push({
              name: block.name,
              position: vecOf(block),
              distance: Math.round(bot.entity.position.distanceTo(block.position) * 10) / 10,
            });
            queue.push(next);
            if (blocks.length >= count) break;
          }
          if (blocks.length >= count) break;
        }
        if (blocks.length >= count) break;
      }
    }
    const rows = blocks.sort((left, right) => left.distance - right.distance);
    return { ok: true, data: {
      headline: `${wanted} 共 ${rows.length} 格${unloaded ? '，一侧未加载' : ''}`,
      item: wanted,
      count: rows.length,
      blocks: rows,
      unfinished: unloaded || queue.length > 0,
    } };
  }
}

/** 看一格或几格的方块结构：是什么、六面是什么、能不能放。 */
class InspectOp extends Op {
  async execute() {
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const bot = this.ctx.bot;
    const args = this.args || {};
    const single = args.cells === undefined;
    const raw = single ? [args] : cellsOf(args.cells);
    if (single) {
      const missed = notFoundResult(args);
      if (missed) return missed;
    }
    const cells = raw.slice(0, MAX_INSPECT).map((one) => placeReport(bot, point(one)));
    const first = cells[0];
    const label = `(${first.position.x}, ${first.position.y}, ${first.position.z}) 是 ${first.name}`;
    return { ok: true, data: {
      headline: cells.length === 1
        ? (first.hint ? `${label}，${first.hint}` : label)
        : `${cells.length} 格读数，${cells.filter((one) => one.placeable).length} 格能放`,
      count: cells.length,
      truncated: raw.length > cells.length,
      cells,
    } };
  }
}

// 扫描体积上限 32×32×32
const MAX_SCAN_VOLUME = 32768;
// sparse 一次最多列几格，超出的按遍历顺序截断
const MAX_SCAN_BLOCKS = 2048;
// expect 一次最多报几处缺口
const MAX_SCAN_MISSING = 64;
// 空气判定：洞穴空气与虚空空气都算空位
const AIR_NAMES = new Set(['air', 'cave_air', 'void_air']);
const SCAN_MODES = new Set(['summary', 'sparse', 'expect']);

/** 从起点切出沿某轴的一段，拼成可直接照抄的调用。 */
function sliceCall(low, high, axis, span) {
  const from = { x: low.x, y: low.y, z: low.z };
  const to = { x: high.x, y: high.y, z: high.z };
  to[axis] = Math.min(high[axis], low[axis] + span - 1);
  return `scan_area({x1:${from.x},y1:${from.y},z1:${from.z},`
    + `x2:${to.x},y2:${to.y},z2:${to.z}})`;
}

/** 超体积时给出可照抄的切法：最长轴均分，每段都在上限内；切不开时说明范围该收到多大。 */
function volumeHint(low, high, size, volume) {
  const head = `${size.x}×${size.y}×${size.z} = ${volume} 格，超过上限 ${MAX_SCAN_VOLUME}`;
  const axes = ['x', 'y', 'z'];
  const axis = axes.reduce((best, key) => (size[key] > size[best] ? key : best), 'x');
  const others = axes.filter((key) => key !== axis);
  const sideVolume = size[others[0]] * size[others[1]];
  const first = Math.max(2, Math.ceil(volume / MAX_SCAN_VOLUME));
  for (let slices = first; slices <= size[axis]; slices += 1) {
    const span = Math.ceil(size[axis] / slices);
    if (span * sideVolume > MAX_SCAN_VOLUME) continue;
    return `${head}；按 ${axis} 分 ${slices} 段、每段 ${span} 格，逐段扫：`
      + `${sliceCall(low, high, axis, span)}；之后 ${axis}1 与 ${axis}2 各加 ${span}，`
      + `${axis}2 末段停在 ${high[axis]}，mode、block 等其余参数照旧`;
  }
  return `${head}；范围太大，先把范围缩到 32×32×32 以内再扫`;
}

/** 扫描范围：给 area 或对角就按两角，否则按中心与半径；闭区间，同 fill、dig_area。 */
function scanBounds(args, bot) {
  const hasBox = args.area != null
    || ['x1', 'y1', 'z1'].every((key) => args[key] !== undefined);
  if (hasBox) return box(args);
  const center = args.center !== undefined
    ? point(args.center)
    : (args.position !== undefined ? point(args) : bot.entity.position.floored());
  const [rx, ry, rz] = radii(args.radius);
  return {
    low: new Vec3(center.x - rx, center.y - ry, center.z - rz),
    high: new Vec3(center.x + rx, center.y + ry, center.z + rz),
  };
}

function rangeOf(low, high) {
  const out = [];
  for (let v = low; v <= high; v += 1) out.push(v);
  return out;
}

/** 每个方块名分配一个字符，先取名字里的空闲字母，用完取字母表与数字。 */
function layoutChars(names) {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789';
  const used = new Set(['.']);
  const table = new Map();
  for (const name of names) {
    const letters = name.toUpperCase().replace(/[^A-Z0-9]/g, '');
    const ch = [...letters].find((one) => !used.has(one))
      || [...alphabet].find((one) => !used.has(one)) || '?';
    used.add(ch);
    table.set(name, ch);
  }
  return table;
}

/** 一格的字符：空气是点，未加载是问号。 */
function cellChar(cells, chars, x, y, z) {
  const name = cells.get(`${x},${y},${z}`);
  if (name === null || name === undefined) return '?';
  if (AIR_NAMES.has(name)) return '.';
  return chars.get(name) || '?';
}

/** 按轴切平面：每层每个坐标一行，行首带该行固定的两个坐标。 */
function layoutRows(cells, chars, low, high, axis, planes) {
  const rows = [];
  for (const plane of planes) {
    if (axis === 'y') {
      for (let z = low.z; z <= high.z; z += 1) {
        const line = [];
        for (let x = low.x; x <= high.x; x += 1) line.push(cellChar(cells, chars, x, plane, z));
        rows.push(`y=${plane} z=${z} x${low.x}..${high.x}: ${line.join('')}`);
      }
      continue;
    }
    if (axis === 'x') {
      for (let y = high.y; y >= low.y; y -= 1) {
        const line = [];
        for (let z = low.z; z <= high.z; z += 1) line.push(cellChar(cells, chars, plane, y, z));
        rows.push(`x=${plane} y=${y} z${low.z}..${high.z}: ${line.join('')}`);
      }
      continue;
    }
    for (let y = high.y; y >= low.y; y -= 1) {
      const line = [];
      for (let x = low.x; x <= high.x; x += 1) line.push(cellChar(cells, chars, x, y, plane));
      rows.push(`z=${plane} y=${y} x${low.x}..${high.x}: ${line.join('')}`);
    }
  }
  return rows;
}

/** 扫一片长方体：统计、列坐标，或核对缺口。 */
class ScanAreaOp extends Op {
  async execute() {
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const bot = this.ctx.bot;
    const args = this.args || {};
    const mode = String(args.mode || 'sparse').trim().toLowerCase();
    if (!SCAN_MODES.has(mode)) {
      return { ok: false, code: 'bad_args',
        reason: `mode 只有 summary、sparse、expect 三种，收到的是 ${mode}` };
    }
    let expected = '';
    const wanted = new Set();
    if (mode === 'expect') {
      expected = String(args.block || '').trim();
      for (const name of [expected, ...blockNames(args.block_names)]) {
        if (name) wanted.add(name);
      }
      if (!wanted.size) {
        return { ok: false, code: 'bad_args',
          reason: 'expect 模式要给 block 或 block_names：说明这片区域应该是什么方块' };
      }
      for (const name of wanted) {
        const bad = unknownBlock(bot, name);
        if (bad) return { ok: false, code: 'unknown_block', reason: bad };
      }
    }
    const { low, high } = scanBounds(args, bot);
    const size = { x: high.x - low.x + 1, y: high.y - low.y + 1, z: high.z - low.z + 1 };
    const volume = size.x * size.y * size.z;
    if (volume > MAX_SCAN_VOLUME) {
      return { ok: false, code: 'volume_exceeded',
        reason: volumeHint(low, high, size, volume) };
    }
    const filter = new Set(blockNames(args.block_names));
    const layoutArg = args.layout && typeof args.layout === 'object' ? args.layout : null;
    const layoutAxis = layoutArg && ['x', 'y', 'z'].includes(String(layoutArg.axis))
      ? String(layoutArg.axis) : 'y';
    const layoutAt = layoutArg
      ? levels(layoutArg.at, low[layoutAxis], high[layoutAxis]) : [];
    const cells = layoutArg ? new Map() : null;

    const counts = new Map();
    const hits = new Map();
    const palette = [];
    const paletteIndex = new Map();
    const blocks = [];
    const gaps = [];
    const others = [];
    let air = 0;
    let unloaded = 0;
    let present = 0;
    let truncated = false;
    let truncatedAt = null;

    for (let y = low.y; y <= high.y; y += 1) {
      for (let z = low.z; z <= high.z; z += 1) {
        for (let x = low.x; x <= high.x; x += 1) {
          if (this.cancelled) throw new Error('已取消');
          const block = bot.blockAt(new Vec3(x, y, z), false);
          // 未加载区块读不到方块，单独计数
          if (!block) { unloaded += 1; continue; }
          const isAir = AIR_NAMES.has(block.name);
          if (isAir) air += 1;
          const name = isAir ? 'air' : block.name;
          if (cells) cells.set(`${x},${y},${z}`, name);
          if (!filter.size || filter.has(name)) {
            counts.set(name, (counts.get(name) || 0) + 1);
          }

          if (mode === 'expect') {
            if (wanted.has(name)) {
              present += 1;
              hits.set(name, (hits.get(name) || 0) + 1);
              continue;
            }
            // 空位是缺口，其他方块单列
            const room = isAir
              ? gaps.length < MAX_SCAN_MISSING
              : others.length < MAX_SCAN_MISSING;
            if (!room) {
              if (!truncated) {
                truncated = true;
                truncatedAt = { x, y, z };
              }
              continue;
            }
            if (isAir) gaps.push({ x, y, z });
            else others.push({ position: { x, y, z }, name });
            continue;
          }
          if (isAir || mode === 'summary') continue;
          if (filter.size && !filter.has(name)) continue;
          if (blocks.length >= MAX_SCAN_BLOCKS) {
            if (!truncated) truncatedAt = { x, y, z };
            truncated = true;
            continue;
          }
          let index = paletteIndex.get(name);
          if (index === undefined) {
            index = palette.length;
            paletteIndex.set(name, index);
            palette.push(name);
          }
          blocks.push([x - low.x, y - low.y, z - low.z, index]);
        }
      }
    }

    const shape = `${size.x}×${size.y}×${size.z}`;
    const unloadedNote = unloaded ? `，${unloaded} 格未加载` : '';
    const cutNote = truncated && truncatedAt
      ? `（只列到 ${truncatedAt.x},${truncatedAt.y},${truncatedAt.z}，缩小范围再扫）` : '';
    const base = {
      origin: { x: low.x, y: low.y, z: low.z },
      size: { x: size.x, y: size.y, z: size.z },
      volume,
      air,
      unloaded,
      complete: unloaded === 0,
      truncated,
    };
    if (truncated) base.truncated_at = truncatedAt;

    const data = { ...base };
    if (mode === 'expect') {
      const single = wanted.size === 1;
      const missNote = gaps.length ? `，缺 ${gaps.length} 格` : '，没有缺口';
      const otherNote = others.length
        ? `，另有 ${others.length} 格${single ? '是别的方块' : '不在名单'}` : '';
      const label = single ? expected : `名单 ${wanted.size} 种`;
      data.headline = `${shape} 共 ${volume} 格里 ${present} 格是 ${label}`
        + `${missNote}${otherNote}${unloadedNote}${cutNote}`;
      data.block = single ? expected : '';
      data.block_names = single ? [] : [...wanted];
      data.present = present;
      if (!single) data.counts = Object.fromEntries(hits);
      data.missing = gaps;
      data.extra = others;
    } else {
      const ranked = [...counts.entries()].sort((left, right) => right[1] - left[1]);
      const kinds = ranked.slice(0, 5).map(([name, count]) => `${name} ${count}`);
      const more = ranked.length > 5 ? ` 等 ${ranked.length} 种` : '';
      data.headline = `扫了 ${shape} 共 ${volume} 格：空气 ${air}，有方块 ${volume - air - unloaded}`
        + `${mode === 'summary' ? '' : `，列出 ${blocks.length} 格`}${unloadedNote}${cutNote}`;
      data.block_types = Object.fromEntries(ranked);
      data.palette = palette;
      data.blocks = blocks;
      data.body = ranked.length ? `${kinds.join('、')}${more}` : '没有方块';
    }

    if (cells) {
      const planes = layoutAt.length
        ? layoutAt : rangeOf(low[layoutAxis], high[layoutAxis]);
      const names = [...new Set(cells.values())]
        .filter((name) => name && !AIR_NAMES.has(name));
      const chars = layoutChars(names);
      const legend = { '.': 'air' };
      for (const [name, ch] of chars) legend[ch] = name;
      data.layout = {
        axis: layoutAxis,
        at: planes,
        rows: layoutRows(cells, chars, low, high, layoutAxis, planes),
        legend,
      };
    }
    return { ok: true, data };
  }
}

class RecipeOp extends Op {
  async execute() {

    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const wanted = nameOf(this.args);
    const count = Math.max(1, Number(this.args.count || 1));
    const tree = recipes.buildRecipeTree(this.ctx.bot, wanted, count, 4);
    if (!tree) {
      return { ok: false, code: 'no_recipe', reason: `没有 ${wanted} 的配方，或它能直接采集` };
    }
    return { ok: true, data: {
      headline: `做 ${count} 个 ${wanted}：${recipes.describeTree(tree)}`,
      tree,
    } };
  }
}

class ChatOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const text = String(this.args.text || '');
    if (!text.trim()) {
      return { ok: false, code: 'empty_text', reason: '聊天内容为空' };
    }
    // 服务器单行上限 256 字符，超出会被截断，按句读切段发送
    const chunks = splitChat(text);
    for (const chunk of chunks) {
      this.ctx.bot.chat(chunk);
      if (chunks.length > 1) await pause(CHAT_GAP_MS);
    }
    return { ok: true, data: {
      headline: chunks.length > 1
        ? `已发送 ${chunks.length} 段：${text.slice(0, 40)}${text.length > 40 ? '…' : ''}`
        : `已发送：${text}`,
      text,
      parts: chunks.length,
    } };
  }
}

class CommandOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    if (!this.ctx.settings || !this.ctx.settings.allow_commands) {
      return { ok: false, code: 'commands_disabled',
        reason: '指令被禁用，配置里 allow_commands 未开启' };
    }
    const checked = checkCommand(this.args.text);
    if (!checked.ok) {
      return { ok: false, code: 'command_rejected', reason: checked.reason };
    }
    this.ctx.bot.chat(checked.text);
    this.ctx.noteReply(`执行 ${checked.text}`);
    const replies = await waitReplies(this.ctx.bot, 1500);
    for (const line of replies) this.ctx.noteReply(line);
    // 一条指令常回几行，任何一行像失败就按失败处理
    const bad = replies.find((line) => looksFailed(line));
    if (bad) throw new Error(`服务器回：${bad}`);
    const reply = replies.length ? replies[replies.length - 1] : '';
    return { ok: true, data: {
      headline: reply ? `/${checked.verb}：${reply.slice(0, 80)}` : `已执行 /${checked.verb}（服务器没回话）`,
      command: checked.text,
      reply,
      replies,
    } };
  }
}

class CancelOp extends Op {
  async execute() {
  
    const stopped = abortRunning(this.ctx, '取消');
    return { ok: true, data: {
      headline: stopped ? '已取消正在跑的脚本' : '当前没有动作可取消' } };
  }
}

/** 环境快照：八块结构化读数，供 Python 拼环境章节。 */
class EnvSnapshotOp extends Op {
  async execute() {
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const { envSnapshot } = require('../snapshot');
    const mode = ['lite', 'standard', 'full'].includes(String(this.args.mode))
      ? String(this.args.mode) : 'standard';
    return { ok: true, data: envSnapshot(this.ctx.bot, this.ctx, mode) };
  }
}

module.exports = { StateOp, PlayersOp, LookOp, LookAtOp, ScoreboardOp, ReadSignOp, FindBlocksOp,
  NearestBlockOp, VeinOp, InspectOp, ScanAreaOp, RecipeOp, ChatOp, CommandOp, CancelOp,
  EnvSnapshotOp };
