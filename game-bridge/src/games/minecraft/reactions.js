'use strict';

/** 本地反应层：不经过模型，跟随物理 tick 处置；脚本占用身体时整层静默，不出手也不上报。 */

const { isEdible, LOW_OXYGEN } = require('./util');
const { hostilesNear, armorState } = require('./perception');
const { goalsNear } = require('./primitives');
const { Movements } = require('mineflayer-pathfinder');
const Vec3 = require('vec3');
const { abortRunning, runningScript, settleBody } = require('./running');
const { call } = require('./ops');

// 相邻两次同一反应的冷却，避免抖动式重复触发
const REACTION_COOLDOWN_MS = 800;

// 迎战限时：打不完就收尾，把身体让回脚本
const ATTACK_HOLD_MS = 6000;

const OWNER_HURT_WINDOW_MS = 5000;

const DEFEND_COOLDOWN_MS = 2000;

const FALLING_BLOCKS = ('sand gravel concrete_powder anvil pointed_dripstone').split(' ');
const FIRE_BLOCKS = ('lava fire soul_fire magma_block campfire soul_campfire').split(' ');
const AIR_NAMES = new Set(['air', 'cave_air', 'void_air']);

const SHORE_RADIUS = 24;
const SURFACE_HOLD_MS = 1000;
const SURFACE_STALL_MS = 2500;

// 先试远的内陆格，站不住再退近的
const SHORE_INLAND_MIN = 1;
const SHORE_INLAND_MAX = 2;

// 手里的武器与身上的护甲决定迎战还是撤
const WEAPON = /_(sword|axe)$/;

