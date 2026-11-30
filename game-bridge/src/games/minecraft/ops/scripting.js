'use strict';

/** 脚本入口：把一段 JS 放进沙箱跑，逐次记录内部 op 的调用结果。 */

const { Op } = require('../../../runtime/op');
const script = require('../script');

// 保留最近这么多步，避免长脚本把回执撑大
const MAX_STEPS = 50;

class ScriptOp extends Op {
  constructor(name, ctx, args, options) {
    const opts = options || {};
    const requested = Number((args && args.timeout) || script.DEFAULT_TIMEOUT_MS);
    const timeoutMs = Math.min(script.MAX_TIMEOUT_MS, Math.max(1000, requested));
    super(name, ctx, args, { ...opts, timeoutMs });
    this.steps = [];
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
    try {
      await op.run();
      return op.toResult();
    } finally {
      this._active = null;
      this.steps.push(op);
      if (this.steps.length > MAX_STEPS) this.steps.shift();
    }
  }
}

module.exports = { ScriptOp, MAX_STEPS };