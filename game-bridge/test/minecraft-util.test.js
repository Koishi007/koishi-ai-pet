'use strict';

const test = require('node:test');
const assert = require('node:assert');
const { EventEmitter } = require('node:events');

const { waitForGoal } = require('../src/games/minecraft/util');

function fakeBot() {
  return new EventEmitter();
}

test('到点即返回', async () => {
  const bot = fakeBot();
  const pending = waitForGoal(bot, 5000);
  bot.emit('goal_reached');
  await pending;
});

test('找不到路立刻失败，不等超时', async () => {
  const bot = fakeBot();
  const pending = waitForGoal(bot, 30000);
  bot.emit('path_update', { status: 'noPath' });
  await assert.rejects(pending, /找不到路/);
});

test('A* 报 timeout 不算失败，继续等', async () => {
  const bot = fakeBot();
  const pending = waitForGoal(bot, 30000);
  bot.emit('path_update', { status: 'timeout', path: [] });
  bot.emit('goal_reached');
  await pending;
});

test('没人报结果时按自己的超时收场', async () => {
  const bot = fakeBot();
  // 生产里的定时器是 unref 的，测试要自己撑住事件循环才等得到它
  const keepAlive = setTimeout(() => {}, 100);
  try {
    await assert.rejects(waitForGoal(bot, 5), /寻路超时/);
  } finally {
    clearTimeout(keepAlive);
  }
});

test('监听器用完即摘，不留残留', async () => {
  const bot = fakeBot();
  const pending = waitForGoal(bot, 5000);
  bot.emit('goal_reached');
  await pending;
  assert.strictEqual(bot.listenerCount('goal_reached'), 0);
  assert.strictEqual(bot.listenerCount('path_update'), 0);
});
