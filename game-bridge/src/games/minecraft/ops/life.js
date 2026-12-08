'use strict';

/** 生存、姿态与社交类 op：睡、钓、吃、打、递东西、蹲、跳。 */

const Vec3 = require('vec3');
const {
  itemByName, findPlayerEntity, isEdible, waitForGoal, swingAt, nameOf, vecOf,
  ENTITY_KEYS, ITEM_KEYS,
} = require('../util');
const { compile, snapshotOf } = require('../wait');
const perception = require('../perception');
const { walkTo } = require('../navigation');
const {
  waitForGround, waitForAirborne, pause, goalsNear, standableAt,
  GESTURE_HOLD_MS, GESTURE_GAP_MS, MAX_GESTURE_COUNT,
} = require('../primitives');
const { Op } = require('../../../runtime/op');

// 拦着睡觉的敌对生物：只清床边这一圈，远处的够不着
const MONSTER_NAMES = /^(zombie|husk|drowned|skeleton|stray|spider|cave_spider|witch|pillager|vindicator|phantom|creeper|slime|magma_cube|zombie_villager)$/;
const MONSTER_RADIUS = 8;

// 近战范围与两次攻击的间隔
const ATTACK_RANGE = 16;
const ATTACK_REACH = 4;
const ATTACK_COOLDOWN_MS = 600;
// 挨打后多久内仍然转火攻击者
const HURT_TURN_MS = 3000;

// 打不动的生物：近战贴身只会送命，直接拒绝并给出方向
const UNMELEEABLE = {
  warden: 'warden 有 500 点生命与被感知就追的攻击性，近战打不动；先离开它的感知范围',
};

// 近战武器的类别优先级，同类里比材质；材质顺序按各自的伤害排
const WEAPON_KINDS = ['sword', 'axe', 'pickaxe', 'hoe', 'shovel'];
const MATERIAL_RANK = ['netherite', 'diamond', 'iron', 'stone', 'golden', 'wooden'];

// 爆炸类：挥完要退开等冷却，点燃后停手再退远
const EXPLOSIVE = new Set(['creeper']);
const BLAST_BACK_MS = 500;
const BLAST_FLEE_MS = 900;

/** 元数据里的布尔项；当前版本没有这个键时按 false。 */
function metadataFlag(bot, entity, key) {
  const table = (bot.registry && bot.registry.entitiesByName) || {};
  const keys = (table[entity.name] || {}).metadataKeys;
  const index = Array.isArray(keys) ? keys.indexOf(key) : -1;
  if (index < 0) return false;
  return Boolean((entity.metadata || {})[index]);
}

/** 朝目标反方向退一段，用控制状态，不走寻路。 */
async function backAway(bot, ms) {
  try {
    bot.setControlState('sprint', true);
    bot.setControlState('back', true);
  } catch (error) { /* 控制状态不可用 */ }
  await pause(ms);
  try {
    bot.setControlState('back', false);
    bot.setControlState('sprint', false);
  } catch (error) { /* 已断开 */ }
}

// 找床的扫描半径
const BED_SCAN = 32;

class SleepOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const bed = findFreeBed(bot);
    if (!bed) throw new Error(`32 格内没有床${bedBusyNote(bot)}`);
    const time = bot.time || {};
    const night = time.timeOfDay >= 12500 || time.timeOfDay <= 1000;
    if (!night && !bot.thunderState) throw new Error('现在不是夜晚');
    // 拦着睡的怪在走过去之前清掉
    const killed = await clearNearbyMonsters(bot, this.within(15000));
    if (killed) this.note(`清掉 ${killed} 只挡在床边的怪`);
    bot.pathfinder.setGoal(goalsNear(bed.position.x, bed.position.y, bed.position.z, 2));
    // 走不到跟前也照样试：够得着就能睡，寻路失败不该让整次过夜作废
    try {
      await waitForGoal(bot, this.within(12000));
    } catch (error) {
      if (bot.entity.position.distanceTo(bed.position) > 4.5) throw error;
    }
    try {
      await bot.sleep(bed);
    } catch (error) {
      const message = String((error && error.message) || error);
      if (/already sleeping/i.test(message)) throw new Error('已经在睡觉');
      if (/occupied|in use/i.test(message)) throw new Error('床被别人占着');
      if (/monster/i.test(message)) {
        // 清怪清在寻路前，走到跟前还被拦说明怪是新刷出来的
        throw new Error('床边又冒出了怪物，睡不了');
      }
      throw error;
    }
    // 睡下后等到醒来：天亮或被人叫醒，期间别的脚本不该动身体
    while (bot.isSleeping) {
      if (this.cancelled) throw new Error('已取消');
      if (this.remainingMs() <= 0) {
        return { ok: true, data: {
          headline: '还在睡，到时限没醒',
          position: vecOf(bot.entity),
          cleared: killed,
          sleeping: true,
        } };
      }
      await pause(500);
    }
    return { ok: true, data: {
      headline: killed ? `清掉 ${killed} 只怪后睡了一觉` : '睡了一觉，醒来了',
      position: vecOf(bot.entity),
      cleared: killed,
      sleeping: false,
    } };
  }
}

/** 最近一张没人占的床；都以有人占着时返回 null。 */
function findFreeBed(bot) {
  const beds = bot.findBlocks({
    matching: (candidate) => candidate && candidate.name.endsWith('_bed'),
    maxDistance: BED_SCAN,
    count: 8,
  }) || [];
  for (const position of beds) {
    const bed = bot.blockAt(position);
    if (!bed) continue;
    if (isBedOccupied(bed)) continue;
    return bed;
  }
  return null;
}

/** 床头或床尾被标记为 occupied 就算有人占。 */
function isBedOccupied(bed) {
  if (typeof bed.getProperties !== 'function') return false;
  const props = bed.getProperties() || {};
  return props.occupied === true || props.occupied === 'true';
}

/** 扫到了床但全被占时，把原因写进失败消息。 */
function bedBusyNote(bot) {
  const beds = bot.findBlocks({
    matching: (candidate) => candidate && candidate.name.endsWith('_bed'),
    maxDistance: BED_SCAN,
    count: 8,
  }) || [];
  if (!beds.length) return '';
  const free = beds.map((position) => bot.blockAt(position))
    .filter((bed) => bed && !isBedOccupied(bed));
  return free.length ? '' : '，扫到的几张床都被占着';
}

/** 打掉床边近处的敌对生物；返回清掉的只数。 */
async function clearNearbyMonsters(bot, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  let killed = 0;
  while (Date.now() < deadline) {
    const near = Object.values(bot.entities || {}).find((entity) => {
      if (!entity || entity === bot.entity || !entity.position || !entity.isValid) return false;
      if (!MONSTER_NAMES.test(String(entity.name || ''))) return false;
      return bot.entity.position.distanceTo(entity.position) <= MONSTER_RADIUS;
    });
    if (!near) break;
    try {
      await swingAt(bot, near);
      killed += 1;
      await new Promise((resolve) => setTimeout(resolve, 600));
    } catch (error) {
      break;
    }
  }
  return killed;
}

// 钓鱼水域：水平 5x5、深度 2
const FISH_AREA = 5;
const FISH_DEPTH = 2;
const FISH_SCAN = 32;

/** 静止水源方块；流动水不算。 */
function stillWater(block) {
  return Boolean(block) && block.name === 'water'
    && Number(block.metadata || 0) === 0;
}

/** 以水块为中心，水平 5x5 与向下 2 格都是静止水。 */
function waterAreaAt(bot, position) {
  const half = Math.floor(FISH_AREA / 2);
  for (let dx = -half; dx <= half; dx += 1) {
    for (let dz = -half; dz <= half; dz += 1) {
      const block = bot.blockAt(new Vec3(position.x + dx, position.y, position.z + dz));
      if (!stillWater(block)) return false;
    }
  }
  for (let dy = 1; dy <= FISH_DEPTH; dy += 1) {
    const block = bot.blockAt(new Vec3(position.x, position.y - dy, position.z));
    if (!stillWater(block)) return false;
  }
  return true;
}

