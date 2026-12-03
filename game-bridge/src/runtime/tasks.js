'use strict';

/** 任务执行器：串行队列与回执拼装；只认 Op 契约，不认识任何具体游戏。 */

const { log } = require('../log');

class TaskRunner {
  constructor(options) {
    const opts = options || {};
    this._emit = opts.emit || (() => {});
    this._onAbort = opts.onAbort || (() => {});
    this._current = null;
    this._queue = [];
    // 取消后任务体还在收尾；这个 promise 落定前不启动下一条，避免两条动作在桥上重叠
    this._pendingDone = null;
  }

  /** 当前任务；没有则 null。 */
  get current() {
    return this._current;
  }

  /** 当前任务，没有则排在最前的那条；都没有是 null。 */
  latest() {
    if (this._current) return this._current;
    return this._queue.length ? this._queue[0] : null;
  }

  /** 正在跑或排队的任务里有这个名字。 */
  contains(name) {
    if (this._current && this._current.name === name) return true;
    return this._queue.some((op) => op.name === name);
  }

  /** 当前任务、排队数与已运行时长的只读快照。 */
  snapshot() {
    const active = this.latest();
    const running = Boolean(this._current && active === this._current);
    return {
      op: active ? active.name : '',
      state: active ? active.status : '',
      queued: this._queue.length,
      running,
      elapsed_ms: running ? active.elapsedMs : 0,
    };
  }

  /** 入队并立即返回受理；脚本内部的步骤走 call() 的内联路径，不进队列。 */
  enqueue(op) {
    this._queue.push(op);
    const pending = this._queue.length + (this._current ? 1 : 0);
    log('tasks', `${op.name} 受理，排队 ${pending}`);
    this._drain();
    return {
      ok: true,
      data: {
        headline: `${op.name} 已受理`,
        task: { op: op.name, state: op.status, queued: pending },
      },
    };
  }

  /** 停下当前任务与排队任务；正在跑的那条发一条被打断的回执。 */
  abort(reason) {
    const current = this._current;
    const dropped = this._queue.length;
    if (current) {
      current.cancel(reason);
      current.settled = true;
    }
    for (const op of this._queue) {
      op.cancel(reason);
      op.settled = true;
      // 排队中的调用也已受理，模型那边还挂着，静默丢弃会留下一条没有回执的调用
      this.emitTaskDone(op, { ok: false, interrupted: true, queued: true, reason });
    }
    this._current = null;
    this._queue = [];
    if (current) log('tasks', `${current.name} 打断（${reason}），丢弃 ${dropped} 个`);
    try {
      this._onAbort(reason);
    } catch (error) {
      this._emit('bridge_error', { headline: `打断时清理失败：${error && error.message}` });
    }
    if (current) {
      // 任务体在 cancel 里可以补自己的说明，那个比调用方的 reason 详细
      this.emitTaskDone(current, {
        ok: false, interrupted: true, reason: current.reason || reason,
      });
      this._holdUntilDone(current);
    }
    return { current, dropped };
  }

  /** 主动结束当前任务（不是打断）：发一条完成回执并继续队列。 */
  settleCurrent(note) {
    const current = this._current;
    if (!current) return false;
    current.cancel(note);
    current.settled = true;
    this._current = null;
    this.emitTaskDone(current, { ok: true, note });
    this._holdUntilDone(current);
    return true;
  }

  /** 断线、死亡时静默清空：不发回执。 */
  reset() {
    const dropped = (this._current ? 1 : 0) + this._queue.length;
    if (dropped) log('tasks', `清空 ${dropped} 个任务`);
    const current = this._current;
    if (current) {
      current.cancel('重置');
      current.settled = true;
    }
    for (const op of this._queue) {
      op.cancel('重置');
      op.settled = true;
    }
    this._current = null;
    this._queue = [];
    if (current) this._holdUntilDone(current);
  }

  /** 一条任务回执：完成、失败、被打断都走这里。 */
  emitTaskDone(op, opts) {
    const options = opts || {};
    const progress = options.interrupted && !options.queued && typeof op.progress === 'function'
      ? op.progress()
      : '';
    const head = options.note || (options.ok
      ? `${op.name} 完成`
      : options.queued
        ? `${op.name} 还没开始就被打断（${options.reason || '外部原因'}）`
        : options.interrupted
          ? `${op.name} 被打断（${options.reason || '外部原因'}）${progress ? `，${progress}` : ''}`
          : `${op.name} 失败：${options.error || '未知原因'}`);
    this._emit('task_done', {
      headline: head,
      kind: op.name,
      tool_call_id: op.toolCallId,
      ok: Boolean(options.ok),
      urgent: !options.ok,
      severity: options.ok ? 0 : 10,
      key: `task_done:${op.name}`,
    });
  }

  _drain() {
    if (this._current || this._pendingDone) return;
    const next = this._queue.shift();
    if (!next) return;
    if (next.settled) {
      this._drain();
      return;
    }
    this._current = next;
    log('tasks', `${next.name} 开始`);
    Promise.resolve()
      .then(() => next.run())
      .then(() => {
        // 已经被 abort / settleCurrent 结掉的任务不再发第二条回执
        if (next.settled) return;
        if (next.status === 'failed') {
          log('tasks', `${next.name} 失败 ${next.elapsedMs}ms：${next.error}`);
          this._finish(next);
          this.emitTaskDone(next, { ok: false, error: next.error });
          return;
        }
        if (next.status === 'cancelled') {
          log('tasks', `${next.name} 被打断 ${next.elapsedMs}ms`);
          this._finish(next);
          this.emitTaskDone(next, { ok: false, interrupted: true, reason: next.reason });
          return;
        }
        log('tasks', `${next.name} 完成 ${next.elapsedMs}ms`);
        this._finish(next);
        this.emitTaskDone(next, { ok: true, note: `${next.name} 完成${detailOf(next)}` });
      })
      .catch((error) => {
        if (next.settled) return;
        next.settled = true;
        log('tasks', `${next.name} 失败 ${next.elapsedMs}ms：${error && error.message}`);
        this._finish(next);
        this.emitTaskDone(next, { ok: false, error: error && error.message });
      });
  }

  /** 取消或结算后等任务体收尾，再放行队列。 */
  _holdUntilDone(op) {
    const release = () => {
      this._pendingDone = null;
      this._drain();
    };
    this._pendingDone = Promise.resolve(op.done).then(release, release);
  }

  _finish(op) {
    if (this._current === op) this._current = null;
    this._drain();
  }
}

/** 任务体自己给的结果文案：异步 op 的受理回执只有「已受理」，结果得靠这条带出去。 */
function detailOf(op) {
  return op && op.headline ? `：${op.headline}` : '';
}

module.exports = { TaskRunner };