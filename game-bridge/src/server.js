'use strict';

/** WS 服务端：单条连接、token 校验、op 路由与事件广播；只绑回环地址，token 走环境变量。 */

const { WebSocketServer } = require('ws');
const registry = require('./games/registry');
const protocol = require('./protocol');
const { Throttle, CLASSES } = require('./throttle');

const REPLY_TIMEOUT_MS = 10000;

/** 对端已关闭时 send 会抛错；回包失败只意味着调用方等超时，不值得让桥崩。 */
function send(socket, text) {
  if (!socket || socket.readyState !== 1) return;
  try {
    socket.send(text);
  } catch (error) {
    // 连接刚断开，丢弃回包
  }
}

class BridgeServer {
  constructor(options) {
    this.token = options.token;
    this.game = options.game;
    this.port = options.port || 0;
    this.host = options.host || '127.0.0.1';
    this.windows = options.windows || { urgent: 1000, normal: 2000 };
    this.onReady = options.onReady || (() => {});
    this._wss = null;
    this._client = null;
    this._authenticated = false;
    this._impl = null;
    this._throttle = new Throttle(this.windows);
    this._flushTimer = null;
  }

  listen() {
    return new Promise((resolve, reject) => {
      this._wss = new WebSocketServer({ host: this.host, port: this.port });
      this._wss.on('listening', () => {
        this.port = this._wss.address().port;
        resolve(this.port);
      });
      this._wss.on('error', reject);
      this._wss.on('connection', (socket) => this._onConnection(socket));
    });
  }

  _onConnection(socket) {
    if (this._client && this._client !== socket) {
      socket.close(1013, 'busy');
      return;
    }
    this._client = socket;
    this._authenticated = false;
    socket.on('message', (raw) => this._onMessage(socket, raw.toString()));
    socket.on('close', () => {
      if (this._client === socket) {
        this._client = null;
        this._authenticated = false;
      }
    });
  }

  _onMessage(socket, raw) {
    const parsed = protocol.parse(raw);
    if (!parsed.ok) {
      send(socket, protocol.reply('', false, { code: parsed.code, reason: parsed.reason }));
      return;
    }
    const message = parsed.message;
    if (message.type === 'hello') {
      this._onHello(socket, message);
      return;
    }
    if (message.type === 'call') {
      this._onCall(socket, message);
      return;
    }
    send(socket, protocol.reply(message.id || '', false, { code: protocol.CODES.BAD_MESSAGE }));
  }

  _onHello(socket, message) {
    const checked = protocol.validateHello(message);
    if (!checked.ok) {
      const extra = { code: checked.code };
      if (checked.supported) extra.supported = checked.supported;
      send(socket, protocol.reply(message.id, false, extra));
      socket.close();
      return;
    }
    if (message.token !== this.token) {
      send(socket, protocol.reply(message.id, false, { code: protocol.CODES.UNAUTHORIZED }));
      socket.close();
      return;
    }

    this._authenticated = true;
    this._impl = registry.get(this.game);
    if (!this._impl) {
      send(socket, protocol.reply(message.id, false, {
        code: protocol.CODES.UNKNOWN_OP, reason: `未登记的游戏：${this.game}`,
      }));
      return;
    }

    send(socket, protocol.reply(message.id, true, { game: this.game }));
    this._connectGame();
  }

  _connectGame() {
    const emit = (name, payload) => this._offerEvent(name, payload);
    const onReady = () => this._broadcast(protocol.event('ready', {
      game: this.game,
      catalog: this._impl.catalog(),
    }));
    const onFailed = (headline) => this._broadcast(protocol.event('ready_failed', {
      headline: headline || '连接失败',
    }));
    this._impl.connect(this.settings || {}, emit, onReady, onFailed);
  }

  _offerEvent(name, payload) {
    const meta = (payload && payload.__delivery) || {};
    const eventClass = meta.cls || CLASSES.IMMEDIATE;
    const mergeKey = meta.key || name;
    const severity = (payload && payload.severity) || meta.severity;
    const decision = this._throttle.offer(eventClass, mergeKey, payload, severity);
    if (decision.emit) {
      this._broadcast(protocol.event(name, payload));
      return;
    }
    this._scheduleFlush();
  }

  _scheduleFlush() {
    if (this._flushTimer) return;
    const delay = this._throttle.nextDelay();
    if (delay === null) return;
    this._flushTimer = setTimeout(() => {
      this._flushTimer = null;
      for (const item of this._throttle.flush()) {
        const { __event, ...body } = item.payload;
        this._broadcast(protocol.event(__event || 'event', body));
      }
      this._scheduleFlush();
    }, delay);
    if (this._flushTimer.unref) this._flushTimer.unref();
  }

  async _onCall(socket, message) {
    if (!this._authenticated) {
      send(socket, protocol.reply(message.id, false, { code: protocol.CODES.UNAUTHORIZED }));
      return;
    }
    const checked = protocol.validateCall(message);
    if (!checked.ok) {
      send(socket, protocol.reply(message.id, false, { code: checked.code, reason: checked.reason }));
      return;
    }
    if (!this._impl) {
      send(socket, protocol.reply(message.id, false, { code: protocol.CODES.NOT_CONNECTED }));
      return;
    }

    const entry = this._impl.catalog().find((op) => op.name === message.op);
    if (!entry) {
      send(socket, protocol.reply(message.id, false, {
        code: protocol.CODES.UNKNOWN_OP, reason: message.op,
      }));
      return;
    }
    // 免得等结果的 op 先被这里的兜底超时掐掉
    const guardMs = Math.max(REPLY_TIMEOUT_MS, Number(entry.timeout || 0) * 1000 + 1000);
    let timer = null;
    let timedOut = false;
    const guard = new Promise((resolve) => {
      timer = setTimeout(() => {
        timedOut = true;
        resolve({ ok: false, code: protocol.CODES.TIMEOUT });
      }, guardMs);
      if (timer.unref) timer.unref();
    });

    try {
      const result = await Promise.race([this._impl.call(message.op, checked.args,
        { toolCallId: checked.toolCallId }), guard]);
      clearTimeout(timer);
      if (timedOut && this._impl) {
        // 兜底超时后动作还在跑，顺手停掉，别让桥继续操作世界
        this._impl.call('cancel', {}, {}).catch(() => {});
      }
      if (result && result.ok === false) {
        send(socket, protocol.reply(message.id, false, {
          code: result.code || protocol.CODES.OP_FAILED, reason: result.reason,
        }));
        return;
      }
      send(socket, protocol.reply(message.id, true, { data: (result && result.data) || {} }));
    } catch (error) {
      clearTimeout(timer);
      send(socket, protocol.reply(message.id, false, {
        code: (error && error.code) || protocol.CODES.OP_FAILED,
        reason: String(error && error.message || error),
      }));
    }
  }

  _broadcast(text) {
    send(this._client, text);
  }

  close() {
    if (this._flushTimer) {
      clearTimeout(this._flushTimer);
      this._flushTimer = null;
    }
    this._throttle.clear();
    if (this._impl) {
      try { this._impl.disconnect(); } catch (error) { /* 关闭阶段的失败不阻断退出 */ }
      this._impl = null;
    }
    if (this._client) {
      try { this._client.close(); } catch (error) { /* 同上 */ }
      this._client = null;
    }
    if (this._wss) {
      this._wss.close();
      this._wss = null;
    }
  }
}

module.exports = { BridgeServer, REPLY_TIMEOUT_MS };
