'use strict';

/** 脚本入口：把一段 JS 放进沙箱跑，按调用签名归并内部 op 的调用结果。 */

const { Op } = require('../../../runtime/op');
const { dismountVehicle } = require('../primitives');
const script = require('../script');

// 保留最近这么多条不同签名的步骤，避免长脚本把回执撑大
const MAX_STEPS = 20;
// 第二个脚本落在同一份 bot 上会与在跑的那段交叉操作
const BUSY_REASON = '有脚本还在跑，等它结束再提交';

// 需要双脚着地的 op：上载具时执行这些之前先下来，其余动作在载具上照做
const ON_FOOT_OPS = new Set([
  'goto', 'goto_block', 'explore', 'follow', 'collect', 'pillar',
  'fill', 'dig_area', 'place_many', 'container', 'smelt',
  'take_liquid', 'give_to_player', 'pickup', 'breed', 'sleep', 'read_sign',
]);

/** 脚本开始前先起床；载具上的动作由 op 名单决定要不要下地。 */
async function settleBody(bot) {
  if (!bot.isSleeping) return '';
  await bot.wake();
  await new Promise((resolve) => setTimeout(resolve, 200));
  return '先起床';
}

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

  /** 回执的一行：重复调用折成一次，标出次数与累计耗时。 */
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
    // 正在跑的那一份：cancel 靠它找到目标，第二次提交靠它判定忙
    this.active = false;
  }

  /** 上一段脚本没结束就不受理新的，避免两段操作交错。 */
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
        // 语法错、op 失败这些分类要进回执：Python 侧按它给不同的下一步
        this.code = error.kind;
      }
      throw error;
    } finally {
      this.active = false;
    }
  }

  /** 失败与被打断时一回带入出错原文与跑过的步骤：这条回执就是唯一的结果。 */
  toResult() {
    const result = super.toResult();
    if (result.ok !== false) return result;
    const rows = this.failureText ? [this.failureText] : [];
    for (const step of this.steps) rows.push(step.describe());
    if (rows.length) result.reason = [result.reason, ...rows].join('\n');
    return result;
  }

  /** 失败原文：出错行、异常与全部日志，不做归类或截取。 */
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
    // 沙箱绑定已按 scriptable 过滤，这里再挡一次不走绑定的调用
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

  /** 同签名的调用合并成一条，只记次数与最后一次结果。 */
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