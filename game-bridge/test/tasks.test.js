'use strict';

const test = require('node:test');
const assert = require('node:assert');

const { TaskRunner } = require('../src/runtime/tasks');

/** 让队列里的 Promise 链跑完：每步都是立即兑现的微任务。 */
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

function makeRunner(overrides) {
  const events = [];
  const runner = new TaskRunner({
    emit: (name, payload) => events.push({ name, payload }),
    dispatch: async (op) => ({ ok: true, data: { headline: op === 'goto' ? '走到目标点' : '挖开了' } }),
    validatePlan: () => '',
    maxSteps: 4,
    ...overrides,
  });
  return { runner, events };
}

function doneEvents(events) {
  return events.filter((event) => event.name === 'task_done').map((event) => event.payload);
}

test('任务按入队顺序串行执行', async () => {
  const order = [];
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const { runner } = makeRunner();
  runner.enqueue('dig', {}, async () => { order.push('dig'); await gate; });
  runner.enqueue('place', {}, async () => { order.push('place'); });

  await tick();
  assert.deepStrictEqual(order, ['dig']);

  release();
  await tick();
  assert.deepStrictEqual(order, ['dig', 'place']);
});

test('完成的回执带 kind、ok 与步骤数', async () => {
  const { runner, events } = makeRunner();
  runner.enqueue('dig', {}, async () => {});
  await tick();

  const [payload] = doneEvents(events);
  assert.strictEqual(payload.headline, 'dig 完成');
  assert.strictEqual(payload.kind, 'dig');
  assert.strictEqual(payload.ok, true);
  assert.strictEqual(payload.urgent, false);
  assert.strictEqual(payload.steps, 0);
  assert.strictEqual(payload.key, 'task_done:dig');
});

test('失败的回执带原因并标急', async () => {
  const { runner, events } = makeRunner();
  runner.enqueue('goto', {}, async () => { throw new Error('走不过去'); });
  await tick();

  const [payload] = doneEvents(events);
  assert.strictEqual(payload.headline, 'goto 失败：走不过去');
  assert.strictEqual(payload.ok, false);
  assert.strictEqual(payload.urgent, true);
  assert.strictEqual(payload.severity, 10);
});

test('计划按顺序内联执行，只发一条回执', async () => {
  const calls = [];
  const { runner, events } = makeRunner({
    dispatch: async (op, args, options) => {
      calls.push(op);
      assert.strictEqual(options.inline, true);
      return { ok: true, data: { headline: op === 'goto' ? '走到目标点' : '挖开了' } };
    },
  });
  const result = runner.enqueuePlan([{ op: 'goto' }, { op: 'dig' }]);
  assert.strictEqual(result.data.headline, '计划 2 步已受理');

  await tick();
  assert.deepStrictEqual(calls, ['goto', 'dig']);
  const payloads = doneEvents(events);
  assert.strictEqual(payloads.length, 1);
  assert.strictEqual(payloads[0].headline, 'plan 完成\n✓ 1. goto 走到目标点\n✓ 2. dig 挖开了');
  assert.strictEqual(payloads[0].steps, 2);
});

test('计划某步失败即停，后面的步骤不再执行', async () => {
  const calls = [];
  const { runner, events } = makeRunner({
    dispatch: async (op) => {
      calls.push(op);
      if (op === 'dig') return { ok: false, code: 'no_block', reason: '该坐标没有方块' };
      return { ok: true, data: { headline: '走到目标点' } };
    },
  });
  runner.enqueuePlan([{ op: 'goto' }, { op: 'dig' }, { op: 'place' }]);
  await tick();

  assert.deepStrictEqual(calls, ['goto', 'dig']);
  const [payload] = doneEvents(events);
  assert.strictEqual(
    payload.headline, 'plan 失败：该坐标没有方块\n✓ 1. goto 走到目标点\n✗ 2. dig 该坐标没有方块');
  assert.strictEqual(payload.ok, false);
});

test('打断时发回执并清空排队', async () => {
  const aborted = [];
  const { runner, events } = makeRunner({ onAbort: (reason) => aborted.push(reason) });
  runner.enqueue('dig', {}, () => new Promise(() => {}));
  runner.enqueuePlan([{ op: 'goto' }]);
  await tick();

  const stopped = runner.abort('挨打');
  assert.strictEqual(stopped.current.op, 'dig');
  assert.strictEqual(stopped.dropped, 1);
  assert.deepStrictEqual(aborted, ['挨打']);

  const [payload] = doneEvents(events);
  assert.strictEqual(payload.headline, 'dig 被打断（挨打）');
  assert.strictEqual(payload.ok, false);
});

test('计划步数超限与自定义校验都在入队前拒绝', async () => {
  const { runner, events } = makeRunner({ maxSteps: 2 });
  const over = runner.enqueuePlan([{ op: 'dig' }, { op: 'dig' }, { op: 'dig' }]);
  assert.strictEqual(over.code, 'bad_plan');
  assert.match(over.reason, /最多 2 步/);

  const rejected = makeRunner({ validatePlan: (steps) => (steps[0].op === 'plan' ? '不支持' : '') });
  const nested = rejected.runner.enqueuePlan([{ op: 'plan' }]);
  assert.deepStrictEqual(nested, { ok: false, code: 'bad_plan', reason: '不支持' });

  const empty = runner.enqueuePlan([]);
  assert.deepStrictEqual(empty, { ok: false, code: 'bad_plan', reason: 'steps 为空' });

  await tick();
  assert.deepStrictEqual(doneEvents(events), []);
});

test('快照报告当前任务与排队数', async () => {
  const { runner } = makeRunner();
  assert.deepStrictEqual(runner.snapshot(), { op: '', state: '', steps: 0, queued: 0 });

  runner.enqueue('dig', {}, () => new Promise(() => {}));
  runner.enqueue('place', {}, async () => {});
  await tick();

  const snapshot = runner.snapshot();
  assert.strictEqual(snapshot.op, 'dig');
  assert.strictEqual(snapshot.state, 'running');
  assert.strictEqual(snapshot.queued, 1);
});

test('主动结束当前任务发完成回执并继续队列', async () => {
  const { runner, events } = makeRunner();
  runner.enqueue('follow', {}, () => new Promise(() => {}));
  await tick();

  assert.strictEqual(runner.settleCurrent('停止跟随'), true);
  const [payload] = doneEvents(events);
  assert.strictEqual(payload.headline, '停止跟随');
  assert.strictEqual(payload.ok, true);
  assert.strictEqual(runner.current, null);
});

test('reset 静默清空，不发回执', async () => {
  const { runner, events } = makeRunner();
  runner.enqueue('dig', {}, () => new Promise(() => {}));
  await tick();

  runner.reset();
  assert.strictEqual(runner.current, null);
  assert.strictEqual(runner.snapshot().queued, 0);
  assert.deepStrictEqual(doneEvents(events), []);
});
