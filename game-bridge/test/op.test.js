'use strict';

const test = require('node:test');
const assert = require('node:assert');

const { Op } = require('../src/runtime/op');
const { ScriptStatusOp } = require('../src/games/minecraft/ops/queries');

/** 只实现 execute() 的假 op：基类负责其余一切。 */
class StubOp extends Op {
  constructor(run, options) {
    super('stub', {}, {}, options);
    this._run = run;
  }

  async execute() {
    return this._run(this);
  }
}

test('execute 的结果进 headline 与 data', async () => {
  const op = new StubOp(async () => ({ ok: true, data: { headline: '完成一件事', count: 2 } }));
  await op.run();

  assert.strictEqual(op.status, 'done');
  assert.strictEqual(op.headline, '完成一件事');
  assert.deepStrictEqual(op.data, { count: 2 });
  assert.deepStrictEqual(op.toResult().data, { count: 2, headline: '完成一件事' });
});

test('execute 抛错时置 failed 并记原因', async () => {
  const op = new StubOp(async () => { throw new Error('走不过去'); });
  await op.run();

  assert.strictEqual(op.status, 'failed');
  assert.strictEqual(op.error, '走不过去');
  assert.deepStrictEqual(op.toResult(), { ok: false, code: 'failed', reason: '走不过去' });
});

test('cancel 让 run 尽快收口并置 cancelled', async () => {
  const op = new StubOp(() => new Promise(() => {}));
  const running = op.run();
  op.cancel('挨打');
  await running;

  assert.strictEqual(op.status, 'cancelled');
  assert.match(op.error, /挨打/);
});

test('超时由基类打断', async () => {
  const op = new StubOp(() => new Promise(() => {}), { timeoutMs: 20 });
  await op.run();

  assert.strictEqual(op.status, 'cancelled');
  assert.match(op.error, /超过/);
});

test('describe 给出名字、状态与结果', async () => {
  const op = new StubOp(async () => ({ ok: true, data: { headline: '挖开了' } }));
  await op.run();

  const line = op.describe();
  assert.match(line, /^stub\(\) done：挖开了/);
});

test('script_status 汇报脚本内每一步的结果', async () => {
  const steps = [
    { describe: () => 'find_block(name:"stone") done：在 (1, 64, 2)' },
    { describe: () => 'dig(x:1, y:64, z:2) done：挖开了' },
  ];
  const ctx = {
    tasks: { snapshot: () => ({ op: 'script', state: 'running', queued: 1, running: true }) },
    script: { status: 'running', elapsedMs: 2400, steps, calls: 2 },
  };

  const op = new ScriptStatusOp('script_status', ctx, {}, { needsBot: false });
  await op.run();
  assert.match(op.headline, /已调用 2 个 op/);
  assert.match(op.headline, /最近一步 dig/);
  assert.strictEqual(op.data.steps.length, 2);
  assert.strictEqual(op.data.queued, 1);
});

test('循环里的同签名调用在 status 里折成一条', async () => {
  const steps = [
    { describe: () => 'dig({"x":1,"y":64,"z":2}) done ×10：挖掉了 stone 3s' },
  ];
  const ctx = {
    tasks: { snapshot: () => ({ op: 'script', state: 'done', queued: 0 }) },
    script: { status: 'done', elapsedMs: 5000, steps, calls: 20 },
  };

  const op = new ScriptStatusOp('script_status', ctx, {}, { needsBot: false });
  await op.run();
  assert.match(op.headline, /共调用 20 次/);
  assert.strictEqual(op.data.steps.length, 1);
  assert.strictEqual(op.data.script.calls, 20);
});