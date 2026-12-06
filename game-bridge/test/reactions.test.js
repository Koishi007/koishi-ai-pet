'use strict';

const test = require('node:test');
const assert = require('node:assert');
const { EventEmitter } = require('node:events');
const Vec3 = require('vec3');

const { createReactions } = require('../src/games/minecraft/reactions');

function makeBot() {
  const bot = new EventEmitter();
  bot.entity = {
    position: new Vec3(0, 64, 0),
    onGround: true,
  };
  bot.heldItem = { name: 'iron_sword' };
  bot.health = 20;
  bot.food = 20;
  bot.inventory = { items: () => [], slots: [] };
  bot.players = {};
  bot.entities = {};
  bot.attacks = [];
  bot.lookAt = async () => {};
  bot.attack = async (target) => { bot.attacks.push(target); };
  bot.blockAt = () => ({ name: 'air', boundingBox: 'empty', position: new Vec3(0, 0, 0) });
  bot.pathfinder = {
    goal: null,
    setGoal(goal) { this.goal = goal; },
  };
  return bot;
}

function makeCtx(bot, owners) {
  const events = [];
  const ctx = {
    bot,
    state: {},
    settings: { owner_names: owners || [] },
    cancelled: [],
    events,
    script: null,
    emit: (name, payload) => { events.push({ name, payload }); },
  };
  return ctx;
}

/** 让反应层认为脚本占着身体；脚本被停时记下原因。 */
function scriptRunning(ctx) {
  ctx.script = {
    active: true,
    cancel: (reason) => {
      ctx.cancelled.push(reason);
      ctx.script = null;
    },
  };
}

function addEntity(bot, id, name, position) {
  const entity = { id, name, position, height: 1.8 };
  bot.entities[id] = entity;
  return entity;
}

async function tick(reactions, bot) {
  bot.emit('physicsTick');
  await new Promise((resolve) => setImmediate(resolve));
}

test('主人在挨打：放弃手上的事赶过去', async () => {
  const bot = makeBot();
  bot.players.KoiLull = { entity: { username: 'KoiLull', position: new Vec3(6, 64, 0) } };
  addEntity(bot, 7, 'zombie', new Vec3(8, 64, 0));
  const ctx = makeCtx(bot);
  const reactions = createReactions(ctx);
  reactions.start();
  try {
    reactions.noteOwnerHurt('KoiLull');
    await tick(reactions, bot);
  } finally {
    reactions.stop();
  }
  assert.ok(bot.pathfinder.goal, '应下发寻路目标');
  const reaction = ctx.events.find((item) => item.payload.key === 'reaction:defend');
  assert.ok(reaction, '应推 reaction 事件');
  assert.equal(reaction.payload.act, 'defend_owner');
});

test('主人不在视野里：不动', async () => {
  const bot = makeBot();
  addEntity(bot, 7, 'zombie', new Vec3(8, 64, 0));
  const ctx = makeCtx(bot);
  const reactions = createReactions(ctx);
  reactions.start();
  try {
    reactions.noteOwnerHurt('KoiLull');
    await tick(reactions, bot);
  } finally {
    reactions.stop();
  }
  assert.equal(ctx.cancelled.length, 0);
  assert.equal(bot.pathfinder.goal, null);
});

test('名单外的玩家挨打：不动', async () => {
  const bot = makeBot();
  bot.players.Stranger = { entity: { username: 'Stranger', position: new Vec3(6, 64, 0) } };
  addEntity(bot, 7, 'zombie', new Vec3(8, 64, 0));
  const ctx = makeCtx(bot, ['KoiLull']);
  const reactions = createReactions(ctx);
  reactions.start();
  try {
    reactions.noteOwnerHurt('Stranger');
    await tick(reactions, bot);
  } finally {
    reactions.stop();
  }
  assert.equal(ctx.cancelled.length, 0);
});

test('主人身边没有敌对生物：不动', async () => {
  const bot = makeBot();
  bot.players.KoiLull = { entity: { username: 'KoiLull', position: new Vec3(6, 64, 0) } };
  addEntity(bot, 7, 'zombie', new Vec3(20, 64, 0));
  const ctx = makeCtx(bot);
  const reactions = createReactions(ctx);
  reactions.start();
  try {
    reactions.noteOwnerHurt('KoiLull');
    await tick(reactions, bot);
  } finally {
    reactions.stop();
  }
  assert.equal(ctx.cancelled.length, 0);
});

