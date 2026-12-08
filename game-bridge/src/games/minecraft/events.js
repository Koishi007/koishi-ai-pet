'use strict';

/** 事件映射：mineflayer 的 bot 事件转成桥的输入类型。不产生动作，只报事实。 */

const { vecOf, isCommandFeedback } = require('./util');
const { abortRunning } = require('./running');
const { log } = require('../../log');
const perception = require('./perception');
const { probeAccess } = require('./commands');

const ERROR_LIMIT = 5;

// 挥臂与受伤的关联窗口：网络延迟下挥臂包常比掉血晚几十毫秒
const SWING_WINDOW_MS = 2000;
// 近战够得着的距离，超出这个范围的挥臂不可能是打到自己
const MELEE_RANGE = 6;

/** 4 格内有没有敌对生物：生物不挥臂，只报「敌对生物」，不点名。 */
function hostileNear(bot) {
  return perception.hostilesNear(bot, 4).length > 0;
}

/** 最近挥过手的近处实体：用来判断这一下是谁打的。 */
function attackerNear(bot, swings) {
  const here = bot.entity && bot.entity.position;
  if (!here) return null;
  const now = Date.now();
  let best = null;
  for (const [id, swing] of swings) {
    if (now - swing.at > SWING_WINDOW_MS) {
      swings.delete(id);
      continue;
    }
    if (!swing.entity || !swing.entity.isValid || !swing.entity.position) continue;
    const distance = here.distanceTo(swing.entity.position);
    if (distance > MELEE_RANGE) continue;
    if (!best || distance < best.distance) {
      best = { name: swing.name, isPlayer: swing.isPlayer, certain: true, distance };
    }
  }
  return best;
}

const IMMEDIATE = 'immediate';
const URGENT = 'urgent';
const NORMAL = 'normal';

// 靠近判定：进 4 格触发，退到 6 格才复位；要在范围外待够这么久才算「久未靠近」
// 10 分钟是「出门一趟回来」的量级，短于此的来回走动不该叫她开口
const NEAR_RADIUS = 4;
const FAR_RADIUS = 6;
const ABSENT_MS = 600000;
const PROXIMITY_SAMPLE_MS = 1000;

// 进服后这段时间内的上下线算名单同步，不报
const JOIN_SYNC_MS = 3000;

// 游戏时间：13000 起算夜晚，1200 tick 一分钟；11500 报天黑预告
const NIGHT_TICK = 13000;
const DUSK_WARN_TICK = 11500;
const TICKS_PER_MINUTE = 1200;

// 一秒内跳过这么多格才算被传送；正常疾跑最快约 6 格
const TELEPORT_JUMP = 32;

// 耐久低于这个比例就报，报过同一格不再重复
const DURABILITY_WARN = 0.1;
const DURABILITY_SAMPLE_MS = 5000;

// entity_status 包头：图腾播放动画，服务端只在图腾被消耗时发
const TOTEM_STATUS = 35;

// 事件紧迫性分档由类型语义决定，窗口值来自配置
const EVENT_CLASS = {
  minecraft_chat: IMMEDIATE,
  minecraft_whisper: IMMEDIATE,
  player_near: URGENT,
  owner_hurt: URGENT,
  hurt: URGENT,
  targeted: URGENT,
  death: URGENT,
  respawn: URGENT,
  totem_pop: URGENT,
  teleport: URGENT,
  inventory: NORMAL,
  advancement: NORMAL,
  daytime: NORMAL,
  dusk: NORMAL,
  hurt_source: NORMAL,
  player_joined: NORMAL,
  player_left: NORMAL,
  weather: NORMAL,
  durability: NORMAL,
};