/** 水域外一圈找能站人的岸；找不到返回 null。 */
function bankNear(bot, position) {
  for (let half = Math.floor(FISH_AREA / 2) + 1; half <= 6; half += 1) {
    for (let dx = -half; dx <= half; dx += 1) {
      for (let dz = -half; dz <= half; dz += 1) {
        if (Math.abs(dx) !== half && Math.abs(dz) !== half) continue;
        for (const dy of [0, 1]) {
          const point = new Vec3(position.x + dx, position.y + dy, position.z + dz);
          if (standableAt(bot, point)) return point;
        }
      }
    }
  }
  return null;
}

/** 最近的合格水域与岸边落脚点；找不到返回 null。 */
function findFishingSpot(bot) {
  const positions = bot.findBlocks({
    matching: (block) => stillWater(block),
    maxDistance: FISH_SCAN,
    count: 256,
  }) || [];
  for (const position of positions) {
    if (!waterAreaAt(bot, position)) continue;
    const bank = bankNear(bot, position);
    if (bank) return { water: position, bank };
  }
  return null;
}

class FishOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const rod = bot.inventory.items().find((item) => item.name === 'fishing_rod');
    if (!rod) throw new Error('背包里没有鱼竿');
    const spot = findFishingSpot(bot);
    if (!spot) {
      throw new Error(`${FISH_SCAN} 格内没有 ${FISH_AREA}x${FISH_AREA}、深 ${FISH_DEPTH} 的水域`);
    }
    const boat = bot.vehicle && /(^|_)(boat|raft)$/.test(bot.vehicle.name || '');
    if (boat) {
      const gap = bot.entity.position.distanceTo(spot.water);
      if (gap > 4) {
        throw new Error(`船离合格水域 ${Math.round(gap)} 格，先划过去或下船`);
      }
    } else if (bot.entity.position.distanceTo(spot.bank) > 4) {
      await walkTo(this.ctx, `钓鱼点 (${spot.bank.x}, ${spot.bank.y}, ${spot.bank.z})`,
                   goalsNear(spot.bank.x, spot.bank.y, spot.bank.z, 1),
                   this.within(15000));
      if (this.cancelled) throw new Error('已取消');
    }
    await bot.equip(rod, 'hand');
    await bot.lookAt(spot.water.offset(0.5, 0.5, 0.5), true);
    // bot.fish 没有超时，按本步预算收线
    const expired = Symbol('timeout');
    const caught = await Promise.race([
      bot.fish(),
      new Promise((resolve) => {
        const handle = setTimeout(() => resolve(expired), this.remainingMs());
        if (handle.unref) handle.unref();
      }),
    ]);
    if (caught === expired) {
      try { bot.activateItem(); } catch (error) { /* 已断开 */ }
      return { ok: true, data: {
        headline: '到时限没钓到，收了线',
        item: '', count: 0, timedOut: true,
      } };
    }
    return { ok: true, data: {
      headline: caught ? `钓到 ${caught.name}` : '钓上来一条鱼',
      item: caught ? caught.name : '',
      count: 1,
      timedOut: false,
    } };
  }
}

class EatOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const food = bot.inventory.items().find(isEdible);
    if (!food) throw new Error('背包里没有吃的');
    // 不饿时目标已经达成，不算失败：吃了也白吃，如实说吃饱了
    const mode = bot.game && bot.game.gameMode;
    if (mode !== 'creative' && typeof bot.food === 'number' && bot.food >= 20) {
      return { ok: true, data: {
        headline: `饥饿值 ${bot.food}/20，已经吃饱，不用吃`,
        item: '', food: bot.food, alreadyFull: true,
      } };
    }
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

/** 目标在给定距离内且还有效。 */
function inRange(bot, target, range) {
  return Boolean(target && target.isValid !== false && target.position
    && bot.entity && bot.entity.position
    && bot.entity.position.distanceTo(target.position) <= range);
}

