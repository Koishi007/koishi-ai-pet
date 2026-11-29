'use strict';

/** 运行时上下文：连接、配置、感知缓存、事件出口与任务执行器；一次连接一个实例。 */
class RuntimeContext {
  constructor(options) {
    const opts = options || {};
    this.emit = opts.emit || (() => {});
    this.settings = opts.settings || {};
    this.bot = null;
    this.state = null;
    this.tasks = null;
    // 最近收到的服务器消息与「能不能执行指令」的自检结果
    this.replies = [];
    this.commandAccess = { allowed: null, reason: '' };
  }

  attach(bot, state) {
    this.bot = bot;
    this.state = state;
  }

  detach() {
    this.bot = null;
    this.state = null;
    this.replies = [];
    this.commandAccess = { allowed: null, reason: '' };
  }

  /** 记一条服务器消息，只留最近 20 条。 */
  noteReply(text) {
    if (!text) return;
    this.replies.push({ at: Date.now(), text: String(text) });
    if (this.replies.length > 20) this.replies.shift();
  }
}

module.exports = { RuntimeContext };
