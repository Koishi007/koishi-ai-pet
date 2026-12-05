'use strict';

/** 生存、姿态与社交类 op：睡、钓、吃、打、递东西、蹲、跳。 */

const {
  itemByName, findPlayerEntity, isEdible, waitForGoal, swingAt, nameOf, vecOf,
  ENTITY_KEYS, ITEM_KEYS,
} = require('../util');
const { compile, snapshotOf } = require('../wait');
const perception = require('../perception');
const {
  waitForGround, waitForAirborne, pause, goalsNear,
  GESTURE_HOLD_MS, GESTURE_GAP_MS, MAX_GESTURE_COUNT,
} = require('../primitives');
const { Op } = require('../../../runtime/op');

class SleepOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const bed = bot.findBlock({
      matching: (candidate) => candidate && candidate.name.endsWith('_bed'),
      maxDistance: 32,
    });
    if (!bed) throw new Error('32 格内没有床');
    const time = bot.time || {};
    const night = time.timeOfDay >= 12500 || time.timeOfDay <= 1000;
    if (!night && !bot.thunderState) throw new Error('现在不是夜晚，睡不了；等天黑再睡');
    bot.pathfinder.setGoal(goalsNear(bed.position.x, bed.position.y, bed.position.z, 2));
    await waitForGoal(bot, 20000);
    try {
      await bot.sleep(bed);
    } catch (error) {
      const message = String((error && error.message) || error);
      if (/already sleeping/i.test(message)) throw new Error('已经在睡觉');
      if (/monster/i.test(message)) throw new Error('附近有怪物，睡不了；先清掉再睡');
      if (/occupied|in use/i.test(message)) throw new Error('床被别人占着');
      throw error;
    }
    return { ok: true, data: { headline: '睡下了', position: vecOf(bot.entity) } };
  }
}

class FishOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const rod = bot.inventory.items().find((item) => item.name === 'fishing_rod');
    if (!rod) throw new Error('背包里没有鱼竿');
    await bot.equip(rod, 'hand');
    const caught = await bot.fish();
    return { ok: true, data: {
      headline: caught ? `钓到 ${caught.name}` : '钓上来一条鱼',
      item: caught ? caught.name : '',
      count: 1,
    } };
  }
}

class EatOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const food = bot.inventory.items().find(isEdible);
    if (!food) throw new Error('背包里没有吃的');
    await bot.equip(food, 'hand');
    await bot.consume();
    if (this.ctx.state) {
      this.ctx.state.food = bot.food;
      this.ctx.state.inventory = perception.snapshotInventory(bot);
    }
    return { ok: true, data: {
      headline: `吃了 ${food.name}，饥饿 ${bot.food}/20`,
      item: food.name,
      food: bot.food,
    } };
  }
}

class AttackOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const wanted = nameOf(this.args, ENTITY_KEYS);
    // 玩家实体的 name 恒为 'player'，先按 username 找人，再退回实体类型名
    const target = findPlayerEntity(bot, wanted)
      || Object.values(bot.entities).find(
        (entity) => entity !== bot.entity && entity.name === wanted);
    if (!target) throw new Error(`附近没有 ${wanted}`);
    await swingAt(bot, target);
    return { ok: true, data: {
      headline: `攻击了 ${wanted}`,
      target: wanted,
      position: vecOf(target),
    } };
  }
}

class GiveToPlayerOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const who = nameOf(this.args, ENTITY_KEYS);
    if (!who) throw new Error('要递给谁，用 name 指定玩家');
    const target = findPlayerEntity(bot, who);
    if (!target) throw new Error(`附近没有 ${who}`);
    const wanted = nameOf(this.args, 'item', ITEM_KEYS);
    const item = itemByName(bot, wanted);
    if (!item) throw new Error(`背包里没有 ${wanted}`);
    const amount = Number(this.args.count || 0);
    const count = Math.min(item.count, amount > 0 ? amount : item.count);
    const gap = bot.entity.position.distanceTo(target.position);
    if (gap > 32) throw new Error(`离 ${who} 太远（${Math.round(gap)} 格），先走过去`);
    if (gap > 1.5) {
      bot.pathfinder.setGoal(goalsNear(target.position.x, target.position.y, target.position.z, 1));
      await waitForGoal(bot, 20000);
    }
    if (this.cancelled) throw new Error('已取消');
    await bot.lookAt(target.position.offset(0, 0.5, 0), true);
    await bot.toss(item.type, null, count);
    if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
    const left = itemByName(bot, item.name);
    return { ok: true, data: {
      headline: `把 ${item.name}×${count} 丢到 ${who} 脚边，背包里还剩 ${left ? left.count : 0}`,
      target: who,
      item: item.name,
      count, remaining: left ? left.count : 0,
    } };
  }
}

class SneakOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const count = Math.min(MAX_GESTURE_COUNT, Math.max(1, Number(this.args.count || 3)));
    let done = 0;
    try {
      for (let i = 0; i < count; i += 1) {
        if (this.cancelled) break;
        bot.setControlState('sneak', true);
        await pause(GESTURE_HOLD_MS);
        bot.setControlState('sneak', false);
        done += 1;
        await pause(GESTURE_GAP_MS);
      }
    } finally {
      try { bot.setControlState('sneak', false); } catch (error) { /* 已断开 */ }
    }
    if (!done) throw new Error('已取消');
    return { ok: true, data: { headline: `蹲起 ${done} 次`, count: done, position: vecOf(bot.entity) } };
  }
}

class JumpOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const count = Math.min(MAX_GESTURE_COUNT, Math.max(1, Number(this.args.count || 3)));
    let done = 0;
    let stopReason = '';
    try {
      for (let i = 0; i < count; i += 1) {
        if (this.cancelled) { stopReason = '已取消'; break; }
        await waitForGround(bot, 1500);
        bot.setControlState('jump', true);
        const airborne = await waitForAirborne(bot, 600);
        bot.setControlState('jump', false);
        if (!airborne) {
          stopReason = '跳不起来：头顶被挡住或物理没在跑';
          break;
        }
        done += 1;
        await waitForGround(bot, 2000);
      }
    } finally {
      try { bot.setControlState('jump', false); } catch (error) { /* 已断开 */ }
    }
    if (!done) throw new Error(stopReason || '一次也没跳起来');
    return { ok: true, data: {
      headline: `跳了 ${done} 次${stopReason ? `，后面停住：${stopReason}` : ''}`,
      count: done,
      position: vecOf(bot.entity),
    } };
  }
}

/** 等一组条件成立：任一满足即返回，全不满足则等到超时。 */
class WaitOp extends Op {
  async execute() {
  
    const ctx = this.ctx;
    const anyMode = String(this.args.mode || 'any') === 'any';
    const until = Array.isArray(this.args.until) ? this.args.until
      : (this.args.until ? [this.args.until] : []);
    if (!until.length) throw new Error('wait 要至少给一个条件：until: [{type:"health", min:16}]');
    const compiled = [];
    for (const condition of until) {
      const one = compile(condition);
      if (!one.ok) throw new Error(one.reason);
      compiled.push(one);
    }
    const timeout = Number(this.args.timeoutMs || 15000);
    const poll = Number(this.args.intervalMs || 200);
    const wanted = compiled.map((item) => item.text).join(anyMode ? ' 或 ' : ' 且 ');
    let snap = snapshotOf(ctx);
    let met = [];
    const satisfied = () => {
      const result = compiled.map((item) => item.check(snap));
      met = compiled.filter((item, index) => result[index]).map((item) => item.text);
      return anyMode ? met.length > 0 : met.length === compiled.length;
    };
    const deadline = Date.now() + Math.max(0, timeout);
    while (Date.now() < deadline) {
      if (this.cancelled) throw new Error('已取消');
      snap = snapshotOf(ctx);
      if (satisfied()) break;
      await new Promise((resolve) => {
        const handle = setTimeout(resolve, poll);
        if (handle.unref) handle.unref();
      });
    }
    snap = snapshotOf(ctx);
    if (!satisfied()) {
      throw new Error(`${Math.round(timeout / 1000)} 秒内没等到：${wanted}；`
        + `现在是血量 ${snap.health}、饱食度 ${snap.food}、背包 ${Object.keys(snap.inventory).length} 种`);
    }
    return { ok: true, data: {
      headline: `等到了：${met.join('、')}`,
      met,
      wanted,
      health: snap.health,
      food: snap.food,
      position: vecOf({ position: ctx.bot.entity.position }),
    } };
  }
}

module.exports = { SleepOp, FishOp, EatOp, AttackOp, GiveToPlayerOp, SneakOp, JumpOp, WaitOp };
