'use strict';

/** 一次 op 执行的生命周期：状态、超时、取消与结果；子类只写 execute()。 */

// 硬超时比本步预算多 1 秒，到点收尾的 op 先上报已做的数量
const SETTLE_MARGIN_MS = 1000;

const STATUS = Object.freeze({
  QUEUED: 'queued',
  RUNNING: 'running',
  DONE: 'done',
  FAILED: 'failed',
  CANCELLED: 'cancelled',
});

/** 参数摘要：长字符串截断，避免脚本整段代码挤进一行。 */
function argsSummary(args) {
  const keys = Object.keys(args || {});
  if (!keys.length) return '';
  return keys.map((key) => {
    const value = args[key];
    if (typeof value !== 'string') return `${key}:${value}`;
    const text = value.length > 24 ? `${value.slice(0, 24)}…` : value;
    return `${key}:"${text}"`;
  }).join(', ');
}

function messageOf(error) {
  return error && error.message ? error.message : String(error);
}

class Op {
  constructor(name, ctx, args, options) {
    const opts = options || {};
    this.name = name;
    this.ctx = ctx;
    this.args = args || {};
    this.status = STATUS.QUEUED;
    this.headline = '';
    this.body = '';
    this.data = {};
    this.error = '';
    this.code = '';
    this.reason = '';
    // 过程说明：技能里发现的事实，收尾时并进正文
    this.notes = [];
    // 0 表示不设上限；异步动作的时长取决于世界，默认不拦
    this.timeoutMs = opts.timeoutMs || 0;
    this.needsBot = opts.needsBot !== false;
    this.toolCallId = opts.toolCallId || '';
    this.startedAt = 0;
    this.finishedAt = 0;
    this._controller = new AbortController();
    this._timer = null;
    this._guardReject = null;
    // 结算时 resolve，供需要等结果的查询 op 挂着等
    this.done = new Promise((resolve) => { this._finishDone = resolve; });
  }

  get cancelled() {
    return this._controller.signal.aborted;
  }

  get elapsedMs() {
    if (!this.startedAt) return 0;
    return Math.max(0, (this.finishedAt || Date.now()) - this.startedAt);
  }

  /** 模板方法：迁移状态、守超时、收口异常；子类不覆盖它。 */
  async run() {
    if (this.status !== STATUS.QUEUED) return this;
    this.status = STATUS.RUNNING;
    this.startedAt = Date.now();
    const guard = new Promise((_, reject) => { this._guardReject = reject; });
    this._armTimeout();
    try {
      const result = await Promise.race([this.execute(), guard]);
      this._settle(result);
      this.status = this.code ? STATUS.FAILED : STATUS.DONE;
      if (this.status === STATUS.FAILED && !this.headline) this.headline = this.error;
    } catch (error) {
      this.status = this.cancelled ? STATUS.CANCELLED : STATUS.FAILED;
      this.error = this.error
        || (this.cancelled ? `已取消：${this.reason || '外部原因'}` : messageOf(error));
      if (!this.headline) this.headline = this.error;
    } finally {
      this._disarmTimeout();
      this._guardReject = null;
      this.finishedAt = Date.now();
      this._finishDone(this);
    }
    return this;
  }

  /** 子类实现；返回 {headline, body, data} 或 {ok:false, code, reason}。 */
  async execute() {
    throw new Error(`op 未实现：${this.name}`);
  }

  /** 外部取消：打断等待并让 run() 尽快收口；排队中的 op 不会跑，这里直接结算。 */
  cancel(reason) {
    if (this.cancelled) return;
    this.reason = reason || '取消';
    this._controller.abort(this.reason);
    if (this._guardReject) this._guardReject(new Error(this.reason));
    if (this.status === STATUS.QUEUED) {
      this.status = STATUS.CANCELLED;
      this.finishedAt = Date.now();
      this._finishDone(this);
    }
  }

  /** 记一条过程说明，成功与失败的回执都会带上。 */
  note(text) {
    if (text) this.notes.push(String(text));
  }

  /** 协议回执：成功带数据，失败带原因与过程说明。 */
  toResult() {
    if (this.status === STATUS.FAILED || this.status === STATUS.CANCELLED) {
      const reason = [this.error || this.reason || '失败', ...this.notes].join('\n');
      return { ok: false, code: this.code || this.status, reason };
    }
    const data = { ...this.data };
    if (this.headline) data.headline = this.headline;
    const body = [this.body, ...this.notes].filter(Boolean).join('\n');
    if (body) data.body = body;
    return { ok: true, data, body };
  }

  /** 一步的一行：哪一步、什么结果、花了多久。 */
  describe() {
    const seconds = this.elapsedMs ? ` ${Math.round(this.elapsedMs / 100) / 10}s` : '';
    const text = this.status === STATUS.DONE
      ? (this.headline || '完成')
      : (this.error || this.reason || this.status);
    return `${this.name}(${argsSummary(this.args)}) ${this.status}：${text}${seconds}`;
  }

  _settle(result) {
    if (!result || typeof result !== 'object') {
      this.headline = result === undefined ? '' : String(result);
      return;
    }
    // 动作 op 用 {ok:false, code} 表示拒绝，保留稳定错误码
    if (result.ok === false) {
      this.code = result.code || 'failed';
      this.error = result.reason || result.code || '失败';
      return;
    }
    const data = result.data || {};
    this.headline = data.headline || result.headline || '';
    this.body = result.body || data.body || '';
    const rest = { ...data };
    delete rest.headline;
    delete rest.body;
    this.data = rest;
  }

  /** 本步剩余预算；没设上限返回 Infinity。 */
  remainingMs() {
    if (!this.timeoutMs) return Infinity;
    return Math.max(0, this.timeoutMs - (Date.now() - this.startedAt));
  }

  /** 子步骤的超时：取子步骤默认值与剩余预算的较小者。 */
  within(defaultMs) {
    const left = this.remainingMs();
    return Number.isFinite(left) ? Math.min(defaultMs, left) : defaultMs;
  }

  _armTimeout() {
    if (!this.timeoutMs) return;
    this._timer = setTimeout(() => {
      const label = this.timeoutMs >= 1000
        ? `${Math.round(this.timeoutMs / 1000)} 秒`
        : `${this.timeoutMs} 毫秒`;
      this.error = `超过 ${label}`;
      this.cancel('超时');
    }, this.timeoutMs + SETTLE_MARGIN_MS);
    if (this._timer.unref) this._timer.unref();
  }

  _disarmTimeout() {
    if (this._timer) clearTimeout(this._timer);
    this._timer = null;
  }
}

module.exports = { Op, STATUS, argsSummary };