'use strict';

/** 本地反应层：不经过模型，跟随物理 tick 处置；更高层的决策仍归模型。 */

const { isEdible, swingAt } = require('./util');
const { hostilesNear } = require('./perception');
const { goalsNear } = require('./primitives');

// 相邻两次同一反应的冷却，避免抖动式重复触发
const REACTION_COOLDOWN_MS = 800;

// 受击后多少毫秒内自动反击攻击者
const RETALIATE_WINDOW_MS = 2000;

// 主人挨打后多少毫秒内继续替他出手
const OWNER_HURT_WINDOW_MS = 5000;

// 赶去支援的冷却：路上不重复下寻路目标
const DEFEND_COOLDOWN_MS = 2000;

const FALLING_BLOCKS = ('sand gravel concrete_powder anvil pointed_dripstone').split(' ');
const FIRE_BLOCKS = ('lava fire soul_fire magma_block campfire soul_campfire').split(' ');

// 无论如何都不上身肉搏的怪：爆炸、秒杀、远程
const FLEE_ONLY = new Set(['creeper', 'warden', 'ravager', 'ghast', 'blaze']);

// 手里的武器与身上的护甲决定迎战还是撤
const WEAPON = /_(sword|axe)$/;
const ARMOR_SLOTS = [1, 2, 3, 4];

