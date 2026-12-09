'use strict';

/** 脚本入口：在沙箱里执行 JS，按调用签名归并内部 op 的结果。 */

const { Op } = require('../../../runtime/op');
const { dismountVehicle } = require('../primitives');
const script = require('../script');

// 回执最多保留的不同签名步骤数
const MAX_STEPS = 20;
// 同一份 bot 上两段脚本会交叉操作
const BUSY_REASON = '有脚本还在跑，等它结束再提交';

// 需要双脚着地的 op：上载具时执行这些之前先下来
const ON_FOOT_OPS = new Set([
  'goto', 'goto_block', 'explore', 'follow', 'collect', 'pillar',
  'fill', 'dig_area', 'place_many', 'container', 'smelt',
  'give_to_player', 'pickup', 'breed', 'sleep', 'read_sign',
]);

/** 脚本开始前先起床；载具上的动作按 op 名单决定是否下地。 */
async function settleBody(bot) {
  if (!bot.isSleeping) return '';
  await bot.wake();
  await new Promise((resolve) => setTimeout(resolve, 200));
  return '先起床';
}

/** 一条步骤：同签名合并，只记次数与最后一次结果。 */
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

  /** 回执一行：重复调用折成一次，标出次数与累计耗时。 */
  describe() {
    const times = this.count > 1 ? ` ×${this.count}` : '';
    const seconds = this.elapsedMs ? ` ${Math.round(this.elapsedMs / 100) / 10}s` : '';
    return `${this.key} ${this.status}${times}：${this.text}${seconds}`;
  }
}

class ScriptOp extends Op {
  constructor(name, ctx, args, options) {
    const opts = options || {};
    const seconds = Number(args && args.timeout);
    const requested = seconds ? seconds * 1000 : script.DEFAULT_TIMEOUT_MS;
    const timeoutMs = Math.min(script.MAX_TIMEOUT_MS, Math.max(1000, requested));
    super(name, ctx, args, { ...opts, timeoutMs });
    this.steps = [];
    this.calls = 0;
    this._createOp = opts.createOp || (() => null);
    this._active = null;
    this.failureText = '';
    // 正在跑的那份：cancel 靠它找目标，第二次提交靠它判定忙
    this.active = false;
  }

  /** 上一段脚本未结束时不接受新脚本。 */
  validate() {
    if (this.ctx.script && this.ctx.script.active) {
      return { ok: false, code: 'script_busy', reason: BUSY_REASON };
    }
    this.ctx.script = this;
    return null;
  }

  async execute() {
    this.ctx.script = this;
    this.active = true;
    try {
      const settled = await settleBody(this.ctx.bot);
      if (settled) this.note(settled);
      return await script.run(this.ctx, this.args, this, (opName, payload) =>
        this._invoke(opName, payload));
    } catch (error) {
      if (error instanceof script.ScriptError) {
        this.failureText = this._failureText(error);
        // 分类进回执：调用方按它决定下一步
        this.code = error.kind;
      }
      throw error;
    } finally {
      this.active = false;
    }
  }

  /** 失败与被打断时回执附上出错原文与已跑步骤。 */
  toResult() {
    const result = super.toResult();
    if (result.ok !== false) return result;
    const rows = this.failureText ? [this.failureText] : [];
    for (const step of this.steps) rows.push(step.describe());
    if (rows.length) result.reason = [result.reason, ...rows].join('\n');
    return result;
  }

  /** 失败原文：出错行、异常与全部日志，不截取。 */
  _failureText(error) {
    const rows = [];
    if (error.line) rows.push(`第 ${error.line} 行：${error.sourceText}`);
    rows.push(error.message);
    for (const line of error.logs) rows.push(`日志：${line}`);
    return rows.join('\n');
  }

  /** 外部取消时把正在跑的那一步也停掉。 */
  cancel(reason) {
    if (this.cancelled) return;
    super.cancel(reason);
    if (this._active) this._active.cancel(reason);
  }


  async _invoke(opName, payload) {
    // scriptable 为 false 的 op 沙箱里没有绑定，这里再挡一次
    const { OPS, validateArgs } = require('../ops');
    if (OPS[opName]?.scriptable === false) {
      return { ok: false, code: 'op_not_callable_from_script', reason: opName };
    }
    const invalid = validateArgs(opName, payload || {});
    if (invalid) return invalid;
    if (ON_FOOT_OPS.has(opName)) {
      const vehicle = await dismountVehicle(this.ctx.bot);
      if (vehicle) this.note(`从 ${vehicle} 上下来`);
    }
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

  /** 同签名合并，只记次数与最后一次结果。 */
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

module.exports = { ScriptOp, Step, MAX_STEPS, BUSY_REASON };