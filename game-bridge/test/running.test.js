'use strict';

const test = require('node:test');
const assert = require('node:assert');

const { runningScript, settleBody, abortScript, abortRunning } = require('../src/games/minecraft/running');

function makeCtx() {
  const ctx = { script: null };
  const bot = {
    halted: 0,
    cleared: 0,
    pathfinder: {
      goal: 'stale',
      stop() { this.stopped = true; },
      setGoal(goal) { this.goal = goal; },
    },
    clearControlStates() { bot.cleared += 1; },
  };
  ctx.bot = bot;
  return ctx;
}

/** 让反应层认为脚本占着身体；脚本被停时记下原因。 */
function fakeScript(ctx) {
  const reasons = [];
  ctx.script = {
    active: true,
    reasons,
    cancel(reason) { reasons.push(reason); },
  };
  return reasons;
}

test('runningScript 只认 active 的脚本', () => {
  const ctx = makeCtx();

  assert.strictEqual(runningScript(ctx), null);
  const script = fakeScript(ctx);
  assert.ok(runningScript(ctx));

  ctx.script.active = false;
  assert.strictEqual(runningScript(ctx), null);
  assert.deepStrictEqual(script, []);
});

test('settleBody 清掉寻路目标与控制键', () => {
  const ctx = makeCtx();
  const bot = ctx.bot;

  settleBody(ctx);

  assert.strictEqual(bot.pathfinder.stopped, true);
  assert.strictEqual(bot.pathfinder.goal, null);
  assert.strictEqual(bot.cleared, 1);
});

test('abortScript 没有脚本时返回 false 且不动身体', () => {
  const ctx = makeCtx();

  assert.strictEqual(abortScript(ctx, '挨打'), false);
  assert.strictEqual(ctx.bot.cleared, 0);
  assert.strictEqual(ctx.bot.pathfinder.goal, 'stale');
});

test('abortScript 有脚本时取消并带原因', () => {
  const ctx = makeCtx();
  const reasons = fakeScript(ctx);

  assert.strictEqual(abortScript(ctx, '挨打'), true);
  assert.deepStrictEqual(reasons, ['挨打']);
});

test('abortScript 缺省原因', () => {
  const ctx = makeCtx();
  fakeScript(ctx);

  abortScript(ctx);

  assert.deepStrictEqual(ctx.script.reasons, ['外部原因']);
});

test('abortRunning 无脚本时仍停住身体', () => {
  const ctx = makeCtx();

  assert.strictEqual(abortRunning(ctx, '重置'), false);
  assert.strictEqual(ctx.bot.cleared, 1);
  assert.strictEqual(ctx.bot.pathfinder.goal, null);
});

test('abortRunning 有脚本时停身体并取消', () => {
  const ctx = makeCtx();
  const reasons = fakeScript(ctx);

  assert.strictEqual(abortRunning(ctx, '踩到火'), true);
  assert.strictEqual(ctx.bot.cleared, 1);
  assert.deepStrictEqual(reasons, ['踩到火']);
});
