'use strict';

/** 脚本入口：把一段 JS 放进沙箱跑，按调用签名归并内部 op 的调用结果。 */

const { Op } = require('../../../runtime/op');
const script = require('../script');
const { vecOf } = require('../util');

// 保留最近这么多条不同签名的步骤，避免长脚本把回执撑大
const MAX_STEPS = 20;
// 回执里带的背包摘要最多列这么多种
const SNAPSHOT_ITEMS = 6;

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
    try {
      return await script.run(this.ctx, this.args, this, (opName, payload) =>
        this._invoke(opName, payload));
    } catch (error) {
      // 取消交给基类收口，其余把原因、日志与现场一次写进回执
      if (!(error instanceof script.ScriptError) || error.kind === 'script_cancelled') {
        throw error;
      }
      const tail = error.logs.length ? `；最后几行日志：${error.logs.join(' / ')}` : '';
      return {
        ok: false,
        code: error.kind,
        reason: `${this._causeOf(error)}${tail}；${this._aftermath()}`,
      };
    }
  }

  /** 出错原因与怎么改。 */
  _causeOf(error) {
    if (error.kind === 'script_syntax') {
      const where = error.line
        ? `代码第 ${error.line} 行语法错误：${error.sourceText}（${error.message}）`
        : `语法错误：${error.message}`;
      return `${where}；检查括号与引号是否配对`;
    }
    if (error.kind === 'script_runtime') {
      const where = error.line
        ? `代码第 ${error.line} 行出错：${error.sourceText}（${error.message}）`
        : `代码出错：${error.message}`;
      // op 名写错时 V8 只报 is not a function，补一句改法
      const fix = /is not a function/.test(error.message)
        ? 'op 名写错了：用清单里的下划线名字，如 find_block、goto_block'
        : '确认上一步的返回值在这里确实存在';
      return `${where}；${fix}`;
    }
    if (error.kind === 'script_invalid') return '把要做的操作写成 JS 传给 code';
    return error.message;
  }

  /** 失败回执的补充段：已经动过的部分、当下的现场、下一步。 */
  _aftermath() {
    const parts = [];
    const done = this._completed();
    if (done) parts.push(`已经做完的步骤：${done}；这些别再重跑`);
    else parts.push('还没有任何一步成功');
    const now = this._snapshotLine();
    if (now) parts.push(`现在的状态：${now}`);
    parts.push('改完再提交一次，想看完整调用记录就调 script_status');
    return parts.join('；');
  }

  /** 当下的现场：坐标、血量、饥饿、背包与手持。 */
  _snapshotLine() {
    const bot = this.ctx && this.ctx.bot;
    if (!bot || !bot.entity) return '';
    const parts = [];
    const at = vecOf(bot.entity);
    if (at) parts.push(`在 ${at.x}, ${at.y}, ${at.z}`);
    if (typeof bot.health === 'number') parts.push(`血 ${Math.round(bot.health)}/20`);
    if (typeof bot.food === 'number') parts.push(`饥饿 ${Math.round(bot.food)}/20`);
    let bag = [];
    try {
      bag = bot.inventory && typeof bot.inventory.items === 'function'
        ? bot.inventory.items() : [];
    } catch (error) {
      bag = [];
    }
    if (bag.length) {
      const rows = bag.slice(0, SNAPSHOT_ITEMS).map((item) => `${item.name}×${item.count}`);
      const rest = bag.length > SNAPSHOT_ITEMS ? ` 等 ${bag.length} 种` : '';
      parts.push(`背包 ${rows.join('、')}${rest}`);
    }
    const held = bot.entity.equipment && bot.entity.equipment[0];
    if (held && held.name) parts.push(`手持 ${held.name}`);
    return parts.join('，');
  }

  /** 已成功步骤的一句话摘要，同签名合并计数。 */
  _completed() {
    const rows = [];
    for (const step of this.steps) {
      if (step.status !== 'done') continue;
      const times = step.count > 1 ? `×${step.count}` : '';
      rows.push(`${step.key}${times}`);
    }
    return rows.join('、');
  }

  /** 外部取消时把正在跑的那一步也停掉；打断原因带上已经动过的部分。 */
  cancel(reason) {
    if (this.cancelled) return;
    super.cancel(reason);
    if (this._active) this._active.cancel(reason);
    this.reason = `${this.reason}；${this._aftermath()}`;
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