test('苦力怕贴到主人身边也照样赶过去', async () => {
  const bot = makeBot();
  bot.players.KoiLull = { entity: { username: 'KoiLull', position: new Vec3(6, 64, 0) } };
  addEntity(bot, 7, 'creeper', new Vec3(8, 64, 0));
  const ctx = makeCtx(bot);
  const reactions = createReactions(ctx);
  reactions.start();
  try {
    reactions.noteOwnerHurt('KoiLull');
    await tick(reactions, bot);
  } finally {
    reactions.stop();
  }
  assert.ok(bot.pathfinder.goal, '应下发寻路目标');
  const reaction = ctx.events.find((item) => item.payload.key === 'reaction:defend');
  assert.ok(reaction, '应推 reaction 事件');
});

test('空手时不去送死：不动', async () => {
  const bot = makeBot();
  bot.heldItem = null;
  bot.players.KoiLull = { entity: { username: 'KoiLull', position: new Vec3(6, 64, 0) } };
  addEntity(bot, 7, 'zombie', new Vec3(8, 64, 0));
  const ctx = makeCtx(bot);
  const reactions = createReactions(ctx);
  reactions.start();
  try {
    reactions.noteOwnerHurt('KoiLull');
    await tick(reactions, bot);
  } finally {
    reactions.stop();
  }
  assert.equal(ctx.cancelled.length, 0);
});

test('身边有怪先处理身边的，不推 defend', async () => {
  const bot = makeBot();
  bot.players.KoiLull = { entity: { username: 'KoiLull', position: new Vec3(6, 64, 0) } };
  const zombie = addEntity(bot, 7, 'zombie', new Vec3(2, 64, 0));
  addEntity(bot, 9, 'skeleton', new Vec3(3, 64, 0));
  const ctx = makeCtx(bot);
  const reactions = createReactions(ctx);
  reactions.start();
  try {
    reactions.noteOwnerHurt('KoiLull');
    await tick(reactions, bot);
  } finally {
    reactions.stop();
  }
  assert.deepEqual(bot.attacks, [zombie]);
  assert.equal(ctx.cancelled.length, 0);
  assert.ok(!ctx.events.some((item) => item.payload.key === 'reaction:defend'));
});

test('打不过时不动：不推架高与退开', async () => {
  const bot = makeBot();
  bot.heldItem = null;
  bot.inventory = { items: () => [{ name: 'cobblestone', count: 8 }], slots: [] };
  addEntity(bot, 1, 'zombie', new Vec3(2, 64, 0));
  addEntity(bot, 2, 'zombie', new Vec3(-2, 64, 0));
  addEntity(bot, 3, 'skeleton', new Vec3(0, 64, 2));
  const ctx = makeCtx(bot);
  const reactions = createReactions(ctx);
  reactions.start();
  try {
    await tick(reactions, bot);
  } finally {
    reactions.stop();
  }
  assert.equal(ctx.cancelled.length, 0);
  const keys = ctx.events.map((item) => item.payload.key);
  assert.ok(!keys.includes('reaction:pillar'));
  assert.ok(!keys.includes('reaction:retreat'));
});

test('脚本在跑时遇到怪：整层静默，不出手也不上报', async () => {
  const bot = makeBot();
  addEntity(bot, 7, 'zombie', new Vec3(2, 64, 0));
  const ctx = makeCtx(bot);
  scriptRunning(ctx);
  const reactions = createReactions(ctx);
  reactions.start();
  try {
    await tick(reactions, bot);
  } finally {
    reactions.stop();
  }
  assert.deepEqual(bot.attacks, []);
  assert.equal(ctx.cancelled.length, 0);
  assert.deepEqual(ctx.events, []);
});

test('脚本在跑时踩到火：先停脚本再挪开', async () => {
  const bot = makeBot();
  const controls = [];
  bot.setControlState = (name, on) => { controls.push([name, on]); };
  bot.blockAt = () => ({ name: 'fire', boundingBox: 'empty', position: new Vec3(0, 0, 0) });
  const ctx = makeCtx(bot);
  scriptRunning(ctx);
  const reactions = createReactions(ctx);
  reactions.start();
  try {
    await tick(reactions, bot);
  } finally {
    reactions.stop();
  }
  assert.deepEqual(ctx.cancelled, ['踩到火']);
  assert.ok(controls.length > 0, '应挪开身子');
});

test('脚本在跑时主人被围：不下寻路目标也不上报', async () => {
  const bot = makeBot();
  bot.players.KoiLull = { entity: { username: 'KoiLull', position: new Vec3(6, 64, 0) } };
  addEntity(bot, 7, 'zombie', new Vec3(8, 64, 0));
  const ctx = makeCtx(bot);
  scriptRunning(ctx);
  const reactions = createReactions(ctx);
  reactions.start();
  try {
    reactions.noteOwnerHurt('KoiLull');
    await tick(reactions, bot);
  } finally {
    reactions.stop();
  }
  assert.equal(bot.pathfinder.goal, null);
  assert.equal(ctx.cancelled.length, 0);
  assert.deepEqual(ctx.events, []);
});