function createReactions(ctx) {
  let timer = null;
  let boundBot = null;
  let lastAt = {};
  let ownerHurt = null;
  let defendGoal = null;
  let attackBusy = false;
  let surfaceGoal = null;
  let surfaceSince = 0;
  let surfaceFrom = null;

  /** 反应冷却：同一反应在窗口内只触发一次，避免周期性抖动。 */
  function cooled(name, now, windowMs) {
    const last = lastAt[name] || 0;
    if (now - last < (windowMs || REACTION_COOLDOWN_MS)) return false;
    lastAt[name] = now;
    return true;
  }

  /** 脚本占用身体。 */
  function scriptBusy() {
    return Boolean(runningScript(ctx));
  }

  /** 推一条 reaction，收尾说明身体做了什么。 */
  function report(payload, acted) {
    ctx.emit('reaction', { ...payload, headline: `${payload.headline}；${acted}` });
  }

  function blockNameAt(offset) {
    const bot = ctx.bot;
    if (!bot || !bot.entity) return 'air';
    const base = bot.entity.position;
    const position = offset ? base.offset(offset[0], offset[1], offset[2]) : base;
    const block = bot.blockAt(position);
    return block && block.name ? block.name : 'air';
  }

  function equippedItem() {
    const bot = ctx.bot;
    if (!bot || !bot.entity || !bot.entity.equipment) return null;
    const held = bot.entity.equipment[0];
    if (!held) return null;
    return { name: held.name || '', count: 1 };
  }

  // 低血时优先喝药：效果按恢复量从即时到持续排，有哪瓶喝哪瓶
  const POTION_EFFECTS = ['instant_health', 'regeneration', 'absorption'];

  /** 掉进岩浆：有水源就在脚下浇一桶，没有只好先跑。 */
  function rescueFromLava(bot) {
    const bucket = bot.inventory && bot.inventory.items()
      .find((item) => item.name === 'water_bucket');
    if (!bucket) return;
    Promise.resolve(bot.equip(bucket, 'hand'))
      .then(() => bot.lookAt(bot.entity.position.offset(0, -1.6, 0), true))
      .then(() => bot.activateItem())
      .catch(() => {});
  }

  /** 站得住：不挡路的方块算空位，水不算。 */
  function standable(block) {
    if (!block) return false;
    if (AIR_NAMES.has(block.name)) return true;
    return block.boundingBox === 'empty' && !block.name.includes('water');
  }

  /** 最近的岸：实心方块且上方两格站得住；找不到返回 null。 */
  function nearestShore(bot, radius = SHORE_RADIUS) {
    if (!bot || !bot.entity || typeof bot.findBlocks !== 'function') return null;
    const here = bot.entity.position;
    const positions = bot.findBlocks({
      // 预筛区块调色板时方块没有坐标，这里不能读坐标
      matching: (block) => Boolean(block) && block.boundingBox === 'block',
      maxDistance: radius,
      count: 128,
    }) || [];
    let best = null;
    for (const position of positions) {
      const block = bot.blockAt(position);
      if (!block || block.boundingBox !== 'block') continue;
      const feet = bot.blockAt(position.offset(0, 1, 0));
      const head = bot.blockAt(position.offset(0, 2, 0));
      if (!standable(feet) || !standable(head)) continue;
      const distance = here.distanceTo(position);
      if (!best || distance < best.distance) best = { position, distance };
    }
    return best;
  }

  /** 落脚点：从岸块朝内陆推 1~2 格，取站人的那一层。 */
  function inlandSpot(bot, shore) {
    const shoreAt = shore.position;
    const here = bot.entity.position;
    const standY = shoreAt.y + 1;
    // 从水朝岸的方向取反是朝内陆；水平重合时随便挑一边
    const dx = Math.sign(shoreAt.x - here.x) || (Math.random() < 0.5 ? 1 : -1);
    const dz = Math.sign(shoreAt.z - here.z) || 0;
    const usable = (x, y, z) => {
      const below = bot.blockAt(new Vec3(x, y - 1, z));
      const feet = bot.blockAt(new Vec3(x, y, z));
      const head = bot.blockAt(new Vec3(x, y + 1, z));
      return Boolean(below) && below.boundingBox === 'block'
        && standable(feet) && standable(head);
    };
    for (let step = SHORE_INLAND_MAX; step >= SHORE_INLAND_MIN; step -= 1) {
      const x = shoreAt.x + dx * step;
      const z = shoreAt.z + dz * step;
      // 内陆地面可能高差一格
      for (const y of [standY, standY + 1, standY - 1]) {
        if (usable(x, y, z)) return new Vec3(x, y, z);
      }
    }
    return new Vec3(shoreAt.x, standY, shoreAt.z);
  }

  /** 溺水逃生用：默认配置在水里规划不出横向路径。 */
  function applySwimMovements(bot) {
    if (!bot.pathfinder || typeof bot.pathfinder.setMovements !== 'function') return;
    try {
      const movements = new Movements(bot);
      movements.allowFreeMotion = true;
      movements.liquidCost = 1;
      movements.canDig = false;
      movements.allow1by1towers = false;
      movements.allowParkour = false;
      bot.pathfinder.setMovements(movements);
    } catch (error) { /* 注册表缺失时沿用现有配置 */ }
  }

  /** 快没气了：上浮，并游向最近的岸。 */
  function surface(bot) {
    const shore = nearestShore(bot);
    try {
      if (shore && bot.pathfinder) {
        const at = inlandSpot(bot, shore);
        const pending = bot.pathfinder.goal && surfaceGoal
          && surfaceGoal.distanceTo(at) < 2;
        if (!pending) {
          surfaceGoal = at.clone();
          applySwimMovements(bot);
          bot.pathfinder.setGoal(goalsNear(at.x, at.y, at.z, 0));
          surfaceSince = Date.now();
          surfaceFrom = { x: bot.entity.position.x, z: bot.entity.position.z };
        }
      }
      // 规划不出路或规划了但没挪动，都靠硬游脱困
      if (!shore || !advancing(bot)) nudgeToShore(bot);
      bot.setControlState('jump', true);
      const timer = setTimeout(() => {
        try { bot.setControlState('jump', false); } catch (error) { /* 已断开 */ }
      }, SURFACE_HOLD_MS);
      if (timer.unref) timer.unref();
    } catch (error) { /* 控制状态在断开后不可用 */ }
  }

  /** 相对上次记录有没有横向挪动。 */
  function advancing(bot) {
    if (!surfaceFrom) return false;
    return Math.hypot(bot.entity.position.x - surfaceFrom.x,
      bot.entity.position.z - surfaceFrom.z) > 1.5;
  }

  /** 横向没进展就朝四周硬游一段。 */
  function nudgeToShore(bot) {
    if (!surfaceFrom || advancing(bot)) {
      surfaceFrom = { x: bot.entity.position.x, z: bot.entity.position.z };
      surfaceSince = Date.now();
      return;
    }
    if (Date.now() - surfaceSince < SURFACE_STALL_MS) return;
    try {
      bot.setControlState('sprint', true);
      bot.setControlState('forward', true);
    } catch (error) { /* 控制状态不可用 */ }
    setTimeout(() => {
      try {
        bot.setControlState('forward', false);
        bot.setControlState('sprint', false);
      } catch (error) { /* 已断开 */ }
    }, 1200);
    surfaceSince = Date.now();
  }
  /** 后退一段：浇灭岩浆后离开原地。 */
  function retreat(bot) {
    bot.setControlState('sprint', true);
    bot.setControlState('back', true);
    setTimeout(() => {
      try {
        bot.setControlState('back', false);
        bot.setControlState('sprint', false);
      } catch (error) { /* 已断开 */ }
    }, 700);
  }

  /** 往前冲一段：踩到火、头顶落石时离开原地。 */
  function stepAway(bot, holdMs) {
    try {
      bot.setControlState('sprint', true);
      bot.setControlState('forward', true);
      setTimeout(() => {
        try {
          bot.setControlState('forward', false);
          bot.setControlState('sprint', false);
        } catch (error) { /* 已断开 */ }
      }, holdMs);
    } catch (error) { /* 控制状态在断开后不可用 */ }
  }

  /** 主人挨打时，有武器或护甲、血够才赶过去；难缠的生物由 attack 自己特判。 */
  function canFight(bot) {
    if ((bot.health || 0) <= 8) return false;
    const hand = bot.heldItem;
    const armed = Boolean(hand && WEAPON.test(hand.name || ''));
    const armored = Object.values(armorState(bot)).some(Boolean);
    return armed || armored;
  }

  /** 脚本在跑时也要立刻处置的项：会要命的那几种。 */
  function fatalNow(bot) {
    const inDanger = blockNameAt(null);
    const above = blockNameAt([0, 1, 0]);
    if (inDanger.includes('lava') || above.includes('lava')) return true;
    if (typeof bot.oxygenLevel === 'number' && bot.oxygenLevel <= LOW_OXYGEN
        && (bot.entity.isInWater || inDanger.includes('water'))) return true;
    return FIRE_BLOCKS.includes(inDanger) || FIRE_BLOCKS.includes(above);
  }

  function react() {
    const bot = ctx.bot;
    if (!bot || !bot.entity || !ctx.state) return;
    if (scriptBusy() && !fatalNow(bot)) return;
    try {
      reactNow(bot);
    } catch (error) { /* 反应层出错不能拖停物理 tick */ }
  }

  function reactNow(bot) {
    const now = Date.now();

    const inDanger = blockNameAt(null);
    const above = blockNameAt([0, 1, 0]);

    if (inDanger.includes('lava') || above.includes('lava')) {
      if (cooled('lava', now)) {
        abortRunning(ctx, '掉进岩浆');
        rescueFromLava(bot);
        retreat(bot);
        report({
          headline: '掉进岩浆了', act: 'escape_lava', urgent: true, key: 'reaction:lava',
        }, '浇灭并后撤了');
      }
      return;
    }

    // 快没气了先浮上去，同时游向最近的岸
    if (typeof bot.oxygenLevel === 'number' && bot.oxygenLevel <= LOW_OXYGEN
        && (bot.entity.isInWater || inDanger.includes('water'))) {
      if (cooled('drown', now, SURFACE_HOLD_MS)) {
        abortRunning(ctx, '快溺水');
        surface(bot);
        report({
          headline: '快没气了', act: 'surface', urgent: true, key: 'reaction:drown',
        }, '先浮上去，朝最近的岸游了');
      }
      return;
    }

    const close = hostilesNear(bot, 5)[0];

    if (FIRE_BLOCKS.includes(inDanger) || FIRE_BLOCKS.includes(above)) {
      if (cooled('fire', now)) {
        abortRunning(ctx, '踩到火');
        stepAway(bot, 600);
        report({
          headline: `踩到${inDanger}`, act: 'escape_fire', key: 'reaction:fire',
        }, '往前挪开了');
      }
      return;
    }

    if (FALLING_BLOCKS.some((name) => above.includes(name))) {
      if (cooled('falling', now)) {
        settleBody(ctx);
        stepAway(bot, 500);
        report({
          headline: `头顶有${above}`, act: 'escape_falling', key: 'reaction:falling',
        }, '往前挪开了');
      }
      return;
    }

    // 怪贴脸直接反击
    if (close) {
      if (!attackBusy && cooled('hostile', now)) {
        attackBusy = true;
        call(ctx, 'attack', {}, { timeoutMs: ATTACK_HOLD_MS })
          .catch(() => {})
          .finally(() => { attackBusy = false; });
        report({
          headline: `${close.name} 靠过来了`, act: 'fight', key: 'reaction:fight',
        }, '主动迎战');
      }
      return;
    }

    if (typeof bot.health === 'number' && bot.health <= 8 && bot.autoBuff) {
      const effect = POTION_EFFECTS.find((name) => {
        try { return bot.autoBuff.hasItemForBuff(name, false); } catch (error) { return false; }
      });
      if (effect && cooled('potion', now)) {
        settleBody(ctx);
        bot.autoBuff.applyEffectsToSelf(effect).catch(() => {});
        report({
          headline: `血量太低，背包里有${effect}`, act: 'potion', key: 'reaction:potion',
        }, '喝了一瓶');
        return;
      }
    }

    if (typeof bot.health === 'number' && bot.health <= 6) {
      const item = bot.inventory && bot.inventory.items().find(isEdible);
      const held = equippedItem();
      const edible = item || (held && isEdible(held) ? held : null);
      if (edible && cooled('eat', now)) {
        settleBody(ctx);
        const eat = held && held === edible
          ? bot.consume().catch(() => {})
          : bot.equip(edible, 'hand').then(() => bot.consume()).catch(() => {});
        Promise.resolve(eat).then(() => {
          if (ctx.state) ctx.state.health = bot.health;
          report({
            headline: '血量太低', act: 'eat', key: 'reaction:eat',
          }, '吃了点东西');
        });
      }
      return;
    }

    // 自己被打不再转身回击，是否还手交给模型；这一步只在主人挨打时赶过去
    defendOwner();
  }

  function defendOwner() {
    const bot = ctx.bot;
    const now = Date.now();
    if (!ownerHurt || now - ownerHurt.at > OWNER_HURT_WINDOW_MS) {
      ownerHurt = null;
      defendGoal = null;
      return;
    }
    const record = bot.players && bot.players[ownerHurt.name];
    const ownerEntity = record && record.entity;
    if (!ownerEntity || !ownerEntity.position) return;
    const target = hostilesNear(bot, 5, ownerEntity)[0];
    if (!target || !target.entity.position) return;
    if (!canFight(bot)) return;
    if (!cooled('defend', now, DEFEND_COOLDOWN_MS)) return;
    const at = target.entity.position;
    if (defendGoal && defendGoal.distanceTo(at) < 2) return;
    defendGoal = at.clone();
    settleBody(ctx);
    if (bot.pathfinder) bot.pathfinder.setGoal(goalsNear(at.x, at.y, at.z, 3));
    report({
      headline: `${ownerHurt.name} 在挨打，${target.name} 就在旁边`,
      act: 'defend_owner', key: 'reaction:defend',
    }, '赶过去了');
  }

  /** 反应层挂在物理 tick 上，20 tick/s。定时器兜底服务端 tick 暂停时仍能检查。 */
  function start() {
    stop();
    const bot = ctx.bot;
    if (bot) {
      boundBot = bot;
      bot.on('physicsTick', react);
    }
    timer = setInterval(react, 1000);
    if (timer.unref) timer.unref();
  }

  function stop() {
    if (boundBot) {
      try { boundBot.removeListener('physicsTick', react); } catch (error) { /* 已断开 */ }
      boundBot = null;
    }
    if (timer) {
      clearInterval(timer);
      timer = null;
    }
    lastAt = {};
    ownerHurt = null;
    defendGoal = null;
    surfaceGoal = null;
    surfaceSince = 0;
    surfaceFrom = null;
  }

  return {
    start,
    stop,
    /** 记下挨打的玩家；owner_names 为空时所有人都算。 */
    noteOwnerHurt(name) {
      const owners = (ctx.settings && ctx.settings.owner_names) || [];
      const wanted = String(name || '').toLowerCase();
      const isOwner = !owners.length
        || owners.some((owner) => String(owner).toLowerCase() === wanted);
      if (!isOwner) return;
      ownerHurt = { name, at: Date.now() };
    },
  };
}

module.exports = { createReactions };


