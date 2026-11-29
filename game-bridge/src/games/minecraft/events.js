'use strict';

/** 事件映射：mineflayer 的 bot 事件转成桥的输入类型。不产生动作，只报事实。 */

const { vecOf } = require('./util');
const { log } = require('../../log');
const perception = require('./perception');
const { probeAccess } = require('./commands');

const ERROR_LIMIT = 5;

const IMMEDIATE = 'immediate';
const URGENT = 'urgent';
const NORMAL = 'normal';

// 靠近判定：进 4 格触发，退到 6 格才复位；要在范围外待够这么久才算「久未靠近」
// 10 分钟是「出门一趟回来」的量级，短于此的来回走动不该叫她开口
const NEAR_RADIUS = 4;
const FAR_RADIUS = 6;
const ABSENT_MS = 600000;
const PROXIMITY_SAMPLE_MS = 1000;

// 事件紧迫性分档由类型语义决定，窗口值来自配置
const EVENT_CLASS = {
  chat: IMMEDIATE,
  task_done: IMMEDIATE,
  player_near: URGENT,
  owner_hurt: URGENT,
  hurt: URGENT,
  targeted: URGENT,
  death: URGENT,
  respawn: URGENT,
  totem_pop: URGENT,
  inventory: NORMAL,
  advancement: NORMAL,
  daytime: NORMAL,
  hurt_source: NORMAL,
};

