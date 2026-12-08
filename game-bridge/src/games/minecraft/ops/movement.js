'use strict';

/** 移动类 op：寻路、探索与跟随。 */

const {
  walkTo, positionOf, watchProgress, blocksView, stepAside, bearingName,
  STALL_MS, STALL_EPSILON, AVOID_RETRY_MS, AVOID_RESUME_MS,
  EXPLORE_SEGMENT, EXPLORE_MAX, EXPLORE_SEGMENT_TIMEOUT_MS,
} = require('../navigation');
const {
  findNearestBlock, findPlayerEntity, unknownBlock, physicsStalled, haltPath, vecOf,
  nameOf, ENTITY_KEYS, notFoundResult, TREE_BLOCK, treeLike,
} = require('../util');
const { point } = require('../structures');
const { goalsNear, goalsFor, dismountVehicle } = require('../primitives');
const { log } = require('../../../log');
const { Op } = require('../../../runtime/op');

class GotoOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const missed = notFoundResult(this.args);
    if (missed) return missed;
    const range = Number(this.args.range || 1);
    const target = point(this.args);
    // 已经在目标范围内：不发寻路，回执要说明没有移动
    if (bot.entity.position.distanceTo(target) <= range) {
      return { ok: true, data: {
        headline: `已经在 (${target.x}, ${target.y}, ${target.z})，没有移动`,
        position: vecOf({ position: target }),
        already: true,
      } };
    }
    await walkTo(this.ctx, `goto (${target.x}, ${target.y}, ${target.z})`,
                 goalsFor(bot, target.x, target.y, target.z, range),
                 this.within(Number(this.args.timeoutMs || this.remainingMs())));
    if (this.cancelled) throw new Error('已取消');
    return { ok: true, data: {
      headline: `走到 (${target.x}, ${target.y}, ${target.z})`,
      position: vecOf({ position: target }),
      already: false,
    } };
  }
}

class GotoBlockOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const missed = notFoundResult(this.args);
    if (missed) return missed;
    // 允许直接把 find_blocks 的结果传进来，省一次查找
    if (this.args.position) {
      const target = point(this.args);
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
    let block;
    if (TREE_BLOCK.test(wanted)) {
      // 建筑也用同名木头，没有树就不走
      const positions = bot.findBlocks({
        matching: (candidate) => candidate && candidate.name === wanted,
        maxDistance: distance,
        count: 32,
      }) || [];
      block = positions.map((position) => bot.blockAt(position))
        .find((candidate) => candidate && treeLike(bot, candidate));
      if (!block) throw new Error(`${distance} 格内没有树，${wanted} 的那块可能是建筑`);
    } else {
      block = findNearestBlock(bot, wanted, distance);
      if (!block) throw new Error(`${distance} 格内没找到 ${wanted}`);
    }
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

// 可骑乘的实体：船、木筏、矿车与可骑动物
const VEHICLE_NAME = /(^|_)(boat|raft|minecart|horse|donkey|mule|pig|strider|llama|camel)$/;

/** 实体名是否匹配载具名；wanted 为空时按内置名单。 */
function isVehicle(entity, wanted) {
  if (!entity || !entity.name) return false;
  if (!wanted) return VEHICLE_NAME.test(entity.name);
  return entity.name === wanted || entity.name.endsWith(`_${wanted}`)
    || entity.name.includes(wanted);
}

// 船、木筏与骆驼有两个座位，其余载具只坐一人
const TWO_SEAT_VEHICLE = /(^|_)(boat|raft|camel)$/;

function seatCount(name) {
  return TWO_SEAT_VEHICLE.test(name) ? 2 : 1;
}

/** 乘客数少于座位数才算有空位。 */
function hasFreeSeat(entity) {
  const taken = Array.isArray(entity.passengers) ? entity.passengers.length : 0;
  return taken < seatCount(entity.name || '');
}

function vehiclesNear(bot, wanted, radius) {
  const here = bot.entity.position;
  return Object.values(bot.entities || {})
    .filter((entity) => entity && entity !== bot.entity && entity.position)
    .filter((entity) => isVehicle(entity, wanted)
      && here.distanceTo(entity.position) <= radius)
    .sort((left, right) => here.distanceTo(left.position)
      - here.distanceTo(right.position));
}

/** 先找 8 格内，再扩到 32 格；优先挑还有空位的。 */
function nearestVehicle(bot, wanted) {
  const near = vehiclesNear(bot, wanted, 8);
  const list = near.length ? near : vehiclesNear(bot, wanted, 32);
  return list.find(hasFreeSeat) || list[0] || null;
}

/** 发一次上车交互，等服务器把乘客状态同步回来。 */
function waitMount(bot, vehicle) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      cleanup();
      reject(new Error(`没能坐上 ${vehicle.name || '载具'}`));
    }, 3000);
    const onMount = () => { cleanup(); resolve(); };
    const cleanup = () => {
      clearTimeout(timer);
      bot.removeListener('mount', onMount);
    };
    bot.once('mount', onMount);
    bot.mount(vehicle);
  });
}

class MountOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    if (bot.vehicle) {
      return { ok: true, data: {
        headline: `已经坐在 ${bot.vehicle.name || '载具'} 上`,
        vehicle: bot.vehicle.name || '',
        position: vecOf(bot.entity),
      } };
    }
    const wanted = nameOf(this.args);
    const vehicle = nearestVehicle(bot, wanted);
    if (!vehicle) {
      throw new Error(wanted
        ? `32 格内没有 ${wanted}`
        : '32 格内没有可乘坐的载具');
    }
    if (!hasFreeSeat(vehicle)) {
      throw new Error(`${vehicle.name || '载具'} 已经坐满，换一个`);
    }
    if (bot.entity.position.distanceTo(vehicle.position) > 3) {
      await walkTo(this.ctx, `载具 ${vehicle.name}`,
                   goalsNear(vehicle.position.x, vehicle.position.y, vehicle.position.z, 2),
                   this.within(20000));
      if (this.cancelled) throw new Error('已取消');
    }
    await waitMount(bot, vehicle);
    return { ok: true, data: {
      headline: `坐上了 ${vehicle.name || '载具'}`,
      vehicle: vehicle.name || '',
      position: vecOf(bot.entity),
    } };
  }
}

class DismountOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const name = await dismountVehicle(bot);
    if (!name) {
      return { ok: true, data: {
        headline: '没有坐在载具上',
        vehicle: '',
        position: vecOf(bot.entity),
      } };
    }
    return { ok: true, data: {
      headline: `从 ${name} 上下来了`,
      vehicle: name,
      position: vecOf(bot.entity),
    } };
  }
}

module.exports = {
  GotoOp, GotoBlockOp, ExploreOp, FollowOp, StopFollowOp, MountOp, DismountOp,
};
