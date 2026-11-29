'use strict';

/** Minecraft 子包入口：连接生命周期、上下文装配与对协议暴露的五项。 */

const { RuntimeContext } = require('../../runtime/context');
const { TaskRunner } = require('../../runtime/tasks');
const perception = require('./perception');
const ops = require('./ops');
const { createReactions } = require('./reactions');
const { attachHandlers, EVENT_CLASS } = require('./events');
const { haltPath } = require('./util');
const { log } = require('../../log');

let settings = {};
let emitEvent = () => {};
let onReadyCallback = null;
let onFailedCallback = null;
let reconnectAttempts = 0;
let reconnectTimer = null;
let ctx = null;
let reactions = null;

/** 事件出口：补上分档与合并键，节流在协议层按这两个字段办事。 */
function emit(name, payload) {
  const cls = EVENT_CLASS[name] || 'immediate';
  const key = payload && payload.key ? payload.key : name;
  const headline = payload && (payload.headline || payload.text);
  log('event', `${name}：${headline || ''}`);
  emitEvent(name, { ...payload, __event: name, __delivery: { cls, key } });
}

/** 上下文与任务执行器：第一次连接前建好，之后一直复用。 */
function ensureContext() {
  if (ctx) return ctx;
  const context = new RuntimeContext({ emit, settings });
  context.tasks = new TaskRunner({
    emit: (name, payload) => context.emit(name, payload),
    dispatch: (op, args, options) => ops.call(context, op, args, options),
    onAbort: stopBody,
    validatePlan: ops.planProblem,
  });
  ctx = context;
  reactions = createReactions(ctx);
  return ctx;
}

/** 打断时让身体停下；任务队列已经先一步清空。 */
function stopBody() {
  const bot = ctx && ctx.bot;
  haltPath(bot);
  if (bot) {
    try { bot.clearControlStates(); } catch (error) { /* 未在控制 */ }
  }
}

function scheduleReconnect() {
  if (reconnectTimer) return;
  const maxAttempts = Number(settings.reconnect_max || 5);
  if (reconnectAttempts >= maxAttempts) {
    log('minecraft', `重连 ${reconnectAttempts} 次仍失败`);
    ctx.emit('bridge_give_up', {
      headline: `重连 ${reconnectAttempts} 次仍失败，结束会话`,
      reason: 'reconnect_exhausted',
    });
    return;
  }
  const delay = Math.min(30000, 1000 * 2 ** reconnectAttempts);
  reconnectAttempts += 1;
  log('minecraft', `第 ${reconnectAttempts} 次重连，${delay}ms 后`);
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    connectBot();
  }, delay);
  if (reconnectTimer.unref) reconnectTimer.unref();
}

/** 第三方插件表：顺序即注入顺序，pathfinder 必须先于 collectblock。 */
const PLUGINS = [
  { name: 'mineflayer-pathfinder', pick: (mod) => mod.pathfinder },
  { name: 'mineflayer-collectblock', pick: (mod) => mod.plugin },
  { name: 'mineflayer-tool', pick: (mod) => mod.plugin },
  { name: 'mineflayer-armor-manager', pick: (mod) => mod },
  // loader 只挂 bot.autoEat，自动进食另有开关
  { name: 'mineflayer-auto-eat', pick: (mod) => mod.loader,
    setup: (bot) => bot.autoEat.enableAuto() },
  // 导出是工厂，必须先调用才能拿到注入函数
  { name: 'mineflayer-bloodhound', pick: (mod) => mod(require('mineflayer')) },
  { name: 'mineflayer-totem-auto', pick: (mod) => mod },
  { name: '@nxg-org/mineflayer-smooth-look', pick: (mod) => mod.loader },
  // 喝完药把原来的手持物换回来，免得下一个动作拿着药瓶
  { name: '@nxg-org/mineflayer-auto-buff', pick: (mod) => mod.default,
    setup: (bot) => { bot.autoBuff.returnToLastItem = true; } },
  { name: 'mineflayer-mouse', pick: (mod) => mod.createMouse() },
];

function injectPlugin(bot, entry) {
  const plugin = entry.pick(require(entry.name));
  // class 也是 function，但插件是被直接调用的，class 会抛 TypeError
  if (typeof plugin !== 'function' || /^class\s/.test(plugin.toString())) {
    throw new Error('导出不是插件函数');
  }
  if (typeof bot.hasPlugin === 'function' && bot.hasPlugin(plugin)) return;
  plugin(bot);
  if (entry.setup) entry.setup(bot);
}

