'use strict';

/** 寻路：坐标、最近方块、跟随。都靠 mineflayer-pathfinder，返回受理后的任务体。 */

const { waitForGoal, findNearestBlock, findPlayerEntity, unknownBlock,
  physicsStalled, haltPath } = require('./util');
const { goalsNear } = require('./actions');
const { log } = require('../../log');

// 这么久没挪动就判定卡住，别让模型干等到 60 秒超时
const STALL_MS = 10000;
const STALL_EPSILON = 0.3;
const PROGRESS_LOG_MS = 5000;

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

/** 寻路状态一有变化就记一行：没有这行说明 pathfinder 压根没在算。 */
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
    // 没走到就别让身体继续朝旧目标走
    haltPath(bot);
    throw error;
  } finally {
    stopStatus();
    watch.stop();
  }
}

async function goto(ctx, args, current) {
  const bot = ctx.bot;
  const range = Number(args.range || 1);
  await walkTo(ctx, `goto (${args.x}, ${args.y}, ${args.z})`,
               goalsNear(Number(args.x), Number(args.y), Number(args.z), range),
               Number(args.timeoutMs || 60000));
  if (current.cancelled) throw new Error('已取消');
  return { ok: true, data: { headline: `走到 (${Number(args.x)}, ${Number(args.y)}, ${Number(args.z)})` } };
}

async function gotoBlock(ctx, args, current) {
  const bot = ctx.bot;
  const distance = Number(args.maxDistance || 48);
  const bad = unknownBlock(bot, String(args.block));
  if (bad) throw new Error(bad);
  const block = findNearestBlock(bot, String(args.block), distance);
  if (!block) throw new Error(`${distance} 格内没找到 ${args.block}`);
  const position = block.position;
  await walkTo(ctx, `goto_block ${args.block}`,
               goalsNear(position.x, position.y, position.z, 2),
               Number(args.timeoutMs || 60000));
  if (current.cancelled) throw new Error('已取消');
  return { ok: true, data: { headline: `走到 ${args.block} 旁边` } };
}

/** 跟随前先确认目标在视野内，否则当场回错误码而不是等回执。 */
function checkFollow(ctx, args) {
  const target = findPlayerEntity(ctx.bot, String(args.name));
  if (!target) return { ok: false, code: 'no_player', reason: `视野里没有 ${args.name}` };
  return null;
}

async function follow(ctx, args, current) {
  const bot = ctx.bot;
  const name = String(args.name);
  if (physicsStalled(ctx)) {
    throw new Error('身体动不了：服务器没给位置更新，物理未运行');
  }
  const target = findPlayerEntity(bot, name);
  if (!target) throw new Error(`视野里没有 ${name}`);
  const { goals } = require('mineflayer-pathfinder');
  const range = Math.max(1, Number(args.range || 3));
  const distance = bot.entity ? bot.entity.position.distanceTo(target.position) : null;
  log('nav', `follow ${name} 起始 ${positionOf(bot)}，距目标 `
    + `${distance === null ? '未知' : distance.toFixed(1)} 格，range ${range}`);
  if (distance !== null && distance <= range) {
    log('nav', `已在 ${range} 格内，跟随只在对方移动时生效`);
  }

  // 目标站着不动时停在原地是正常的，只看位置、不判卡住
  const watch = watchProgress(bot, `follow ${name}`, 0);
  let noPath = 0;
  let lastStatus = '';
  const onUpdate = (result) => {
    if (!result) return;
    if (result.status !== lastStatus) {
      lastStatus = result.status;
      log('nav', `follow ${name} 寻路状态 ${result.status}`);
    }
    if (result.status === 'noPath') {
      noPath += 1;
      // 目标翻个坎、绕个弯都会短暂无路，连续多次才算跟不过去
      if (noPath >= 3) log('nav', `follow ${name} 连续无路 ${noPath} 次`);
    } else {
      noPath = 0;
    }
    if (result.status === 'arrived') log('nav', `follow ${name} 已跟上`);
  };
  bot.on('path_update', onUpdate);
  try {
    bot.pathfinder.setGoal(new goals.GoalFollow(target, range), true);
    // 跟随不设终点：直到被取消、目标离开、连续无路，或者目标在范围外而自己不动
    let anchor = null;
    let movedAt = Date.now();
    while (!current.cancelled) {
      await new Promise((resolve) => setTimeout(resolve, 500));
      if (!bot || !bot.entity) break;
      if (!target.isValid) throw new Error(`${name} 不见了`);
      if (noPath >= 3) throw new Error(`跟不上 ${name}：找不到路`);
      const here = bot.entity.position;
      if (!anchor) anchor = here.clone();
      if (here.distanceTo(anchor) > STALL_EPSILON) {
        anchor = here.clone();
        movedAt = Date.now();
        continue;
      }
      const gap = target.position ? here.distanceTo(target.position) : 0;
      if (gap > range && Date.now() - movedAt >= STALL_MS) {
        throw new Error(`跟不上 ${name}：${STALL_MS / 1000} 秒没挪动`);
      }
    }
  } finally {
    bot.removeListener('path_update', onUpdate);
    watch.stop();
    haltPath(bot);
  }
  return { ok: true, data: { headline: `停止跟随 ${name}` } };
}

module.exports = { goto, gotoBlock, checkFollow, follow, watchProgress, STALL_MS };
