'use strict';

const test = require('node:test');
const assert = require('node:assert');

const { TaskRunner } = require('../src/runtime/tasks');
const { Op } = require('../src/runtime/op');

/** 让队列里的 Promise 链跑完：每步都是立即兑现的微任务。 */
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

/** 队列只认 Op 契约：名字、状态、run()、cancel()。 */
class StubOp extends Op {
  constructor(name, run) {
    super(name, {}, {});
    this._run = run;
  }

  async execute() {
    return this._run(this);
  }
}

function makeRunner(overrides) {
  const events = [];
  const runner = new TaskRunner({
    emit: (name, payload) => events.push({ name, payload }),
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
  runner.enqueue(new StubOp('dig', async () => { order.push('dig'); await gate; }));
  runner.enqueue(new StubOp('place', async () => { order.push('place'); }));

  await tick();
  assert.deepStrictEqual(order, ['dig']);

  release();
  await tick();
  assert.deepStrictEqual(order, ['dig', 'place']);
});

test('完成的回执带 kind、ok 与步骤数', async () => {
  const { runner, events } = makeRunner();
  const op = new StubOp('dig', async () => {});
  op.toolCallId = 'call-1';
  runner.enqueue(op);
  await tick();

  const [payload] = doneEvents(events);
  assert.strictEqual(payload.tool_call_id, 'call-1');
  assert.strictEqual(payload.headline, 'dig 完成');
  assert.strictEqual(payload.kind, 'dig');
  assert.strictEqual(payload.ok, true);
  assert.strictEqual(payload.urgent, false);
  assert.strictEqual(payload.key, 'task_done:dig');
});

test('失败的回执带原因并标急', async () => {
  const { runner, events } = makeRunner();
  runner.enqueue(new StubOp('goto', async () => { throw new Error('走不过去'); }));
  await tick();

  const [payload] = doneEvents(events);
  assert.strictEqual(payload.headline, 'goto 失败：走不过去');
  assert.strictEqual(payload.ok, false);
  assert.strictEqual(payload.urgent, true);
  assert.strictEqual(payload.severity, 10);
});

test('打断时发回执并清空排队', async () => {
  const aborted = [];
  const { runner, events } = makeRunner({ onAbort: (reason) => aborted.push(reason) });
  runner.enqueue(new StubOp('dig', () => new Promise(() => {})));
  runner.enqueue(new StubOp('place', () => new Promise(() => {})));
  await tick();

  const stopped = runner.abort('挨打');
  assert.strictEqual(stopped.current.name, 'dig');
  assert.strictEqual(stopped.dropped, 1);
  assert.deepStrictEqual(aborted, ['挨打']);

  const receipts = doneEvents(events);
  const current = receipts.find((payload) => payload.kind === 'dig');
  const queued = receipts.find((payload) => payload.kind === 'place');
  assert.strictEqual(current.headline, 'dig 被打断（挨打）');
  assert.strictEqual(current.ok, false);
  // 排队中的那条也已受理，不能静默丢弃
  assert.strictEqual(queued.headline, 'place 还没开始就被打断（挨打）');
  assert.strictEqual(queued.ok, false);
});

test('打断回执带上 op 给的进度', async () => {
  const { runner, events } = makeRunner();
  const op = new StubOp('script', () => new Promise(() => {}));
  op.progress = () => '已执行 2 步，最后一步 dig';
  runner.enqueue(op);
  await tick();

  runner.abort('主人说话');
  const [payload] = doneEvents(events);
  assert.strictEqual(payload.headline, 'script 被打断（主人说话），已执行 2 步，最后一步 dig');
});

test('快照报告当前任务与排队数', async () => {
  const { runner } = makeRunner();
  assert.deepStrictEqual(runner.snapshot(),
                         { op: '', state: '', queued: 0, running: false, elapsed_ms: 0 });

  runner.enqueue(new StubOp('dig', () => new Promise(() => {})));
  runner.enqueue(new StubOp('place', async () => {}));
  await tick();

  const snapshot = runner.snapshot();
  assert.strictEqual(snapshot.op, 'dig');
  assert.strictEqual(snapshot.state, 'running');
  assert.strictEqual(snapshot.queued, 1);
});

test('主动结束当前任务发完成回执并继续队列', async () => {
  const { runner, events } = makeRunner();
  runner.enqueue(new StubOp('follow', () => new Promise(() => {})));
  await tick();

  assert.strictEqual(runner.settleCurrent('停止跟随'), true);
  const [payload] = doneEvents(events);
  assert.strictEqual(payload.headline, '停止跟随');
  assert.strictEqual(payload.ok, true);
  assert.strictEqual(runner.current, null);
});

test('reset 静默清空，不发回执', async () => {
  const { runner, events } = makeRunner();
  runner.enqueue(new StubOp('dig', () => new Promise(() => {})));
  await tick();

  runner.reset();
  assert.strictEqual(runner.current, null);
  assert.strictEqual(runner.snapshot().queued, 0);
  assert.deepStrictEqual(doneEvents(events), []);
});