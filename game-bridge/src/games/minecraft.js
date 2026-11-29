'use strict';

/**
 * Minecraft 实现：mineflayer 连接、状态缓存、异步任务与重连。
 *
 * 线程模型：mineflayer 全部回调都在 Node 事件循环里，因此这里不需要加锁。
 * 任务队列单任务串行：同时下发两个移动目标没有意义，后者会覆盖前者。
 */

const IMMEDIATE = 'immediate';
const URGENT = 'urgent';
const NORMAL = 'normal';

// 事件紧迫性分档由类型语义决定，窗口值来自配置
const EVENT_CLASS = {
  chat: IMMEDIATE,
  task_done: IMMEDIATE,
  hurt: URGENT,
  targeted: URGENT,
  death: URGENT,
  respawn: URGENT,
  inventory: NORMAL,
  advancement: NORMAL,
};

const CHAT_BUFFER = 30;
const ERROR_LIMIT = 5;

let bot = null;
let settings = {};
let emitEvent = () => {};
let state = null;
let task = null;
let reconnectAttempts = 0;
let reconnectTimer = null;
let lastDeath = null;
let onReadyCallback = null;

function freshState() {
  return {
    position: null,
    health: 20,
    food: 20,
    inventory: [],
    entities: [],
    chat: [],
    errors: 0,
  };
}

function vecOf(entity) {
  if (!entity || !entity.position) return null;
  const { x, y, z } = entity.position;
  return {
    x: Math.round(x * 10) / 10,
    y: Math.round(y * 10) / 10,
    z: Math.round(z * 10) / 10,
  };
}

function pushChat(name, message) {
  if (!state) return;
  state.chat.push({ name, message });
  if (state.chat.length > CHAT_BUFFER) {
    state.chat.splice(0, state.chat.length - CHAT_BUFFER);
  }
}

function nearbyEntities() {
  if (!bot || !bot.entities) return [];
  const out = [];
  for (const entity of Object.values(bot.entities)) {
    if (!entity || entity === bot.entity) continue;
    const distance = entity.position && bot.entity
      ? bot.entity.position.distanceTo(entity.position) : null;
    if (distance === null || distance > 16) continue;
    out.push({
      name: entity.name || String(entity.type || '未知'),
      kind: entity.type === 'player' ? 'player' : 'mob',
      distance: Math.round(distance * 10) / 10,
      position: vecOf(entity),
    });
  }
  out.sort((a, b) => a.distance - b.distance);
  return out.slice(0, 10);
}

function snapshotInventory() {
  if (!bot || !bot.inventory) return [];
  return bot.inventory.items().map((item) => ({
    name: item.name, count: item.count, slot: item.slot,
  }));
}

function emit(name, payload) {
  const cls = EVENT_CLASS[name] || IMMEDIATE;
  emitEvent(name, {
    ...payload,
    __event: name,
    __delivery: { cls, key: payload && payload.key ? payload.key : name },
  });
}

function scheduleReconnect() {
  if (reconnectTimer) return;
  const maxAttempts = Number(settings.reconnect_max || 5);
  if (reconnectAttempts >= maxAttempts) {
    emit('bridge_give_up', {
      headline: `重连 ${reconnectAttempts} 次仍失败，结束会话`,
      reason: 'reconnect_exhausted',
    });
    return;
  }
  const delay = Math.min(30000, 1000 * 2 ** reconnectAttempts);
  reconnectAttempts += 1;
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    connect();
  }, delay);
  if (reconnectTimer.unref) reconnectTimer.unref();
}