function createReactions(ctx) {
  let timer = null;
  let boundBot = null;
  let lastAt = {};
  let attacker = null;
  let speaker = null;
  let ownerHurt = null;

  /** 反应冷却：同一反应在窗口内只触发一次，避免周期性抖动。 */
  function cooled(name, now, windowMs) {
    const last = lastAt[name] || 0;
    if (now - last < (windowMs || REACTION_COOLDOWN_MS)) return false;
    lastAt[name] = now;
    return true;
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

  /** 转头看某个点：smooth-look 装上后由它平滑转，没装上就原生瞬转。 */
  function lookAt(bot, point) {
    if (bot.smoothLook && typeof bot.smoothLook.lookAt === 'function') {
      bot.smoothLook.lookAt(point, true);
      return;
    }
    bot.lookAt(point);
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

  /** 快没气了：按住上浮，松手交给物理。 */
  function surface(bot) {
    bot.setControlState('jump', true);
    setTimeout(() => {
      try { bot.setControlState('jump', false); } catch (error) { /* 已断开 */ }
    }, 800);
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

  /** 有武器或护甲、血够、不是爆炸类怪，才在本地还手。 */
  function canFight(bot, name) {
    if (FLEE_ONLY.has(name)) return false;
    if ((bot.health || 0) <= 8) return false;
    const equipment = (bot.entity && bot.entity.equipment) || {};
    const hand = equipment[0];
    const armed = Boolean(hand && WEAPON.test(hand.name || ''));
    const armored = ARMOR_SLOTS.some((slot) => equipment[slot]);
    return armed || armored;
  }

  function react() {
    const bot = ctx.bot;
    if (!bot || !bot.entity || !ctx.state) return;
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
        ctx.tasks.abort('掉进岩浆');
        rescueFromLava(bot);
        retreat(bot);
        ctx.emit('reaction', {
          headline: '掉进岩浆了，先浇灭再撤', act: 'escape_lava',
          urgent: true, key: 'reaction:lava',
        });
      }
      return;
    }

    // 快没气了先浮上去：等模型那一轮来不及
    if (bot.oxygenLevel !== undefined && bot.oxygenLevel <= 6
        && (bot.entity.isInWater || inDanger.includes('water'))) {
      if (cooled('drown', now)) {
        surface(bot);
        ctx.emit('reaction', {
          headline: '快没气了，先浮上去', act: 'surface',
          urgent: true, key: 'reaction:drown',
        });
      }
      return;
    }

    // 怪贴脸：有家伙就还手，打不过不动，怎么处理由模型决定
    const close = hostilesNear(bot, 5)[0];
    if (close && (bot.health || 0) > 8) {
      if (cooled('hostile', now) && canFight(bot, close.name)) {
        swingAt(bot, close.entity).catch(() => {});
        ctx.emit('reaction', {
          headline: `${close.name} 靠过来了，先还手`, act: 'fight',
          key: 'reaction:fight',
        });
      }
      return;
    }

    if (FIRE_BLOCKS.includes(inDanger) || FIRE_BLOCKS.includes(above)) {
      if (cooled('fire', now)) {
        ctx.tasks.abort('踩到火');
        const x = (Math.random() - 0.5) * 6;
        const z = (Math.random() - 0.5) * 6;
        const target = bot.entity.position.offset(x, 0, z);
        try {
          bot.setControlState('sprint', true);
          bot.setControlState('forward', true);
          setTimeout(() => {
            if (!bot) return;
            bot.setControlState('forward', false);
            bot.setControlState('sprint', false);
          }, 600);
        } catch (error) { /* 控制状态在断开后不可用 */ }
        ctx.emit('reaction', {
          headline: `踩到${inDanger}，先躲开`,
          act: 'escape_fire',
          at: { x: Math.round(target.x), y: Math.round(target.y), z: Math.round(target.z) },
          key: 'reaction:fire',
        });
      }
      return;
    }

    if (FALLING_BLOCKS.some((name) => above.includes(name))) {
      if (cooled('falling', now)) {
        ctx.tasks.abort('头顶有落石');
        try {
          bot.setControlState('sprint', true);
          bot.setControlState('forward', true);
          setTimeout(() => {
            if (!bot) return;
            bot.setControlState('forward', false);
            bot.setControlState('sprint', false);
          }, 500);
        } catch (error) { /* 同上 */ }
        ctx.emit('reaction', {
          headline: `头顶有${above}，先离开`,
          act: 'escape_falling',
          key: 'reaction:falling',
        });
      }
      return;
    }

    if (typeof bot.health === 'number' && bot.health <= 8 && bot.autoBuff) {
      const effect = POTION_EFFECTS.find((name) => {
        try { return bot.autoBuff.hasItemForBuff(name, false); } catch (error) { return false; }
      });
      if (effect && cooled('potion', now)) {
        ctx.tasks.abort('喝药');
        bot.autoBuff.applyEffectsToSelf(effect).catch(() => {});
        ctx.emit('reaction', {
          headline: `血量太低，喝了一瓶${effect}`, act: 'potion', key: 'reaction:potion',
        });
        return;
      }
    }

    if (typeof bot.health === 'number' && bot.health <= 6) {
      const item = bot.inventory && bot.inventory.items().find(isEdible);
      const held = equippedItem();
      const edible = item || (held && isEdible(held) ? held : null);
      if (edible && cooled('eat', now)) {
        ctx.tasks.abort('吃东西');
        const eat = held && held === edible
          ? bot.consume().catch(() => {})
          : bot.equip(edible, 'hand').then(() => bot.consume()).catch(() => {});
        Promise.resolve(eat).then(() => {
          if (ctx.state) ctx.state.health = bot.health;
          ctx.emit('reaction', {
            headline: `血量太低，吃了点东西`, act: 'eat', key: 'reaction:eat',
          });
        });
      }
      return;
    }

    // 一次 tick 只出手一次：自己被打优先，其次替主人打
    if (!retaliate()) defendOwner();
    faceSpeaker();
  }

  /** 主人在挨打：放下手上的事，赶到主人身边的敌人那里；贴脸后的还手由上面的分支接手。 */
  function defendOwner() {
    const bot = ctx.bot;
    const now = Date.now();
    if (!ownerHurt || now - ownerHurt.at > OWNER_HURT_WINDOW_MS) {
      ownerHurt = null;
      return;
    }
    const record = bot.players && bot.players[ownerHurt.name];
    const ownerEntity = record && record.entity;
    if (!ownerEntity || !ownerEntity.position) return;
    const target = hostilesNear(bot, 5, ownerEntity)[0];
    if (!target || !target.entity.position) return;
    if (!canFight(bot, target.name)) return;
    if (!cooled('defend', now, DEFEND_COOLDOWN_MS)) return;
    const at = target.entity.position;
    ctx.tasks.abort('去帮主人');
    if (bot.pathfinder) bot.pathfinder.setGoal(goalsNear(at.x, at.y, at.z, 3));
    ctx.emit('reaction', {
      headline: `${ownerHurt.name} 在挨打，先去 ${target.name} 那边`,
      act: 'defend_owner', key: 'reaction:defend',
    });
  }

  /** 受击后短暂窗口内自动回击攻击者；不能代替模型的战斗决策，只保证不站着挨打。 */
  function retaliate() {
    const bot = ctx.bot;
    const now = Date.now();
    if (!attacker || now - attacker.at > RETALIATE_WINDOW_MS) {
      attacker = null;
      return false;
    }
    if (!cooled('retaliate', now)) return false;
    const target = bot.entities && bot.entities[attacker.id];
    if (!target || !target.position) {
      attacker = null;
      return false;
    }
    const distance = bot.entity.position.distanceTo(target.position);
    if (distance > 4) return false;
    swingAt(bot, target).catch(() => {});
    ctx.emit('reaction', {
      headline: `被${target.name || target.username || '攻击者'}打了，还手`,
      act: 'retaliate', key: 'reaction:retaliate',
    });
    return true;
  }

  /** 有人对 Bot 说话时转头看他；不做决策，只是眼神跟过去。 */
  function faceSpeaker() {
    const bot = ctx.bot;
    if (!speaker || Date.now() - speaker.at > 3000) {
      speaker = null;
      return;
    }
    const entity = bot.entities && bot.entities[speaker.id];
    if (!entity || !entity.position) {
      speaker = null;
      return;
    }
    try {
      lookAt(bot, entity.position.offset(0, entity.height || 1.6, 0));
    } catch (error) {
      return;
    }
    speaker = null;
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
    attacker = null;
    speaker = null;
    ownerHurt = null;
  }

  return {
    start,
    stop,
    noteAttacker(id) {
      attacker = { id, at: Date.now() };
    },
    /** 记下挨打的玩家；owner_names 为空时所有人都算。 */
    noteOwnerHurt(name) {
      const owners = (ctx.settings && ctx.settings.owner_names) || [];
      const wanted = String(name || '').toLowerCase();
      const isOwner = !owners.length
        || owners.some((owner) => String(owner).toLowerCase() === wanted);
      if (!isOwner) return;
      ownerHurt = { name, at: Date.now() };
    },
    noteSpeaker(id) {
      speaker = { id, at: Date.now() };
    },
  };
}

module.exports = { createReactions };
