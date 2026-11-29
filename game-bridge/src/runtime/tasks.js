'use strict';

/** 任务执行器：串行队列、计划内联执行、回执拼装；不认识任何具体游戏。 */

const { log } = require('../log');

const DEFAULT_MAX_STEPS = 32;
const DEFAULT_PLAN_TIMEOUT_MS = 300000;

class TaskRunner {
  constructor(options) {
    const opts = options || {};
    this._emit = opts.emit || (() => {});
    this._dispatch = opts.dispatch || (async () => ({ ok: true, data: {} }));
    this._onAbort = opts.onAbort || (() => {});
    this._validatePlan = opts.validatePlan || (() => '');
    this._maxSteps = Math.max(1, Number(opts.maxSteps) || DEFAULT_MAX_STEPS);
    this._planTimeoutMs = Math.max(0, Number(opts.planTimeoutMs) || DEFAULT_PLAN_TIMEOUT_MS);
    this._now = opts.now || (() => Date.now());
    this._current = null;
    this._queue = [];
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

  /** 当前任务与排队数的只读快照。 */
  snapshot() {
    const active = this.latest();
    return {
      op: active ? active.op : '',
      state: active ? active.state : '',
      steps: active && Array.isArray(active.steps) ? active.steps.length : 0,
      queued: this._queue.length,
    };
  }

  /**
   * 入队并立即返回受理。同一次计划内部的步骤走 `dispatch` 的内联路径，不进队列。
   */
  enqueue(op, args, run) {
    const task = {
      op, state: 'queued', args, run, cancelled: false, startedAt: 0, steps: [],
    };
    this._queue.push(task);
    log('tasks', `${op} 受理，排队 ${this._queue.length + (this._current ? 1 : 0)}`);
    this._drain();
    return {
      ok: true,
      data: {
        headline: `${op} 已受理`,
        task: { op, state: task.state, queued: this._queue.length + (this._current ? 1 : 0) },
      },
    };
  }

  /** 计划能不能受理：步数与步骤校验，返回空串表示可用。 */
  checkPlan(steps) {
    const list = Array.isArray(steps) ? steps : [];
    if (!list.length) return 'steps 为空';
    if (list.length > this._maxSteps) return `一次最多 ${this._maxSteps} 步`;
    return this._validatePlan(list) || '';
  }

  /** 一条计划：顺序执行，某步失败或被打断即停。 */
  enqueuePlan(steps) {
    const list = Array.isArray(steps) ? steps : [];
    const problem = this.checkPlan(list);
    if (problem) return { ok: false, code: 'bad_plan', reason: problem };
    const task = {
      op: 'plan', state: 'queued', args: { steps: list }, cancelled: false,
      startedAt: 0, steps: [], run: (current) => this._runPlan(list, current),
    };
    this._queue.push(task);
    log('tasks', `plan 受理，${list.length} 步`);
    this._drain();
    return {
      ok: true,
      data: {
        headline: `计划 ${list.length} 步已受理`,
        task: { op: task.op, state: task.state, queued: this._queue.length + (this._current ? 1 : 0) },
      },
    };
  }

  /** 停下当前任务与排队任务；正在跑的那条发一条被打断的回执。 */
  abort(reason) {
    const current = this._current;
    const dropped = this._queue.length;
    if (current) {
      current.cancelled = true;
      current.state = 'cancelled';
    }
    for (const task of this._queue) {
      task.cancelled = true;
      task.state = 'cancelled';
    }
    this._current = null;
    this._queue = [];
    if (current) log('tasks', `${current.op} 打断（${reason}），丢弃 ${dropped} 个`);
    try {
      this._onAbort(reason);
    } catch (error) {
      this._emit('bridge_error', { headline: `打断时清理失败：${error && error.message}` });
    }
    if (current) this.emitTaskDone(current, { ok: false, interrupted: true, reason });
    return { current, dropped };
  }

  /** 主动结束当前任务（不是打断）：发一条完成回执并继续队列。 */
  settleCurrent(note) {
    const current = this._current;
    if (!current) return false;
    current.cancelled = true;
    current.state = 'cancelled';
    this._current = null;
    this.emitTaskDone(current, { ok: true, note });
    this._drain();
    return true;
  }

  /** 断线、死亡时静默清空：不发回执。 */
  reset() {
    const dropped = (this._current ? 1 : 0) + this._queue.length;
    if (dropped) log('tasks', `清空 ${dropped} 个任务`);
    if (this._current) {
      this._current.cancelled = true;
      this._current.state = 'cancelled';
    }
    for (const task of this._queue) {
      task.cancelled = true;
      task.state = 'cancelled';
    }
    this._current = null;
    this._queue = [];
  }

  /** 一条任务回执：完成、失败、被打断都走这里；计划的每步结果逐行附在 headline 里。 */
  emitTaskDone(task, opts) {
    const options = opts || {};
    const steps = Array.isArray(task.steps) ? task.steps : [];
    const head = options.note || (options.ok
      ? `${task.op} 完成`
      : options.interrupted
        ? `${task.op} 被打断（${options.reason || '外部原因'}）`
        : `${task.op} 失败：${options.error || '未知原因'}`);
    const lines = steps.map((step, index) => {
      const mark = step.ok === false ? '✗' : '✓';
      const detail = step.headline ? ` ${step.headline}` : '';
      return `${mark} ${index + 1}. ${step.op}${detail}`;
    });
    this._emit('task_done', {
      headline: [head, ...lines].join('\n'),
      kind: task.op,
      ok: Boolean(options.ok),
      urgent: !options.ok,
      severity: options.ok ? 0 : 10,
      key: `task_done:${task.op}`,
      steps: steps.length,
    });
  }

  

  _drain() {
    if (this._current) return;
    const next = this._queue.shift();
    if (!next) return;
    if (next.cancelled) {
      this._drain();
      return;
    }
    this._current = next;
    next.state = 'running';
    next.startedAt = this._now();
    log('tasks', `${next.op} 开始`);
    Promise.resolve()
      .then(() => next.run(next))
      .then((result) => {
        if (next.cancelled) return;
        // 动作 op 用 {ok:false} 表示拒绝，这类结果按失败处理，
        // 否则回执会显示完成而实际没做任何事
        if (result && result.ok === false) {
          throw new Error(result.reason || result.code || '失败');
        }
        next.state = 'done';
        log('tasks', `${next.op} 完成 ${this._now() - next.startedAt}ms`);
        this._finish(next);
        this.emitTaskDone(next, { ok: true, note: `${next.op} 完成${detailOf(result)}` });
      })
      .catch((error) => {
        if (next.cancelled) return;
        next.state = 'failed';
        next.error = error && error.message;
        log('tasks', `${next.op} 失败 ${this._now() - next.startedAt}ms：${next.error}`);
        this._finish(next);
        this.emitTaskDone(next, { ok: false, error: next.error });
      });
  }

  _finish(task) {
    if (this._current === task) this._current = null;
    this._drain();
  }

  async _runPlan(steps, current) {
    const deadline = this._now() + this._planTimeoutMs;
    for (let index = 0; index < steps.length; index += 1) {
      if (current.cancelled) throw new Error(`第 ${index + 1} 步之前被打断`);
      if (this._now() > deadline) throw new Error(`计划超过 ${this._planTimeoutMs / 1000} 秒`);
      const step = steps[index] || {};
      try {
        const result = await this._dispatch(String(step.op), step.args || {},
                                            { inline: true, task: current });
        if (result && result.ok === false) {
          throw new Error(result.reason || result.code || '失败');
        }
        current.steps.push({
          op: step.op,
          ok: true,
          headline: (result && result.data && result.data.headline) || '',
        });
      } catch (error) {
        current.steps.push({
          op: step.op,
          ok: false,
          headline: (error && error.message) || '失败',
        });
        log('tasks', `计划第 ${index + 1} 步 ${step.op} 失败：${error && error.message}`);
        throw error;
      }
    }
    return { headline: `计划 ${steps.length} 步完成` };
  }
}

/** 任务体自己给的结果文案：异步 op 的受理回执只有「已受理」，结果得靠这条带出去。 */
function detailOf(result) {
  const headline = result && result.data && result.data.headline;
  return headline ? `：${headline}` : '';
}

module.exports = { TaskRunner, DEFAULT_MAX_STEPS, DEFAULT_PLAN_TIMEOUT_MS };