/** 挂上全部 bot 事件；生命周期相关动作经 hooks 回调出去，不做处理。 */
function attachHandlers(ctx, hooks) {
  const bot = ctx.bot;
  const recentSwings = new Map();
  let lastDeath = null;
  let lastDaylight = null;
  let proximityTimer = null;
  let durabilityTimer = null;
  let spawnedAt = 0;
  let lastPos = null;
  let deathReason = '';
  let lastRaining = false;
  let lastThunder = false;
  let duskWarned = false;
  // 物理 tick 只挂一次：spawn 每次重生都会触发，重复挂会叠加监听
  let ticks = 0;
  let ticksWatched = false;
  const proximity = new Map();
  const durabilityWarned = new Set();

  /** 主人走近：进 4 格触发、退到 6 格复位，且要在范围外待够 ABSENT_MS。 */
  function sampleProximity() {
    if (bot.entity && bot.entity.position) lastPos = bot.entity.position.clone();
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
        // 进来得不够久也按「已经在身边」记下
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

  /** 会磨损的物品与所属槽位：主背包加上窗口 5 到 8 格的护甲槽。 */
  function wornItems() {
    const slots = (bot.inventory && bot.inventory.slots) || [];
    const armor = perception.ARMOR_WINDOW_SLOTS
      .map((slot) => ({ item: slots[slot], slot }))
      .filter((row) => row.item);
    const loose = (bot.inventory.items() || [])
      .map((item) => ({ item, slot: item.slot }));
    return loose.concat(armor);
  }

  /** 工具与护甲快磨没：低于一成耐久报一次，换新件后自动复位。 */
  function sampleDurability() {
    if (!bot.inventory) return;
    for (const { item, slot } of wornItems()) {
      const max = Number(item.maxDurability) || 0;
      if (!max) continue;
      const left = max - (Number(item.durabilityUsed) || 0);
      if (left / max > DURABILITY_WARN) {
        durabilityWarned.delete(slot);
        continue;
      }
      if (durabilityWarned.has(slot)) continue;
      durabilityWarned.add(slot);
      ctx.emit('durability', {
        headline: `${item.name} 快用坏了（剩 ${left}/${max}）`,
        name: item.name, left, max, key: `durability:${item.name}`,
      });
    }
  }

  function startDurability() {
    if (durabilityTimer) return;
    durabilityTimer = setInterval(sampleDurability, DURABILITY_SAMPLE_MS);
    if (durabilityTimer.unref) durabilityTimer.unref();
  }

  function stopDurability() {
    if (!durabilityTimer) return;
    clearInterval(durabilityTimer);
    durabilityTimer = null;
    durabilityWarned.clear();
  }

  /** 天气：下雨与打雷各报一次，重复的天气包不刷屏。 */
  function reportWeather() {
    const raining = Boolean(bot.isRaining);
    const thunder = Number(bot.thunderState) > 0;
    if (raining === lastRaining && thunder === lastThunder) return;
    lastRaining = raining;
    lastThunder = thunder;
    const headline = thunder ? '打雷下雨了' : raining ? '下雨了' : '雨停了';
    ctx.emit('weather', { headline, raining, thunder, key: 'weather' });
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
    if (!ticksWatched) {
      ticksWatched = true;
      bot.on('physicsTick', () => {
        ticks += 1;
        ctx.lastPhysicsAt = Date.now();
      });
    }
    const ticksBefore = ticks;
    setTimeout(() => {
      const seen = ticks - ticksBefore;
      log('minecraft', `物理 tick 3 秒 ${seen} 次${seen ? '' : '（没在跑）'}`);
    }, 3000);
    spawnedAt = Date.now();
    lastPos = bot.entity.position.clone();
    hooks.onSpawn();
    startProximity();
    startDurability();
    reportWeather();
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

  // 服务器消息缓存：指令回执、权限自检与 death 事件共用
  bot.on('message', (message) => {
    try {
      ctx.noteReply(typeof message === 'string' ? message : message.toString());
      const translate = message && message.translate;
      if (typeof translate === 'string' && translate.startsWith('death.')) {
        deathReason = message.toString();
      }
    } catch (error) { /* 某些消息没有文本 */ }
  });

  bot.on('end', (reason) => {
    const why = typeof reason === 'string' ? reason : '连接结束';
    stopProximity();
    stopDurability();
    abortRunning(ctx, '断开连接');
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

  // minecraft-protocol 连接失败时抛未捕获异常，这里兜住
  bot.on('kicked', (reason) => {
    ctx.emit('disconnected', { headline: `被服务器踢出：${reason}` });
    hooks.onError(`被服务器踢出：${reason}`);
  });

  /** 名单为空表示不回应任何人，别人说话也不打断动作。 */
  function isOwnerName(name) {
    const owners = (ctx.settings && ctx.settings.owner_names) || [];
    const wanted = String(name || '').toLowerCase();
    return owners.some((owner) => String(owner).trim().toLowerCase() === wanted);
  }

  bot.on('chat', (username, message) => {
    // 服务器的系统回话会被解析成「Seed: xxx」这样的玩家发言；
    // 真玩家在 tab 列表里，不在列表的按系统发言处理
    if (!username || username === bot.username) return;
    if (!(bot.players && username in bot.players)) return;
    if (typeof message === 'string' && message.trim().startsWith('/')) return;
    if (isCommandFeedback(message)) return;
    perception.pushChat(ctx.state, username, message);
    const addressed = typeof message === 'string'
      && message.toLowerCase().includes(String(bot.username || '').toLowerCase());
    // 档位由 Python 侧按主人名单判定，桥只报事实
    // 名字与 Python 侧的输入类型同名；mineflayer 的 chat 只是监听名
    ctx.emit('minecraft_chat', {
      headline: `${username}：${message}`,
      from: username,
      text: message,
      addressed,
      urgent: addressed,
      key: `chat:${username}`,
    });
    // 主人说话就地停脚本，不等 Python 侧的 cancel
    if (isOwnerName(username)) abortRunning(ctx, '主人说话');
  });

  // 私聊：公共聊天之外的单聊，主人常用它单独叫你
  bot.on('whisper', (username, message) => {
    if (!username || username === bot.username) return;
    perception.pushChat(ctx.state, username, message);
    ctx.emit('minecraft_whisper', {
      headline: `${username} 私聊：${message}`,
      from: username,
      text: message,
      urgent: true,
      key: `whisper:${username}`,
    });
    if (isOwnerName(username)) abortRunning(ctx, '主人私聊');
  });

  // 上下线：进服那一刻的名单同步不算，真实进出才报
  bot.on('playerJoined', (player) => {
    if (!player || !player.username || player.username === bot.username) return;
    if (Date.now() - spawnedAt < JOIN_SYNC_MS) return;
    ctx.emit('player_joined', {
      headline: `${player.username} 上线了`,
      name: player.username, key: `join:${player.username}`,
    });
  });

  bot.on('playerLeft', (player) => {
    if (!player || !player.username || player.username === bot.username) return;
    ctx.emit('player_left', {
      headline: `${player.username} 下线了`,
      name: player.username, key: `leave:${player.username}`,
    });
  });

  // 被传送：服务端直接改坐标，一秒内跳过几十格不可能是走出来的
  bot.on('forcedMove', () => {
    const pos = bot.entity && bot.entity.position;
    if (!pos) return;
    const jump = lastPos ? pos.distanceTo(lastPos) : 0;
    lastPos = pos.clone();
    if (jump < TELEPORT_JUMP) return;
    const where = vecOf(bot.entity);
    if (ctx.state) ctx.state.position = where;
    ctx.emit('teleport', {
      headline: where ? `被传送了，现在 ${where.x}, ${where.y}, ${where.z}` : '被传送了',
      position: where,
      urgent: true, key: 'teleport',
    });
  });

  bot.on('rain', reportWeather);
  bot.on('weatherUpdate', reportWeather);

  bot.on('health', () => {
    if (!ctx.state) return;
    const previous = ctx.state.health;
    ctx.state.health = bot.health;
    ctx.state.food = bot.food;
    if (bot.health < previous) {
      const attacker = attackerNear(bot, recentSwings);
      const hostile = !attacker && hostileNear(bot);
      const who = attacker ? attacker.name : '';
      const health = Math.round(bot.health);
      ctx.emit('hurt', {
        headline: who ? `被 ${who} 打的，血量 ${health}/20`
          : (hostile ? `被敌对生物打的，血量 ${health}/20` : `受伤，血量 ${health}/20`),
        health: bot.health,
        attacker: who,
        hostile,
        urgent: true,
        severity: Math.round(20 - bot.health),
        key: 'hurt',
      });
      if (attacker) {
        // 记下明确的攻击者，attack 在循环里据此转火
        ctx.lastHurt = { name: attacker.name, entity: attacker, at: Date.now() };
        // 挨打不中止脚本：正在还手时被打断会让战斗半途而废，让脚本自己跑完
        ctx.emit('hurt_source', {
          headline: `打你的是 ${who}`,
          attacker: who,
          key: 'hurt_source',
        });
      } else if (hostile) {
        ctx.emit('targeted', {
          headline: '被敌对生物盯上了',
          urgent: true, severity: 50, key: 'targeted',
        });
      }
    }
  });

  bot.on('death', () => {
    lastDeath = vecOf(bot.entity);
    if (ctx.state) ctx.state.health = 0;
    abortRunning(ctx, '死亡');
    hooks.stopReactions();
    const reason = deathReason;
    deathReason = '';
    ctx.emit('death', {
      headline: reason ? `角色死亡：${reason}` : '角色死亡',
      reason, position: lastDeath, urgent: true,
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
      hooks.reactions.noteOwnerHurt(entity.username);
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

  // 记录最近 2 秒的挥臂，用来判断伤害来源
  bot.on('entitySwingArm', (entity) => {
    if (!entity || entity === bot.entity || !entity.isValid) return;
    recentSwings.set(entity.id, {
      entity,
      name: entity.username || entity.name || '某个生物',
      isPlayer: Boolean(entity.username),
      at: Date.now(),
    });
  });

  // 图腾被消耗意味着血刚见过底，模型要知道自己差点死
  // 只认服务端的图腾动画包；mineflayer-totem-auto 的 totem_pop 会按血量回升猜测，低血回血也发
  bot._client.on('entity_status', (packet) => {
    if (!bot.entity || !packet) return;
    if (packet.entityStatus !== TOTEM_STATUS) return;
    if (packet.entityId !== bot.entity.id) return;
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

  // 时间包：昼夜切换报一次，天黑前留出一分钟预告
  bot.on('time', () => {
    if (!bot.time || typeof bot.time.timeOfDay !== 'number') return;
    const tick = bot.time.timeOfDay;
    const daylight = tick < NIGHT_TICK;
    // 离开预告区间才复位
    if (tick < DUSK_WARN_TICK) duskWarned = false;
    if (daylight && !duskWarned && tick >= DUSK_WARN_TICK) {
      duskWarned = true;
      const minutes = Math.max(1, Math.round((NIGHT_TICK - tick) / TICKS_PER_MINUTE));
      ctx.emit('dusk', {
        headline: `大约 ${minutes} 分钟后天黑`,
        minutes, key: 'dusk',
      });
    }
    if (lastDaylight !== null && daylight === lastDaylight) return;
    lastDaylight = daylight;
    ctx.emit('daytime', {
      headline: daylight ? '天亮了' : '天黑了',
      timeOfDay: tick,
      daytime: daylight,
      key: 'daytime',
    });
  });
}

module.exports = { attachHandlers, EVENT_CLASS };
