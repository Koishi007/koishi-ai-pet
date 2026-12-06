'use strict';

/** 村庄判定：床、村民、职业站点与铃铛聚类打分，给出中心坐标与是否身在村内。 */

const { isVillager } = require('./util');

// 床是带颜色的方块名，red_bed 到 white_bed 都算
const BED = /_bed$/;
const JOB_SITES = new Set([
  'composter', 'blast_furnace', 'smoker', 'cartography_table', 'loom', 'stonecutter',
  'brewing_stand', 'cauldron', 'water_cauldron', 'lava_cauldron', 'powder_snow_cauldron',
  'grindstone', 'fletching_table', 'lectern', 'barrel',
]);
const FEATURE_BLOCKS = new Set([...JOB_SITES, 'bell']);

const WEIGHTS = { villager: 4, bell: 3, bed: 2, job_site: 1.5 };
// 单独一张床或一个木桶在玩家基地、野外都常见，低于这个分数不当村庄
const MIN_SCORE = 6;
// 簇的合并范围：水平 32 格、垂直 16 格，对得上村庄建筑的分布
const MERGE_HORIZONTAL = 32;
const MERGE_VERTICAL = 16;
// 自带包围半径的下限，避免小村庄被判成「不在村里」
const MIN_RADIUS = 12;
const SCAN_RADIUS = 48;
// 扫描要遍历已加载区块，五秒内复用一次结果
const CACHE_MS = 5000;
const CACHE_STEP = 16;

const KIND_KEYS = { bed: 'beds', villager: 'villagers', job_site: 'job_sites', bell: 'bells' };

let cache = { bot: null, key: '', at: 0, value: null };

/** 扫描范围内能当村庄证据的点：方块按名字分类，村民取实体。 */
function featurePoints(bot) {
  const here = bot.entity && bot.entity.position;
  const points = [];
  const positions = bot.findBlocks({
    matching: (block) => block && (FEATURE_BLOCKS.has(block.name) || BED.test(block.name)),
    maxDistance: SCAN_RADIUS,
    count: 256,
  }) || [];
  for (const position of positions) {
    const block = bot.blockAt(position);
    if (!block) continue;
    const kind = block.name === 'bell' ? 'bell'
      : (BED.test(block.name) ? 'bed' : 'job_site');
    points.push({ x: position.x, y: position.y, z: position.z, kind, weight: WEIGHTS[kind] });
  }
  for (const entity of Object.values(bot.entities || {})) {
    if (!isVillager(entity) || entity === bot.entity) continue;
    if (!entity.position) continue;
    if (here && here.distanceTo(entity.position) > SCAN_RADIUS) continue;
    points.push({ x: entity.position.x, y: entity.position.y, z: entity.position.z,
      kind: 'villager', weight: WEIGHTS.villager });
  }
  return points;
}

/** 按水平与垂直距离把特征点并成若干簇。 */
function clusterPoints(points) {
  const parent = points.map((_, index) => index);
  const find = (index) => {
    let node = index;
    while (parent[node] !== node) {
      parent[node] = parent[parent[node]];
      node = parent[node];
    }
    return node;
  };
  const union = (left, right) => {
    const a = find(left);
    const b = find(right);
    if (a !== b) parent[b] = a;
  };
  for (let i = 0; i < points.length; i += 1) {
    for (let j = i + 1; j < points.length; j += 1) {
      const left = points[i];
      const right = points[j];
      if (Math.abs(left.y - right.y) > MERGE_VERTICAL) continue;
      if (Math.hypot(left.x - right.x, left.z - right.z) > MERGE_HORIZONTAL) continue;
      union(i, j);
    }
  }
  const groups = new Map();
  for (let index = 0; index < points.length; index += 1) {
    const root = find(index);
    if (!groups.has(root)) groups.set(root, []);
    groups.get(root).push(points[index]);
  }
  return [...groups.values()];
}

/** 簇的加权质心；只取床与村民，没有这两类时退回全部点。 */
function centroidOf(members) {
  const anchors = members.filter((point) => point.kind === 'bed' || point.kind === 'villager');
  const use = anchors.length ? anchors : members;
  const total = use.reduce((sum, point) => sum + point.weight, 0) || 1;
  const sum = use.reduce((acc, point) => ({
    x: acc.x + point.x * point.weight,
    y: acc.y + point.y * point.weight,
    z: acc.z + point.z * point.weight,
  }), { x: 0, y: 0, z: 0 });
  return { x: Math.round(sum.x / total), y: Math.round(sum.y / total), z: Math.round(sum.z / total) };
}

/** 每个特征点到质心的最远水平距离，作村庄半径；不足下限按下限算。 */
function radiusOf(members, center) {
  const farthest = members.reduce((max, point) =>
    Math.max(max, Math.hypot(point.x - center.x, point.z - center.z)), 0);
  return Math.max(MIN_RADIUS, Math.round(farthest));
}

/** 从特征点里挑分数最高的合格簇；没有合格簇返回 null。 */
function pickVillage(points, origin) {
  let best = null;
  for (const members of clusterPoints(points || [])) {
    const score = Math.round(members.reduce((sum, point) => sum + point.weight, 0) * 10) / 10;
    if (score < MIN_SCORE) continue;
    const counts = { beds: 0, villagers: 0, job_sites: 0, bells: 0 };
    for (const point of members) counts[KIND_KEYS[point.kind]] += 1;
    // 一张床或一堆职业方块可能只是玩家工作区，必须有村民或成组床
    if (!counts.villagers && counts.beds < 2) continue;
    const center = centroidOf(members);
    const radius = radiusOf(members, center);
    const distance = origin ? Math.round(Math.hypot(origin.x - center.x, origin.z - center.z)) : null;
    const inside = distance !== null && distance <= radius
      && Math.abs((origin.y || 0) - center.y) <= MERGE_VERTICAL;
    const candidate = { center, radius, distance, inside, score, members: counts };
    if (!best || candidate.score > best.score
        || (candidate.score === best.score && candidate.distance < best.distance)) {
      best = candidate;
    }
  }
  return best;
}

/** 附近的村庄；位置变动超过一格缓存网格才重扫。 */
function villageOf(bot) {
  if (!bot || !bot.entity || !bot.entity.position) return null;
  const here = bot.entity.position;
  const key = `${Math.floor(here.x / CACHE_STEP)},${Math.floor(here.y / CACHE_STEP)},`
    + `${Math.floor(here.z / CACHE_STEP)}`;
  const now = Date.now();
  if (cache.bot === bot && cache.key === key && now - cache.at < CACHE_MS) return cache.value;
  const value = pickVillage(featurePoints(bot), here);
  cache = { bot, key, at: now, value };
  return value;
}

module.exports = { villageOf, pickVillage, clusterPoints };