function attachHandlers() {
  bot.on('spawn', () => {
    reconnectAttempts = 0;
    state = state || freshState();
    state.position = vecOf(bot.entity);
    state.errors = 0;
    task = null;
    if (onReadyCallback) {
      const callback = onReadyCallback;
      onReadyCallback = null;
      callback();
    }
    emit('spawn', { headline: '已进入世界', position: state.position });
  });

  bot.on('end', (reason) => {
    const why = typeof reason === 'string' ? reason : '连接结束';
    task = null;
    emit('disconnected', { headline: `与服务器断开：${why}` });
    // 必须清掉 bot 引用：connect() 以 bot 非空作为「已在连接」的判据
    detachBot();
    scheduleReconnect();
  });

  bot.on('error', (error) => {
    if (!state) state = freshState();
    state.errors += 1;
    if (state.errors <= ERROR_LIMIT) {
      emit('bridge_error', { headline: `mineflayer 报错：${error && error.message}` });
    }
  });

  // 连接失败时 minecraft-protocol 会额外抛未捕获异常，不兜住会带崩整个桥进程
  bot.on('kicked', (reason) => {
    emit('disconnected', { headline: `被服务器踢出：${reason}` });
  });

  bot.on('chat', (username, message, translate, jsonMsg, matches) => {
    if (username === bot.username) return;
    pushChat(username, message);
    const addressed = typeof message === 'string'
      && message.toLowerCase().includes(String(bot.username || '').toLowerCase());
    emit(addressed ? 'chat' : 'chat overheard', {
      headline: `${username}：${message}`,
      from: username,
      text: message,
      urgent: addressed,
      key: `chat:${username}`,
    });
  });

  bot.on('health', () => {
    if (!state) return;
    const previous = state.health;
    state.health = bot.health;
    state.food = bot.food;
    if (bot.health < previous) {
      emit('hurt', {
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
    if (state) state.health = 0;
    task = null;
    emit('death', {
      headline: '角色死亡', position: lastDeath, urgent: true,
      severity: 100, key: 'death',
    });
  });

  bot.on('respawn', () => {
    if (!state) state = freshState();
    state.position = vecOf(bot.entity);
    state.health = bot.health;
    emit('respawn', { headline: '已重生', position: state.position, key: 'respawn' });
  });

  bot.on('playerCollect', () => {
    if (!state) return;
    state.inventory = snapshotInventory();
    emit('inventory', {
      headline: `背包变化：${state.inventory.length} 种物品`,
      items: state.inventory, key: 'inventory',
    });
  });

  bot.on('entityHurt', (entity) => {
    if (!bot.entity || !entity || !entity.position) return;
    if (entity === bot.entity) return;
    const distance = bot.entity.position.distanceTo(entity.position);
    if (distance > 12) return;
    emit('hurt', {
      headline: `${entity.name || '某个生物'} 受到攻击`,
      distance: Math.round(distance * 10) / 10,
      severity: Math.round(12 - distance), key: `hurt:${entity.name}`,
    });
  });

  bot.on('entityAttackedMe', (attacker) => {
    if (!attacker) return;
    emit('targeted', {
      headline: `被 ${attacker.name || '某个生物'} 盯上了`,
      attacker: attacker.name,
      urgent: true, severity: 50, key: `targeted:${attacker.name}`,
    });
  });

  bot.on('advancement', (advancement) => {
    const title = advancement && (advancement.title || advancement.name);
    emit('advancement', {
      headline: `达成进度：${title || '未知'}`,
      name: title, key: 'advancement',
    });
  });
}

function detachBot() {
  if (!bot) return;
  try { bot.removeAllListeners(); } catch (error) { /* 已经断开 */ }
  bot = null;
}

function connect() {
  if (bot) return;
  let mineflayer;
  try {
    mineflayer = require('mineflayer');
  } catch (error) {
    emit('bridge_error', { headline: '缺少 mineflayer，先执行 npm install' });
    return;
  }

  const options = {
    host: settings.host || '127.0.0.1',
    port: Number(settings.port || 25565),
    username: settings.username || 'Koishi',
    auth: settings.auth || 'offline',
  };
  if (settings.version) options.version = settings.version;

  try {
    bot = mineflayer.createBot(options);
  } catch (error) {
    emit('bridge_error', { headline: `连接失败：${error && error.message}` });
    bot = null;
    return;
  }
  try {
    bot.loadPlugin(require('mineflayer-pathfinder').pathfinder);
  } catch (error) {
    emit('bridge_error', { headline: `寻路插件加载失败：${error && error.message}` });
  }
  state = freshState();
  attachHandlers();
}

function disconnect() {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  reconnectAttempts = 0;
  if (bot) {
    const current = bot;
    detachBot();
    try { current.quit(); } catch (error) { /* 可能已经断开 */ }
  }
  task = null;
  state = null;
}

function requireBot() {
  if (!bot || !bot.entity) {
    return { ok: false, code: 'not_connected', reason: '还没连上服务器' };
  }
  return null;
}

function startTask(op, args, run) {
  if (task) {
    return { ok: false, code: 'busy', reason: `正在执行 ${task.op}` };
  }
  const current = { op, state: 'running', startedAt: Date.now(), cancelled: false };
  task = current;
  Promise.resolve()
    .then(() => run(current))
    .then(() => {
      if (current.cancelled) return;
      current.state = 'done';
      if (task === current) task = null;
      emit('task_done', {
        headline: `${op} 完成`, kind: op, ok: true, key: `task_done:${op}`,
      });
    })
    .catch((error) => {
      if (current.cancelled) return;
      current.state = 'failed';
      if (task === current) task = null;
      emit('task_done', {
        headline: `${op} 失败：${error && error.message}`,
        kind: op, ok: false, urgent: true,
        severity: 10, key: `task_done:${op}`,
      });
    });
  return { ok: true, data: { headline: `${op} 已受理`, task: { op, state: 'running' } } };
}

/** 等一个事件，超时按 ms 计算；用于把 mineflayer 的回调变成可 await 的任务。 */
function waitFor(eventName, timeoutMs) {
  return new Promise((resolve, reject) => {
    if (!bot) {
      reject(new Error('还没连上服务器'));
      return;
    }
    const timer = setTimeout(() => {
      bot.removeListener(eventName, handler);
      reject(new Error(`${eventName} 超时`));
    }, timeoutMs);
    if (timer.unref) timer.unref();
    function handler() {
      clearTimeout(timer);
      bot.removeListener(eventName, handler);
      resolve();
    }
    bot.once(eventName, handler);
  });
}

function itemByName(name) {
  return bot.inventory.items().find((item) => item.name === name) || null;
}

const OPS = [
  { name: 'state', async: false, timeout: 5, args: {},
    desc: '状态快照：坐标、血量、饥饿、背包、附近实体、最近聊天' },
  { name: 'goto', async: true, timeout: 10,
    args: { x: 'number', y: 'number', z: 'number', range: 'number?' },
    desc: '寻路到坐标，受理即返回，完成推 task_done' },
  { name: 'dig', async: true, timeout: 10,
    args: { x: 'number', y: 'number', z: 'number' },
    desc: '挖掉指定坐标的方块，受理即返回' },
  { name: 'place', async: true, timeout: 10,
    args: { x: 'number', y: 'number', z: 'number', item: 'string' },
    desc: '在指定坐标放置背包里的物品' },
  { name: 'equip', async: false, timeout: 8,
    args: { item: 'string' },
    desc: '把背包里的物品装备到手上' },
  { name: 'attack', async: true, timeout: 10,
    args: { name: 'string' },
    desc: '攻击最近的同名实体' },
  { name: 'find_block', async: false, timeout: 8,
    args: { name: 'string', maxDistance: 'number?' },
    desc: '查找最近的指定方块，返回坐标' },
  { name: 'players', async: false, timeout: 5, args: {},
    desc: '列出服务器内在线玩家' },
  { name: 'look', async: false, timeout: 5,
    args: { yaw: 'number', pitch: 'number' },
    desc: '转向指定角度' },
  { name: 'task', async: false, timeout: 5, args: {},
    desc: '查询当前动作与进度' },
  { name: 'cancel', async: false, timeout: 5, args: {},
    desc: '取消当前动作' },
  { name: 'chat', async: false, timeout: 5,
    args: { text: 'string' },
    desc: '发一句游戏内聊天' },
];

module.exports = {
  name: 'minecraft',

  ops() {
    return OPS;
  },

  connect(gameSettings, emitFn, onReady) {
    settings = gameSettings || {};
    emitEvent = emitFn || (() => {});
    onReadyCallback = typeof onReady === 'function' ? onReady : null;
    reconnectAttempts = 0;
    connect();
  },

  disconnect,

  async call(op, args) {
    if (op === 'state') {
      const missing = requireBot();
      if (missing) return missing;
      state.position = vecOf(bot.entity);
      state.health = bot.health;
      state.food = bot.food;
      state.inventory = snapshotInventory();
      state.entities = nearbyEntities();
      const pos = state.position;
      return {
        ok: true,
        data: {
          headline: pos
            ? `在 (${pos.x}, ${pos.y}, ${pos.z})，血量 ${Math.round(state.health)}/20`
            : '状态尚未就绪',
          body: state.chat.slice(-5).map((row) => `${row.name}：${row.message}`).join('\n'),
          position: pos,
          health: state.health,
          food: state.food,
          inventory: state.inventory,
          entities: state.entities,
          chat: state.chat.slice(-5),
          task: task ? { op: task.op, state: task.state } : null,
        },
      };
    }

    if (op === 'task') {
      return { ok: true, data: {
        headline: task ? `${task.op} 进行中` : '当前没有进行中的动作',
        task: task ? { op: task.op, state: task.state } : null,
      } };
    }

    if (op === 'chat') {
      const missing = requireBot();
      if (missing) return missing;
      bot.chat(String(args.text || ''));
      return { ok: true, data: { headline: `已发送：${args.text}` } };
    }

    if (op === 'players') {
      const missing = requireBot();
      if (missing) return missing;
      const names = Object.keys(bot.players || {});
      return { ok: true, data: {
        headline: `在线 ${names.length} 人：${names.join('、')}`,
        players: names,
      } };
    }

    if (op === 'look') {
      const missing = requireBot();
      if (missing) return missing;
      await bot.look(Number(args.yaw) || 0, Number(args.pitch) || 0, true);
      return { ok: true, data: { headline: '已转向' } };
    }

    if (op === 'equip') {
      const missing = requireBot();
      if (missing) return missing;
      const item = itemByName(String(args.item));
      if (!item) {
        return { ok: false, code: 'item_missing', reason: `背包里没有 ${args.item}` };
      }
      await bot.equip(item, 'hand');
      return { ok: true, data: { headline: `已装备 ${item.name}` } };
    }

    if (op === 'find_block') {
      const missing = requireBot();
      if (missing) return missing;
      const distance = Number(args.maxDistance || 32);
      const block = bot.findBlock({
        matching: (candidate) => candidate && candidate.name === args.name,
        maxDistance: distance,
      });
      if (!block) {
        return { ok: true, data: {
          headline: `${distance} 格内没找到 ${args.name}`,
          found: false,
        } };
      }
      return { ok: true, data: {
        headline: `最近的 ${args.name} 在 ${vecOf({ position: block.position }).x}, `
          + `${Math.round(block.position.y)}, ${Math.round(block.position.z)}`,
        found: true,
        position: vecOf({ position: block.position }),
      } };
    }

    if (op === 'cancel') {
      const cancelled = task;
      if (bot && bot.pathfinder) {
        try { bot.pathfinder.stop(); } catch (error) { /* 未在寻路 */ }
      }
      if (cancelled) {
        cancelled.cancelled = true;
        cancelled.state = 'cancelled';
        task = null;
        emit('task_done', {
          headline: `${cancelled.op} 已取消`, kind: cancelled.op, ok: false,
          key: `task_done:${cancelled.op}`,
        });
      }
      return { ok: true, data: { headline: '已取消当前动作' } };
    }

    if (op === 'goto') {
      const missing = requireBot();
      if (missing) return missing;
      return startTask('goto', args, async (current) => {
        const { goals } = require('mineflayer-pathfinder');
        const range = Number(args.range || 1);
        bot.pathfinder.setGoal(
          new goals.GoalNear(Number(args.x), Number(args.y), Number(args.z), range));
        await waitFor('goal_reached', Number(args.timeoutMs || 60000));
        if (current.cancelled) throw new Error('已取消');
      });
    }

    if (op === 'dig') {
      const missing = requireBot();
      if (missing) return missing;
      return startTask('dig', args, async () => {
        const block = bot.blockAt(new (require('vec3'))(
          Number(args.x), Number(args.y), Number(args.z)));
        if (!block) throw new Error('该坐标没有方块');
        await bot.dig(block);
      });
    }

    if (op === 'place') {
      const missing = requireBot();
      if (missing) return missing;
      return startTask('place', args, async () => {
        const item = itemByName(String(args.item));
        if (!item) throw new Error(`背包里没有 ${args.item}`);
        await bot.equip(item, 'hand');
        const target = bot.blockAt(new (require('vec3'))(
          Number(args.x), Number(args.y), Number(args.z)));
        if (!target) throw new Error('目标位置不可达');
        await bot.placeBlock(target, new (require('vec3'))(0, 1, 0));
      });
    }

    if (op === 'attack') {
      const missing = requireBot();
      if (missing) return missing;
      return startTask('attack', args, async () => {
        const target = Object.values(bot.entities).find(
          (entity) => entity !== bot.entity && entity.name === args.name);
        if (!target) throw new Error(`附近没有 ${args.name}`);
        await bot.attack(target);
      });
    }

    return { ok: false, code: 'unknown_op', reason: op };
  },
};
