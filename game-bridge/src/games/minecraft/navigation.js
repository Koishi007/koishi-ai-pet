'use strict';

/** 寻路的公共件：位置格式化、卡住判定、寻路等待与视线避让。 */

const { physicsStalled, haltPath, findPlayerEntity, waitForGoal } = require('./util');
const { goalsNear, goalsFor } = require('./primitives');
const { log } = require('../../log');

// 这么久没挪动判定卡住，不等总超时
const STALL_MS = 10000;
const STALL_EPSILON = 0.3;
const PROGRESS_LOG_MS = 5000;

// 站在主人视线正前方这个距离内就挪开，挪到身后这么远
const AVOID_RADIUS = 2;
const AVOID_BACK = 2.5;
// 避让点最多每 2 秒重下一次；回到跟随后 1.2 秒内不再判避让
const AVOID_RETRY_MS = 2000;
const AVOID_RESUME_MS = 1200;

// 探索按段走：每段 16 格，一段走不通就停在这一段
const EXPLORE_SEGMENT = 16;
const EXPLORE_MAX = 128;
const EXPLORE_SEGMENT_TIMEOUT_MS = 30000;
const COMPASS = ['东', '东南', '南', '西南', '西', '西北', '北', '东北'];

function positionOf(bot) {
  const position = bot && bot.entity && bot.entity.position;
  if (!position) return '';
  return `(${position.x.toFixed(1)}, ${position.y.toFixed(1)}, ${position.z.toFixed(1)})`;
}

// 停滞到这个时长就试着开门；比判卡住的 10 秒早得多
const DOOR_PROBE_MS = 1500;

// 能自己开的门；铁门要红石信号，试了也开不了
const OPENABLE_DOOR = /(_door|_fence_gate|_trapdoor)$/;
const IRON_DOOR = /^iron_/;

// 探测顺序：所在格、四向、上下，再退到两格外
const DOOR_OFFSETS = [[0, 0, 0], [0, 0, 1], [0, 0, -1], [1, 0, 0], [-1, 0, 0],
  [0, 1, 0], [0, -1, 0], [0, 0, 2], [0, 0, -2], [2, 0, 0], [-2, 0, 0]];

/** 身边能直接开的门；没有返回 null。 */
function nearbyDoor(bot) {
  const here = bot && bot.entity && bot.entity.position;
  if (!here || typeof bot.blockAt !== 'function') return null;
  const base = here.floored();
  for (const [dx, dy, dz] of DOOR_OFFSETS) {
    const block = bot.blockAt(base.offset(dx, dy, dz));
    if (!block || !block.name) continue;
    if (!OPENABLE_DOOR.test(block.name) || IRON_DOOR.test(block.name)) continue;
    return block;
  }
  return null;
}

/** 边走边观察：停滞就试着开门，长时间原地不动再判卡住。 */
function watchProgress(bot, label, stallMs = STALL_MS) {
  let last = null;
  let idleSince = Date.now();
  let loggedAt = 0;
  let doorTried = false;
  let rejectStall = null;
  const stalled = new Promise((resolve, reject) => { rejectStall = reject; });
  stalled.catch(() => {});

  const timer = setInterval(() => {
    const position = bot && bot.entity && bot.entity.position;
    if (!position) return;
    const now = Date.now();
    if (!last) {
      last = position.clone();
    } else if (position.distanceTo(last) > STALL_EPSILON) {
      last = position.clone();
      idleSince = now;
      // 挪动过就允许下次停滞再试一次门
      doorTried = false;
    }
    if (now - loggedAt >= PROGRESS_LOG_MS) {
      loggedAt = now;
      log('nav', `${label} ${positionOf(bot)}`);
    }
    // 停滞一小会儿先试门：多数「走不过去」就是门挡着
    if (!doorTried && now - idleSince >= DOOR_PROBE_MS) {
      doorTried = true;
      const door = nearbyDoor(bot);
      if (door && typeof bot.activateBlock === 'function') {
        log('nav', `${label} 被 ${door.name} 挡住，试着打开`);
        Promise.resolve(bot.activateBlock(door)).catch(() => {});
      }
    }
    if (stallMs > 0 && now - idleSince >= stallMs) {
      log('nav', `${label} ${stallMs / 1000} 秒没挪动，判卡住`);
      rejectStall(new Error('卡住了，原地没动'));
    }
  }, 500);
  if (timer.unref) timer.unref();

  return { stop: () => clearInterval(timer), stalled };
}