/** 背包里最适合近战的那件：剑优先，同类里挑材质最高的，材质顺序按伤害排。 */
function bestWeapon(bot) {
  const items = (bot.inventory && bot.inventory.items()) || [];
  let best = null;
  for (const item of items) {
    const name = String(item.name || '');
    const kind = WEAPON_KINDS.findIndex((candidate) => name.endsWith(`_${candidate}`));
    if (kind < 0) continue;
    const material = MATERIAL_RANK.findIndex((candidate) => name.startsWith(`${candidate}_`));
    const rank = [kind, material < 0 ? MATERIAL_RANK.length : material];
    if (!best || rank[0] < best.rank[0]
        || (rank[0] === best.rank[0] && rank[1] < best.rank[1])) {
      best = { item, rank };
    }
  }
  return best ? best.item : null;
}

class AttackOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    let wanted = nameOf(this.args, ENTITY_KEYS);
    let autoTarget = null;
    // 不传名字时打最近的敌对生物；没有就返回空结果，不打断脚本
    if (!wanted) {
      const near = perception.hostilesNear(bot, ATTACK_RANGE)[0];
      if (!near) {
        return { ok: true, data: {
          headline: `附近 ${ATTACK_RANGE} 格内没有敌对生物`,
          target: '', hits: 0, switched: false, retreated: false,
          position: vecOf(bot.entity),
        } };
      }
      wanted = near.name;
      autoTarget = near.entity;
    }
    const weapon = bestWeapon(bot);
    let equipped = '';
    if (weapon && (!bot.heldItem || bot.heldItem.name !== weapon.name)) {
      await bot.equip(weapon, 'hand');
      equipped = weapon.name;
    }
    // 玩家实体的 name 恒为 'player'，先按 username 找人，再退回实体类型名
    let target = autoTarget
      || findPlayerEntity(bot, wanted)
      || Object.values(bot.entities).find(
        (entity) => entity !== bot.entity && entity.name === wanted);
    if (!target) throw new Error(`附近没有 ${wanted}`);
    const blocked = UNMELEEABLE[target.name];
    if (blocked) throw new Error(blocked);
    let switched = false;
    // 目标一开始就不在或超出索敌范围：先找近处的同类
    if (!inRange(bot, target, ATTACK_RANGE)) {
      const next = nearestSameKind(bot, wanted, target, ATTACK_RANGE);
      if (next) {
        target = next;
        switched = true;
      } else if (!target.position || target.isValid === false) {
        return { ok: true, data: {
          headline: `${wanted} 已经不在，附近也没有别的同类`,
          target: wanted, position: vecOf(bot.entity),
          switched: false, hits: 0,
        } };
      } else {
        const gap = bot.entity.position.distanceTo(target.position);
        throw new Error(`${wanted} 在 ${Math.round(gap)} 格，超过 ${ATTACK_RANGE} 格索敌范围`);
      }
    }
    let hits = 0;
    let fallen = false;
    let chased = false;
    let retreated = false;
    while (true) {
      if (this.cancelled) throw new Error('已取消');
      if (this.remainingMs() <= 0) break;
      // 挨打先转火：3 秒内有明确的敌对攻击者，就改打它
      const hurt = this.ctx.lastHurt;
      if (hurt && hurt.entity && Date.now() - hurt.at <= HURT_TURN_MS
          && hurt.entity !== target) {
        const threat = perception.hostilesNear(bot, ATTACK_RANGE)
          .find((item) => item.entity === hurt.entity);
        if (threat) {
          target = threat.entity;
          wanted = threat.name;
          switched = true;
        }
      }
      // 目标死了或跑出索敌范围：换同类，没有就结束
      if (!inRange(bot, target, ATTACK_RANGE)) {
        const next = nearestSameKind(bot, wanted, target, ATTACK_RANGE);
        if (!next) {
          fallen = target.isValid === false;
          break;
        }
        target = next;
        switched = true;
      }
      // 苦力怕已经点燃，留下只会挨炸，停手退开
      if (EXPLOSIVE.has(target.name) && metadataFlag(bot, target, 'is_ignited')) {
        await backAway(bot, BLAST_FLEE_MS);
        retreated = true;
        break;
      }
      // 在索敌范围内但够不着：走到近战距离
      if (!inRange(bot, target, ATTACK_REACH)) {
        chased = true;
        try {
          await walkTo(this.ctx, `追 ${wanted}`,
                       goalsNear(target.position.x, target.position.y, target.position.z, 2),
                       this.within(4000));
        } catch (error) {
          if (this.cancelled) throw new Error('已取消');
          break;
        }
        if (!inRange(bot, target, ATTACK_REACH)) continue;
      }
      try {
        await swingAt(bot, target);
        hits += 1;
      } catch (error) {
        const next = nearestSameKind(bot, wanted, target, ATTACK_RANGE);
        if (!next) {
          fallen = target.isValid === false;
          break;
        }
        target = next;
        switched = true;
        continue;
      }
      // 苦力怕挥完就退，别站在爆炸半径里等冷却
      if (EXPLOSIVE.has(target.name)) await backAway(bot, BLAST_BACK_MS);
      await pause(ATTACK_COOLDOWN_MS);
    }
    if (retreated) {
      return { ok: true, data: {
        headline: `${hits ? `打了 ${hits} 下，` : ''}苦力怕点燃了，退开了`,
        target: String(target.name || wanted),
        hits,
        switched,
        retreated: true,
        weapon: equipped,
        position: vecOf(bot.entity),
      } };
    }
    if (!hits && !fallen) {
      throw new Error(chased ? `追不上 ${wanted}` : `没能攻击 ${wanted}`);
    }
    return { ok: true, data: {
      headline: `${switched ? '换目标，' : ''}攻击 ${wanted} ${hits} 下`
        + `${fallen ? '，目标倒下' : ''}${equipped ? `，换上了 ${equipped}` : ''}`,
      target: String(target.name || wanted),
      hits,
      switched,
      weapon: equipped,
      position: vecOf(bot.entity),
    } };
  }
}