test('脚本结束后恢复正常出手', async () => {
  const bot = makeBot();
  addEntity(bot, 7, 'zombie', new Vec3(2, 64, 0));
  const ctx = makeCtx(bot);
  scriptRunning(ctx);
  const reactions = createReactions(ctx);
  reactions.start();
  try {
    await tick(reactions, bot);
    ctx.script = null;
    await tick(reactions, bot);
  } finally {
    reactions.stop();
  }
  assert.equal(bot.attacks.length, 1);
});

test('快溺水：停掉脚本，上浮并寻路到最近的岸', async () => {
  const bot = makeBot();
  bot.entity.isInWater = true;
  bot.oxygenLevel = 4;
  const controls = [];
  bot.setControlState = (name, on) => { controls.push([name, on]); };
  bot.lookAt = async () => {};
  const shore = { name: 'grass_block', boundingBox: 'block', position: new Vec3(6, 63, 0) };
  bot.findBlocks = () => [shore.position];
  // 岸块上方是空气，其余格子也都是空气
  bot.blockAt = (spot) => (spot.x === 6 && spot.y === 63
    ? { name: 'grass_block', boundingBox: 'block', position: spot }
    : { name: 'air', boundingBox: 'empty', position: spot });
  const ctx = makeCtx(bot);
  scriptRunning(ctx);
  const reactions = createReactions(ctx);
  reactions.start();
  try {
    await tick(reactions, bot);
  } finally {
    reactions.stop();
  }
  assert.deepEqual(ctx.cancelled, ['快溺水']);
  assert.ok(controls.some(([name, on]) => name === 'jump' && on === true), '应上浮');
  assert.ok(bot.pathfinder.goal, '应下寻路目标到岸');
  assert.ok(ctx.events.some((item) => item.payload.key === 'reaction:drown'));
});

test('上岸落点往内陆推 2 格，不贴在水线上', async () => {
  const bot = makeBot();
  bot.entity.isInWater = true;
  bot.oxygenLevel = 4;
  bot.setControlState = () => {};
  bot.lookAt = async () => {};
  const shore = { name: 'grass_block', boundingBox: 'block', position: new Vec3(6, 63, 0) };
  bot.findBlocks = () => [shore.position];
  // 岸块 y=63 与地面 y<=62 都是实心，y>=64 是空气
  bot.blockAt = (spot) => (spot.y <= 63
    ? { name: 'stone', boundingBox: 'block', position: spot }
    : { name: 'air', boundingBox: 'empty', position: spot });
  const ctx = makeCtx(bot);
  scriptRunning(ctx);
  const reactions = createReactions(ctx);
  reactions.start();
  try {
    await tick(reactions, bot);
  } finally {
    reactions.stop();
  }
  // bot 在 x=0，岸在 x=6，内陆方向是 +x，落点应为 6+2=8
  assert.equal(bot.pathfinder.goal.x, 8);
  assert.equal(bot.pathfinder.goal.z, 0);
});

test('内陆方向站不住时退回岸边那一格', async () => {
  const bot = makeBot();
  bot.entity.isInWater = true;
  bot.oxygenLevel = 4;
  bot.setControlState = () => {};
  bot.lookAt = async () => {};
  const shore = { name: 'grass_block', boundingBox: 'block', position: new Vec3(6, 63, 0) };
  bot.findBlocks = () => [shore.position];
  // x>=8 下方悬空，落点应退回 7
  bot.blockAt = (spot) => {
    if (spot.y <= 63 && spot.x <= 7) return { name: 'stone', boundingBox: 'block', position: spot };
    return { name: 'air', boundingBox: 'empty', position: spot };
  };
  const ctx = makeCtx(bot);
  scriptRunning(ctx);
  const reactions = createReactions(ctx);
  reactions.start();
  try {
    await tick(reactions, bot);
  } finally {
    reactions.stop();
  }
  assert.equal(bot.pathfinder.goal.x, 7);
});

test('快溺水但附近没有岸：只上浮，不下寻路目标', async () => {
  const bot = makeBot();
  bot.entity.isInWater = true;
  bot.oxygenLevel = 4;
  const controls = [];
  bot.setControlState = (name, on) => { controls.push([name, on]); };
  bot.findBlocks = () => [];
  const ctx = makeCtx(bot);
  scriptRunning(ctx);
  const reactions = createReactions(ctx);
  reactions.start();
  try {
    await tick(reactions, bot);
  } finally {
    reactions.stop();
  }
  assert.ok(controls.some(([name, on]) => name === 'jump' && on === true), '应上浮');
  assert.equal(bot.pathfinder.goal, null);
});
