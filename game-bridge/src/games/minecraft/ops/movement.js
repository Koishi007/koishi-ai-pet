'use strict';

/** 移动类 op：寻路、探索与跟随。 */

const {
  walkTo, positionOf, watchProgress, blocksView, stepAside, bearingName,
  STALL_MS, STALL_EPSILON, AVOID_RETRY_MS, AVOID_RESUME_MS,
  EXPLORE_SEGMENT, EXPLORE_MAX, EXPLORE_SEGMENT_TIMEOUT_MS,
} = require('../navigation');
const {
  findNearestBlock, findPlayerEntity, unknownBlock, physicsStalled, haltPath, vecOf,
  pointOf, nameOf, ENTITY_KEYS, notFoundResult,
} = require('../util');
const { goalsNear, goalsFor } = require('../primitives');
const { log } = require('../../../log');
const { Op } = require('../../../runtime/op');

class GotoOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const missed = notFoundResult(this.args);
    if (missed) return missed;
    const range = Number(this.args.range || 1);
    const target = pointOf(this.args);
    await walkTo(this.ctx, `goto (${target.x}, ${target.y}, ${target.z})`,
                 goalsFor(bot, target.x, target.y, target.z, range),
                 this.within(Number(this.args.timeoutMs || this.remainingMs())));
    if (this.cancelled) throw new Error('已取消');
    return { ok: true, data: {
      headline: `走到 (${target.x}, ${target.y}, ${target.z})`,
      position: vecOf({ position: target }),
    } };
  }
}

class GotoBlockOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const missed = notFoundResult(this.args);
    if (missed) return missed;
    // 允许直接把 find_block 的结果传进来，省一次查找
    if (this.args.position) {
      const target = pointOf(this.args);
      await walkTo(this.ctx, `goto_block (${target.x}, ${target.y}, ${target.z})`,
                   goalsFor(bot, target.x, target.y, target.z, 2),
                   this.within(Number(this.args.timeoutMs || this.remainingMs())));
      if (this.cancelled) throw new Error('已取消');
      return { ok: true, data: {
        headline: `走到 (${target.x}, ${target.y}, ${target.z}) 旁边`,
        item: String(this.args.item || ''),
        position: vecOf({ position: target }),
      } };
    }
    const distance = Number(this.args.maxDistance || 48);
    const wanted = nameOf(this.args);
    const bad = unknownBlock(bot, wanted);
    if (bad) throw new Error(bad);
    const block = findNearestBlock(bot, wanted, distance);
    if (!block) throw new Error(`${distance} 格内没找到 ${wanted}`);
    const position = block.position;
    await walkTo(this.ctx, `goto_block ${wanted}`,
                 goalsFor(bot, position.x, position.y, position.z, 2),
                 this.within(Number(this.args.timeoutMs || this.remainingMs())));
    if (this.cancelled) throw new Error('已取消');
    return { ok: true, data: {
      headline: `走到 ${wanted} 旁边`,
      item: wanted,
      position: vecOf(block),
    } };
  }
}

class ExploreOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    if (physicsStalled(this.ctx)) {
      throw new Error('身体动不了：服务器没给位置更新，物理未运行');
    }
    const wanted = Math.min(EXPLORE_MAX, Math.max(EXPLORE_SEGMENT, Number(this.args.distance || 64)));
    const angle = this.args.direction === undefined || this.args.direction === null
      ? Math.random() * Math.PI * 2
      : (Number(this.args.direction) * Math.PI) / 180;
    const stepX = Math.cos(angle);
    const stepZ = Math.sin(angle);
    const start = bot.entity.position.clone();
    const segments = Math.ceil(wanted / EXPLORE_SEGMENT);
    let stopReason = '';
    for (let index = 0; index < segments; index += 1) {
      if (this.cancelled) { stopReason = '已取消'; break; }
      if (this.remainingMs() <= 0) { stopReason = '到时限'; break; }
      const here = bot.entity.position;
      const target = here.offset(stepX * EXPLORE_SEGMENT, 0, stepZ * EXPLORE_SEGMENT);
      try {
        await walkTo(this.ctx, `explore ${index + 1}/${segments}`,
                     goalsNear(target.x, here.y, target.z, 3),
                     this.within(EXPLORE_SEGMENT_TIMEOUT_MS));
      } catch (error) {
        stopReason = error.message;
        break;
      }
    }
    const end = bot.entity.position;
    const travelled = Math.round(start.distanceTo(end));
    if (!travelled) throw new Error(`走不过去：${stopReason || '一步也没挪动'}`);
    const where = vecOf(bot.entity);
    return { ok: true, data: {
      headline: `往${bearingName(angle)}走了 ${travelled} 格，到 `
        + `(${where.x}, ${where.y}, ${where.z})${stopReason ? `；后面停住：${stopReason}` : ''}`,
      travelled, position: where, bearing: bearingName(angle),
    } };
  }
}

class FollowOp extends Op {
/** 目标不在视野时当场拒绝，不进队列。 */
  validate() {
    
      const who = nameOf(this.args, ENTITY_KEYS);
      const target = findPlayerEntity(this.ctx.bot, who);
      if (!target) return { ok: false, code: 'no_player', reason: `视野里没有 ${who}` };
      return null;

  }

  async execute() {
  
    const bot = this.ctx.bot;
    const name = nameOf(this.args, ENTITY_KEYS);
    if (physicsStalled(this.ctx)) {
      throw new Error('身体动不了：服务器没给位置更新，物理未运行');
    }
    const target = findPlayerEntity(bot, name);
    if (!target) throw new Error(`视野里没有 ${name}`);
    const { goals } = require('mineflayer-pathfinder');
    const range = Math.max(1, Number(this.args.range || 3));
    const distance = bot.entity ? bot.entity.position.distanceTo(target.position) : null;
    log('nav', `follow ${name} 起始 ${positionOf(bot)}，距目标 `
      + `${distance === null ? '未知' : distance.toFixed(1)} 格，range ${range}`);
    if (distance !== null && distance <= range) {
      log('nav', `已在 ${range} 格内，跟随只在对方移动时生效`);
    }
  
    // 目标不动时停在原地是正常的，只看位置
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
      let asideAt = 0;
      while (!this.cancelled) {
        await new Promise((resolve) => setTimeout(resolve, 500));
        if (!bot || !bot.entity) break;
        if (!target.isValid) throw new Error(`${name} 不见了`);
        if (noPath >= 3) throw new Error(`跟不上 ${name}：找不到路`);
        // 挡住主人视线与放置方向：退到身后，之后恢复动态跟随
        if (blocksView(bot, target)) {
          if (Date.now() - asideAt >= AVOID_RETRY_MS) {
            stepAside(bot, target);
            asideAt = Date.now();
            log('nav', `follow ${name} 挡住视线，挪到身后`);
          }
        } else if (asideAt && Date.now() - asideAt >= AVOID_RESUME_MS) {
          asideAt = 0;
          bot.pathfinder.setGoal(new goals.GoalFollow(target, range), true);
          log('nav', `follow ${name} 恢复跟随`);
        }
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
    return { ok: true, data: {
      headline: `停止跟随 ${name}`,
      target: name,
      position: vecOf(bot.entity),
    } };
  }
}

class StopFollowOp extends Op {
  async execute() {
  
    haltPath(this.ctx.bot);
    return { ok: true, data: { headline: '停止跟随' } };
  }
}

module.exports = { GotoOp, GotoBlockOp, ExploreOp, FollowOp, StopFollowOp };
