'use strict';

/** 脚本入口：把一段 JS 放进沙箱跑，按调用签名归并内部 op 的调用结果。 */

const { Op } = require('../../../runtime/op');
const script = require('../script');

// 保留最近这么多条不同签名的步骤，避免长脚本把回执撑大
const MAX_STEPS = 20;

/** 一条步骤：同签名的调用合并成一条，只记次数与最后一次结果。 */
class Step {
  constructor(op) {
    this.name = op.name;
    this.key = `${op.name}(${JSON.stringify(op.args || {})})`;
    this.count = 0;
    this.status = '';
    this.text = '';
    this.elapsedMs = 0;
    this.absorb(op);
  }

  absorb(op) {
    this.count += 1;
    this.status = op.status;
    this.elapsedMs += op.elapsedMs || 0;
    const done = op.status === 'done';
    this.text = done
      ? (op.headline || '完成')
      : (op.error || op.reason || op.status);
  }

  /** script_status 的一行：重复调用折成一次，标出次数与累计耗时。 */
  describe() {
    const times = this.count > 1 ? ` ×${this.count}` : '';
    const seconds = this.elapsedMs ? ` ${Math.round(this.elapsedMs / 100) / 10}s` : '';
    return `${this.key} ${this.status}${times}：${this.text}${seconds}`;
  }
}

class ScriptOp extends Op {
  constructor(name, ctx, args, options) {
    const opts = options || {};
    const requested = Number((args && args.timeout) || script.DEFAULT_TIMEOUT_MS);
    const timeoutMs = Math.min(script.MAX_TIMEOUT_MS, Math.max(1000, requested));
    super(name, ctx, args, { ...opts, timeoutMs });
    this.steps = [];
    this.calls = 0;
    this._createOp = opts.createOp || (() => null);
    this._active = null;
  }

  async execute() {
    // script_status 从会话上下文取最近一次脚本
    this.ctx.script = this;
    return script.run(this.ctx, this.args, this, (opName, payload) =>
      this._invoke(opName, payload));
  }

  /** 外部取消时把正在跑的那一步也停掉。 */
  cancel(reason) {
    super.cancel(reason);
    if (this._active) this._active.cancel(reason);
  }

  async _invoke(opName, payload) {
    const op = this._createOp(opName, this.ctx, payload || {});
    if (!op) return { ok: false, code: 'unknown_op', reason: opName };
    this._active = op;
    this.calls += 1;
    try {
      await op.run();
      return op.toResult();
    } finally {
      this._active = null;
      this._record(op);
    }
  }

  /** 同签名的调用全局合并成一条：循环里的重复步骤不会把 steps 顶满。 */
  _record(op) {
    const key = `${op.name}(${JSON.stringify(op.args || {})})`;
    const exists = this.steps.find((step) => step.key === key);
    if (exists) {
      exists.absorb(op);
      return;
    }
    this.steps.push(new Step(op));
    if (this.steps.length > MAX_STEPS) this.steps.shift();
  }
}

module.exports = { ScriptOp, Step, MAX_STEPS };