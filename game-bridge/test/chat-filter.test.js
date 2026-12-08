'use strict';

const test = require('node:test');
const assert = require('node:assert');

const { isCommandFeedback } = require('../src/games/minecraft/util');

test('命令回执被识别', () => {
  for (const text of [
    'Set own game mode to Creative Mode',
    "Set Steve's game mode to Survival Mode",
    "Changed Steve's game mode to Creative Mode",
    'Gave 1 diamond to Steve',
    'Teleported Steve to 10, 64, 20',
    'Set the time to 1000',
    'Killed Steve',
    'Added 1 diamond to Steve',
    'Removed 1 diamond from Steve',
    'You have 5 experience levels',
    "Set Steve's spawn point to 10, 64, 20",
    'Game rule doDaylightCycle has been updated to false',
    'Toggled flight',
    'Enabled flight',
    'Disabled flight',
  ]) {
    assert.equal(isCommandFeedback(text), true, text);
  }
});

test('玩家原话与普通文本不受影响', () => {
  for (const text of [
    '我们去看下矿洞',
    'Set own game mode 是什么意思',
    'set the time to abc',
    'Gave up',
    '',
  ]) {
    assert.equal(isCommandFeedback(text), false, text);
  }
});