/** 寻路状态变化时记一行并记下见过的状态；没有这行说明 pathfinder 没在算。 */
function logPathStatus(bot, label, seen) {
  let last = '';
  const onUpdate = (result) => {
    const status = result && result.status;
    if (!status || status === last) return;
    last = status;
    if (seen) seen.add(status);
    log('nav', `${label} 寻路状态 ${status}`);
  };
  bot.on('path_update', onUpdate);
  return () => {
    try { bot.removeListener('path_update', onUpdate); } catch (error) { /* 已断开 */ }
  };
}

const WATER_BLOCK = /^(water|flowing_water|bubble_column)$/;

/** 当前位置是不是在水里：判断脱困条件用。 */
function inWater(bot) {
  const here = bot && bot.entity && bot.entity.position;
  if (!here) return false;
  const block = bot.blockAt(here);
  return Boolean(block && WATER_BLOCK.test(block.name));
}

/**
 * 水里的脱困：连续上浮并试着往四周挪。
 * 头顶被挡时上浮会顶住，靠水平方向找一个能冒出头的格子。
 */
async function surfaceEscape(bot, budgetMs = 4000) {
  const deadline = Date.now() + budgetMs;
  while (Date.now() < deadline && inWater(bot)) {
    if (bot.setControlState) {
      bot.setControlState('jump', true);
      bot.setControlState('forward', true);
    }
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  if (bot.setControlState) {
    bot.setControlState('jump', false);
    bot.setControlState('forward', false);
  }
  return !inWater(bot);
}

// 垂直提示的最小落差：一两格台阶 pathfinder 自己走得上去，不值得提示
const VERTICAL_HINT_MIN = 4;

// 水平已经接近时失败才可能是垂直瓶颈；水平还远说明挡住的是别的，不归到落差上
const VERTICAL_HINT_FLAT = 8;

/**
 * 走不到时的诊断：水平已经够近、垂直还差得多，才说明卡在垂直方向。
 * 返回一句带数字的说明，条件不满足返回空串。
 */
function verticalDiagnosis(bot, goal) {
  const here = bot && bot.entity && bot.entity.position;
  if (!here || !goal) return '';
  // GoalNear 系列直接带 x/y/z；GoalFollow 的目标在 entity 上
  const target = goal.entity ? goal.entity.position : goal;
  if (!target || typeof target.y !== 'number' || typeof target.x !== 'number') return '';
  const dy = Math.round(Math.abs(target.y - here.y));
  if (dy < VERTICAL_HINT_MIN) return '';
  const flat = Math.round(Math.hypot(target.x - here.x, target.z - here.z));
  if (flat > VERTICAL_HINT_FLAT) return '';
  const where = `水平只剩 ${flat} 格、垂直还差 ${dy} 格`;
  return target.y > here.y
    ? `${where}：这段要用 pillar 垫高，或分段 goto 每次升 4 到 6 格`
    : `${where}：这段要边挖边下，分段 goto 每次降 4 到 6 格`;
}

/** 走到目标点：寻路失败或长时间不动都立刻回失败，不空等超时。 */
async function walkTo(ctx, label, goal, timeoutMs) {
  const bot = ctx.bot;
  if (physicsStalled(ctx)) {
    throw new Error('身体动不了：服务器没给位置更新，物理未运行');
  }
  log('nav', `${label} 从 ${positionOf(bot)} 出发`);
  const seen = new Set();
  try {
    await raceGoal(bot, label, goal, timeoutMs, seen);
    return;
  } catch (error) {
    haltPath(bot);
    // 水里卡住时先试着冒出头，浮上来再走常常就通了
    if (!inWater(bot) || !(await surfaceEscape(bot))) {
      throw withDiagnosis(bot, goal, error, seen);
    }
    log('nav', `${label} 已浮出水面，重新寻路`);
  }
  try {
    await raceGoal(bot, label, goal, timeoutMs, seen);
  } catch (retryError) {
    haltPath(bot);
    throw withDiagnosis(bot, goal, retryError, seen);
  }
}

/** 一次寻路尝试：目标到达或判卡住就返回，监听在本次尝试内自成对。 */
async function raceGoal(bot, label, goal, timeoutMs, seen) {
  bot.pathfinder.setGoal(goal);
  const watch = watchProgress(bot, label);
  const stopStatus = logPathStatus(bot, label, seen);
  try {
    await Promise.race([waitForGoal(bot, timeoutMs), watch.stalled]);
  } finally {
    stopStatus();
    watch.stop();
  }
}

/**
 * 把原始寻路错误换成能照做的说明。
 * 垂直落差是 pathfinder 的能力边界；没有落差但只拿到 partial，说明目标本身不可达。
 */
function withDiagnosis(bot, goal, error, seen) {
  const hint = verticalDiagnosis(bot, goal);
  if (hint) return new Error(`${error.message}：${hint}`);
  if (seen && seen.has('partial')) {
    return new Error(`${error.message}：pathfinder 只找到半条路，目标点站不上去；`
      + '换一个坐标，或用 pillar、dig 自己开路');
  }
  return error;
}

/**
 * 走到目标附近再动手：已经够近就不动，走不过去就停在原地。
 * 返回走不过去的原因，走通或本来就在范围内返回 null，够不够得着由调用方判断。
 */
async function walkNear(ctx, dest, range = 4, timeoutMs = 8000) {
  const bot = ctx.bot;
  const here = bot && bot.entity && bot.entity.position;
  if (!here || here.distanceTo(dest) <= range) return null;
  try {
    await walkTo(ctx, `走近 (${dest.x}, ${dest.y}, ${dest.z})`,
      goalsFor(bot, dest.x, dest.y, dest.z, Math.max(1, range - 1)), timeoutMs);
    return null;
  } catch (error) {
    return error;
  }
}

/**
 * 是否挡在主人视线正前方：水平 2 格内且与朝向的夹角不到 60 度。
 * mineflayer 的 yaw 是弧度，朝向向量为 (-sin, -cos)。
 */
function blocksView(bot, target) {
  const here = bot && bot.entity && bot.entity.position;
  const owner = target && target.position;
  if (!here || !owner) return false;
  const dx = here.x - owner.x;
  const dz = here.z - owner.z;
  const flat = Math.hypot(dx, dz);
  if (flat > AVOID_RADIUS || flat < 0.01) return false;
  const yaw = Number(target.yaw) || 0;
  return (dx * -Math.sin(yaw) + dz * -Math.cos(yaw)) / flat > 0.5;
}

/** 把跟随目标换成主人身后：视线正前方不放身位。 */
function stepAside(bot, target) {
  const owner = target.position;
  const yaw = Number(target.yaw) || 0;
  bot.pathfinder.setGoal(goalsNear(
    owner.x + Math.sin(yaw) * AVOID_BACK, owner.y,
    owner.z + Math.cos(yaw) * AVOID_BACK, 1));
}

/** 角度换成八方位名：0 是东，逆时针每 45 度一档。 */
function bearingName(angle) {
  const full = Math.PI * 2;
  const normalized = ((angle % full) + full) % full;
  const index = Math.round(normalized / (Math.PI / 4)) % 8;
  return COMPASS[index];
}

module.exports = {
  positionOf, watchProgress, logPathStatus, walkTo, walkNear, blocksView, stepAside, bearingName,
  VERTICAL_HINT_MIN, VERTICAL_HINT_FLAT,
  STALL_MS, STALL_EPSILON, AVOID_RETRY_MS, AVOID_RESUME_MS,
  EXPLORE_SEGMENT, EXPLORE_MAX, EXPLORE_SEGMENT_TIMEOUT_MS,
};