/** 挂上全部 bot 事件；生命周期相关动作经 hooks 回调出去，不做处理。 */
function attachHandlers(ctx, hooks) {
  const bot = ctx.bot;
  let lastDeath = null;
  let lastDaylight = null;
  let proximityTimer = null;
  const proximity = new Map();

  /** 主人走近：进 4 格触发、退到 6 格复位，且要在范围外待够 ABSENT_MS。 */
  function sampleProximity() {
    if (!bot.entity || !bot.players) return;
    const now = Date.now();
    const seen = new Set();
    for (const [username, record] of Object.entries(bot.players)) {
      const entity = record && record.entity;
      if (!entity || entity === bot.entity || !entity.position) continue;
      seen.add(username);
      const distance = bot.entity.position.distanceTo(entity.position);
      let state = proximity.get(username);
      if (!state) {
        // 首次采样：本来就贴着的算「一直在身边」，不报；在外面的从现在开始计时
        const inside = distance <= NEAR_RADIUS;
        state = { inside, awaySince: inside ? 0 : now };
        proximity.set(username, state);
      }
      if (state.inside) {
        if (distance > FAR_RADIUS) {
          state.inside = false;
          state.awaySince = now;
        }
        continue;
      }
      if (distance > NEAR_RADIUS || now - state.awaySince < ABSENT_MS) {
        // 进来得不够久也算「已经在身边」，否则站着不动会在满阈值那一刻补报一次
        if (distance <= NEAR_RADIUS) state.inside = true;
        continue;
      }
      state.inside = true;
      ctx.emit('player_near', {
        headline: `${username} 走到你身边了（${distance.toFixed(1)} 格）`,
        from: username,
        distance: Math.round(distance * 10) / 10,
        urgent: true,
        key: `player_near:${username}`,
      });
    }
    for (const [username, state] of [...proximity]) {
      if (!(username in bot.players)) {
        proximity.delete(username);
        continue;
      }
      // 没有实体的玩家算离开：走远到区块卸载与退出游戏都走这条
      if (seen.has(username) || !state.inside) continue;
      state.inside = false;
      state.awaySince = now;
    }
  }

  function startProximity() {
    if (proximityTimer) return;
    proximityTimer = setInterval(sampleProximity, PROXIMITY_SAMPLE_MS);
    if (proximityTimer.unref) proximityTimer.unref();
  }

  function stopProximity() {
    if (!proximityTimer) return;
    clearInterval(proximityTimer);
    proximityTimer = null;
    proximity.clear();
  }

  bot.on('spawn', () => {
    if (!ctx.state) ctx.state = perception.freshState();
    ctx.state.position = vecOf(bot.entity);
    ctx.state.errors = 0;
    const pos = ctx.state.position;
    log('minecraft', `进入世界，模式 ${bot.game && bot.game.gameMode}，位置 `
      + `${pos ? `(${pos.x}, ${pos.y}, ${pos.z})` : '未知'}，物理 `
      + `${bot.physicsEnabled === false ? '关闭' : '开启'}，着地 ${bot.entity.onGround}`);
    // 诊断：pathfinder 与反应层都挂在 physicsTick 上，停了这个一并不动
    ctx.lastPhysicsAt = Date.now();
    let ticks = 0;
    bot.on('physicsTick', () => {
      ticks += 1;
      ctx.lastPhysicsAt = Date.now();
    });
    setTimeout(() => {
      log('minecraft', `物理 tick 3 秒 ${ticks} 次${ticks ? '' : '（没在跑）'}`);
    }, 3000);
    hooks.onSpawn();
    startProximity();
    // 指令的可用性靠一条无害查询探出来，模型才知道自己能不能用 command
    if (ctx.settings && ctx.settings.allow_commands) {
      probeAccess(bot).then((access) => {
        ctx.commandAccess = access;
        log('minecraft', `指令自检：${access.allowed ? '可用' : '不可用'}`
          + `${access.reason ? `（${access.reason}）` : ''}`);
      }).catch(() => { /* 探测失败不影响连接 */ });
    } else {
      ctx.commandAccess = { allowed: false, reason: '配置里没开 allow_commands' };
    }
    ctx.emit('spawn', { headline: '已进入世界', position: ctx.state.position });
  });

  // 留一份服务器消息，指令回执与权限自检都读它
  bot.on('message', (message) => {
    try {
      ctx.noteReply(typeof message === 'string' ? message : message.toString());
    } catch (error) { /* 某些消息没有文本 */ }
  });

  bot.on('end', (reason) => {
    const why = typeof reason === 'string' ? reason : '连接结束';
    stopProximity();
    ctx.tasks.reset();
    hooks.stopReactions();
    ctx.emit('disconnected', { headline: `与服务器断开：${why}` });
    hooks.onDisconnected(why);
  });

  bot.on('error', (error) => {
    if (!ctx.state) ctx.state = perception.freshState();
    ctx.state.errors += 1;
    const message = `mineflayer 报错：${error && error.message}`;
    if (ctx.state.errors <= ERROR_LIMIT) {
      ctx.emit('bridge_error', { headline: message });
    }
    hooks.onError(message);
  });

  // 连接失败时 minecraft-protocol 会额外抛未捕获异常，不兜住会带崩整个桥进程
  bot.on('kicked', (reason) => {
    ctx.emit('disconnected', { headline: `被服务器踢出：${reason}` });
    hooks.onError(`被服务器踢出：${reason}`);
  });

  bot.on('chat', (username, message) => {
    // 服务器的系统回话会被解析成「Seed: xxx」这样的玩家发言；
    // 真玩家一定在 tab 列表里，不在的一律不是玩家，别当成主人说话去打断动作
    if (!username || username === bot.username) return;
    if (!(bot.players && username in bot.players)) return;
    perception.pushChat(ctx.state, username, message);
    const sender = bot.players && bot.players[username]
      && bot.players[username].entity;
    if (sender) hooks.reactions.noteSpeaker(sender.id);
    // 主人说话就地停下手上动作：等 Python 侧下发 cancel 会让长动作继续跑几秒
    ctx.tasks.abort('主人说话');
    const addressed = typeof message === 'string'
      && message.toLowerCase().includes(String(bot.username || '').toLowerCase());
    // 档位由 Python 侧按主人名单判定，桥只报事实
    ctx.emit('chat', {
      headline: `${username}：${message}`,
      from: username,
      text: message,
      addressed,
      urgent: addressed,
      key: `chat:${username}`,
    });
  });

  bot.on('health', () => {
    if (!ctx.state) return;
    const previous = ctx.state.health;
    ctx.state.health = bot.health;
    ctx.state.food = bot.food;
    if (bot.health < previous) {
      ctx.emit('hurt', {
        headline: `受伤，血量 ${Math.round(bot.health)}/20`,
        health: bot.health,
        urgent: true,
        severity: Math.round(20 - bot.health),
        key: 'hurt',
      });
    }
  });

  bot.on('death', () => {
    lastDeath = vecOf(bot.entity);
    if (ctx.state) ctx.state.health = 0;
    ctx.tasks.reset();
    hooks.stopReactions();
    ctx.emit('death', {
      headline: '角色死亡', position: lastDeath, urgent: true,
      severity: 100, key: 'death',
    });
  });

  bot.on('respawn', () => {
    if (!ctx.state) ctx.state = perception.freshState();
    ctx.state.position = vecOf(bot.entity);
    ctx.state.health = bot.health;
    ctx.emit('respawn', { headline: '已重生', position: ctx.state.position, key: 'respawn' });
  });

  bot.on('playerCollect', () => {
    if (!ctx.state) return;
    ctx.state.inventory = perception.snapshotInventory(bot);
    ctx.emit('inventory', {
      headline: `背包变化：${ctx.state.inventory.length} 种物品`,
      items: ctx.state.inventory, key: 'inventory',
    });
  });

  bot.on('entityHurt', (entity) => {
    if (!bot.entity || !entity || !entity.position) return;
    if (entity === bot.entity) return;
    const distance = bot.entity.position.distanceTo(entity.position);
    if (distance > 12) return;
    const rounded = Math.round(distance * 10) / 10;
    // 玩家挨打单独报：主人被攻击要能推到模型，路人的不算
    if (entity.type === 'player' && entity.username) {
      ctx.emit('owner_hurt', {
        headline: `${entity.username} 被打了`,
        from: entity.username,
        distance: rounded,
        urgent: true,
        severity: Math.round(12 - distance),
        key: `owner_hurt:${entity.username}`,
      });
      return;
    }
    ctx.emit('hurt', {
      headline: `${entity.name || '某个生物'} 受到攻击`,
      distance: rounded,
      severity: Math.round(12 - distance), key: `hurt:${entity.name}`,
    });
  });

  // bloodhound 用挥臂与掉血做关联，比只有「掉血了」多一个「谁打的」
  bot.on('onCorrelateAttack', (source, victim, weapon) => {
    if (!source || victim !== bot.entity) return;
    hooks.reactions.noteAttacker(source.id);
    const label = source.username || source.name || '未知';
    ctx.tasks.abort('挨打');
    ctx.emit('targeted', {
      headline: `被 ${label} 打了`,
      attacker: label,
      urgent: true, severity: 50, key: `targeted:${label}`,
    });
    ctx.emit('hurt_source', {
      headline: `打你的是 ${label}`,
      attacker: label,
      weapon: weapon && (weapon.name || weapon.username) || '',
      key: 'hurt_source',
    });
  });

  // 图腾被消耗意味着血刚见过底，模型要知道自己差点死
  bot.on('totem_pop', () => {
    ctx.emit('totem_pop', {
      headline: '不死图腾碎了，刚才差点死掉',
      urgent: true, severity: 80, key: 'totem_pop',
    });
  });

  bot.on('advancement', (advancement) => {
    const title = advancement && (advancement.title || advancement.name);
    ctx.emit('advancement', {
      headline: `达成进度：${title || '未知'}`,
      name: title, key: 'advancement',
    });
  });

  // 时间包：只在昼夜切换时报一次，避免每 tick 刷屏
  bot.on('time', () => {
    if (!bot.time || typeof bot.time.timeOfDay !== 'number') return;
    const daylight = bot.time.timeOfDay < 13000;
    if (lastDaylight !== null && daylight === lastDaylight) return;
    lastDaylight = daylight;
    ctx.emit('daytime', {
      headline: daylight ? '天亮了' : '天黑了',
      timeOfDay: bot.time.timeOfDay,
      daytime: daylight,
      key: 'daytime',
    });
  });
}

module.exports = { attachHandlers, EVENT_CLASS };
