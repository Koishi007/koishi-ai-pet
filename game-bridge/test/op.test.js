'use strict';

const test = require('node:test');
const assert = require('node:assert');

const { Op } = require('../src/runtime/op');
const { ScriptOp } = require('../src/games/minecraft/ops/scripting');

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

test('有脚本在跑时再提交 script 被拒', () => {
  const ctx = { script: { active: true } };
  const op = new ScriptOp('script', ctx, { code: 'return 1' }, { needsBot: false });
  assert.strictEqual(op.validate().code, 'script_busy');
});

test('提交时把自己登记到 ctx，还没开跑不算在跑', () => {
  const ctx = {};
  const op = new ScriptOp('script', ctx, { code: 'return 1' }, { needsBot: false });
  assert.strictEqual(op.validate(), null);
  assert.strictEqual(ctx.script, op);
  assert.strictEqual(op.active, false);
});

test('失败回执带上失败原文与跑过的步骤', () => {
  const op = new ScriptOp('script', {}, { code: 'return 1' }, { needsBot: false });
  op.status = 'failed';
  op.error = 'bot.gotoo is not a function';
  op.failureText = '第 3 行：await bot.gotoo({x: 1})\nbot.gotoo is not a function';
  op.steps.push({ describe: () => 'dig(x:1, y:64, z:2) done：挖开了' });

  const result = op.toResult();
  assert.strictEqual(result.ok, false);
  assert.match(result.reason, /bot\.gotoo is not a function/);
  assert.match(result.reason, /dig\(x:1, y:64, z:2\) done/);
});