/** 插件读 bot.registry 与 bot.version，这两个字段在 `inject_allowed` 之前都不存在。 */
function injectPlugins(bot) {
  const missing = [];
  for (const entry of PLUGINS) {
    try {
      injectPlugin(bot, entry);
    } catch (error) {
      const message = `${entry.name} 加载失败：${error && error.message}`;
      missing.push(entry.name);
      log('minecraft', message);
      ctx.emit('bridge_error', { headline: message, plugin: entry.name });
    }
  }
  log('minecraft', `插件 ${PLUGINS.length - missing.length}/${PLUGINS.length} 就绪`
    + `${missing.length ? `，缺 ${missing.join('、')}` : ''}`);
}

/** 首次 spawn 之前的失败立刻报给客户端，避免它只能等到握手超时。 */
function reportConnectFailure(headline) {
  const callback = onFailedCallback;
  if (!callback) return;
  onReadyCallback = null;
  onFailedCallback = null;
  callback(headline);
}

function detachBot() {
  if (!ctx || !ctx.bot) return;
  reactions.stop();
  try { ctx.bot.removeAllListeners(); } catch (error) { /* 已经断开 */ }
  ctx.detach();
}

const hooks = {
  get reactions() {
    return reactions;
  },
  onSpawn() {
    reconnectAttempts = 0;
    ctx.tasks.reset();
    reactions.start();
    const callback = onReadyCallback;
    onReadyCallback = null;
    if (callback) callback();
  },
  stopReactions() {
    reactions.stop();
  },
  onDisconnected(why) {
    // 必须清掉 bot 引用：connectBot 以 bot 非空作为「已在连接」的判据
    detachBot();
    reportConnectFailure(`与服务器断开：${why}`);
    scheduleReconnect();
  },
  onError(message) {
    reportConnectFailure(message);
  },
};

function connectBot() {
  const context = ensureContext();
  if (context.bot) return;
  let mineflayer;
  try {
    mineflayer = require('mineflayer');
  } catch (error) {
    context.emit('bridge_error', { headline: '缺少 mineflayer，先执行 npm install' });
    reportConnectFailure('缺少 mineflayer，先执行 npm install');
    return;
  }

  const auth = settings.auth || 'offline';
  const options = {
    host: settings.host || '127.0.0.1',
    port: Number(settings.port || 25565),
    username: settings.username || 'Koishi',
    auth,
    // mineflayer 默认不自动重生，死后会一直停在死亡界面
    respawn: true,
  };
  if (settings.version) options.version = settings.version;
  if (auth === 'microsoft') {
    // 缓存由 scripts/login_minecraft.js 预先写入；这里只读，缺失时提示去登录。
    // 正版通道下 username 是缓存键，必须与登录脚本用同一个账号；游戏内名字取自档案。
    options.username = settings.auth_account || options.username;
    // 与 scripts/login_minecraft.js 一致；MinecraftJava 的 title 会被 Xbox Live 拒为 403。
    // 显式给 authTitle 后协议库不再补 flow，必须自填，否则 Authflow 构造即报错。
    options.authTitle = settings.auth_title || '00000000441cc96b';
    options.flow = 'live';
    if (settings.profiles_folder) options.profilesFolder = settings.profiles_folder;
    options.onMsaCode = (code) => {
      context.emit('bridge_error', {
        headline: `需要正版登录：${code.verification_uri} 输入 ${code.user_code}`,
      });
    };
  }

  log('minecraft', `连接 ${options.host}:${options.port}，账号 ${options.username}，认证 ${auth}`);
  let bot;
  try {
    bot = mineflayer.createBot(options);
  } catch (error) {
    const message = `连接失败：${error && error.message}`;
    log('minecraft', message);
    context.emit('bridge_error', { headline: message });
    reportConnectFailure(message);
    return;
  }
  context.settings = settings;
  context.attach(bot, perception.freshState());
  // 握手前 bot.registry 还不存在，插件最早只能在 inject_allowed 之后注入
  if (bot.registry) injectPlugins(bot);
  else bot.once('inject_allowed', () => injectPlugins(bot));
  attachHandlers(context, hooks);
}

function disconnect() {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  reconnectAttempts = 0;
  const bot = ctx && ctx.bot;
  if (bot) {
    detachBot();
    try { bot.quit(); } catch (error) { /* 可能已经断开 */ }
  }
  if (ctx) {
    ctx.tasks.reset();
    ctx.state = null;
  }
  onReadyCallback = null;
  onFailedCallback = null;
}

module.exports = {
  name: 'minecraft',

  ops() {
    return ops.declarations();
  },

  connect(gameSettings, emitFn, onReady, onFailed) {
    settings = gameSettings || {};
    emitEvent = emitFn || (() => {});
    onReadyCallback = typeof onReady === 'function' ? onReady : null;
    onFailedCallback = typeof onFailed === 'function' ? onFailed : null;
    reconnectAttempts = 0;
    ensureContext();
    ctx.settings = settings;
    connectBot();
  },

  disconnect,

  call(op, args, options) {
    return ops.call(ensureContext(), op, args, options);
  },
};