/** 同名的最近实体；玩家按 username 找，其余按实体类型名找。 */
function nearestSameKind(bot, wanted, exclude, maxDistance = ATTACK_RANGE) {
  const player = findPlayerEntity(bot, wanted);
  if (player && player !== exclude && inRange(bot, player, maxDistance)) {
    return player;
  }
  const centre = bot.entity && bot.entity.position;
  let best = null;
  for (const entity of Object.values(bot.entities || {})) {
    if (!entity || entity === bot.entity || entity === exclude) continue;
    if (entity.name !== wanted || !entity.position || entity.isValid === false) continue;
    const distance = centre ? centre.distanceTo(entity.position) : 0;
    if (maxDistance && distance > maxDistance) continue;
    if (!best || distance < best.distance) best = { entity, distance };
  }
  return best ? best.entity : null;
}

class GiveToPlayerOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const who = nameOf(this.args, ENTITY_KEYS);
    if (!who) throw new Error('缺少玩家名');
    const target = findPlayerEntity(bot, who);
    if (!target) throw new Error(`附近没有 ${who}`);
    const wanted = nameOf(this.args, 'item', ITEM_KEYS);
    const item = itemByName(bot, wanted);
    if (!item) throw new Error(`背包里没有 ${wanted}`);
    const amount = Number(this.args.count || 0);
    const count = Math.min(item.count, amount > 0 ? amount : item.count);
    const gap = bot.entity.position.distanceTo(target.position);
    if (gap > 32) throw new Error(`离 ${who} 太远（${Math.round(gap)} 格）`);
    if (gap > 1.5) {
      bot.pathfinder.setGoal(goalsNear(target.position.x, target.position.y, target.position.z, 1));
      await waitForGoal(bot, this.within(20000));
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
    const timeout = this.within(Number(this.args.timeoutMs || 15000));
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
      const span = timeout >= 1000
        ? `${Math.round(timeout / 1000)} 秒` : `${Math.round(timeout)} 毫秒`;
      throw new Error(`${span}内没等到：${wanted}；`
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

