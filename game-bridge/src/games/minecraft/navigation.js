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

/** 边走边观察：定期记一行位置，长时间原地不动就判卡住。 */
function watchProgress(bot, label, stallMs = STALL_MS) {
  let last = null;
  let idleSince = Date.now();
  let loggedAt = 0;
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
    }
    if (now - loggedAt >= PROGRESS_LOG_MS) {
      loggedAt = now;
      log('nav', `${label} ${positionOf(bot)}`);
    }
    if (stallMs > 0 && now - idleSince >= stallMs) {
      log('nav', `${label} ${STALL_MS / 1000} 秒没挪动，判卡住`);
      rejectStall(new Error('卡住了，原地没动'));
    }
  }, 1000);
  if (timer.unref) timer.unref();

  return { stop: () => clearInterval(timer), stalled };
}

/** 寻路状态变化时记一行；没有这行说明 pathfinder 没在算。 */
function logPathStatus(bot, label) {
  let last = '';
  const onUpdate = (result) => {
    const status = result && result.status;
    if (!status || status === last) return;
    last = status;
    log('nav', `${label} 寻路状态 ${status}`);
  };
  bot.on('path_update', onUpdate);
  return () => {
    try { bot.removeListener('path_update', onUpdate); } catch (error) { /* 已断开 */ }
  };
}

/** 走到目标点：寻路失败或长时间不动都立刻回失败，不空等超时。 */
async function walkTo(ctx, label, goal, timeoutMs) {
  const bot = ctx.bot;
  if (physicsStalled(ctx)) {
    throw new Error('身体动不了：服务器没给位置更新，物理未运行');
  }
  log('nav', `${label} 从 ${positionOf(bot)} 出发`);
  bot.pathfinder.setGoal(goal);
  const watch = watchProgress(bot, label);
  const stopStatus = logPathStatus(bot, label);
  try {
    await Promise.race([waitForGoal(bot, timeoutMs), watch.stalled]);
  } catch (error) {
    // 没走到就停身，不朝旧目标继续走
    haltPath(bot);
    throw error;
  } finally {
    stopStatus();
    watch.stop();
  }
}

/** 走到目标附近再动手：已经够近就不动，走不过去就停在原地。 */
async function walkNear(ctx, dest, range = 4, timeoutMs = 8000) {
  const bot = ctx.bot;
  const here = bot && bot.entity && bot.entity.position;
  if (!here || here.distanceTo(dest) <= range) return;
  try {
    await walkTo(ctx, `走近 (${dest.x}, ${dest.y}, ${dest.z})`,
      goalsFor(bot, dest.x, dest.y, dest.z, Math.max(1, range - 1)), timeoutMs);
  } catch (error) {
    // 走不过去就停手，够不够得着由调用方判断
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
  STALL_MS, STALL_EPSILON, AVOID_RETRY_MS, AVOID_RESUME_MS,
  EXPLORE_SEGMENT, EXPLORE_MAX, EXPLORE_SEGMENT_TIMEOUT_MS,
};