'use strict';

/** 原子动作与同步查询：每个函数对应一个 op，返回 {ok, data} 或抛异常。 */

const Vec3 = require('vec3');
const {
  vecOf, requireBot, itemByName, findNearestBlock, findPlayerEntity, isEdible, waitFor,
  waitForGoal, unknownBlock, haltPath, swingAt,
} = require('./util');
const perception = require('./perception');
const recipes = require('./recipes');
const { checkCommand, looksFailed } = require('./commands');
const { surveyOf } = perception;

function state(ctx) {
  const missing = requireBot(ctx);
  if (missing) return missing;
  const result = perception.observe(ctx);
  const tasks = ctx.tasks.snapshot();
  result.data.task = tasks.op ? { op: tasks.op, state: tasks.state, queued: tasks.queued } : null;
  result.data.event_pending = tasks.queued > 0;
  return result;
}

function task(ctx) {
  const snap = ctx.tasks.snapshot();
  return { ok: true, data: {
    headline: snap.op ? `${snap.op} ${snap.state}` : '当前没有进行中的动作',
    task: snap.op ? { op: snap.op, state: snap.state } : null,
    steps_done: snap.steps,
    queued: snap.queued,
  } };
}

function cancel(ctx) {
  const { current, dropped } = ctx.tasks.abort('取消');
  const total = (current ? 1 : 0) + dropped;
  return { ok: true, data: {
    headline: total ? `已取消 ${total} 个动作` : '当前没有动作可取消' } };
}

function chat(ctx, args) {
  const missing = requireBot(ctx);
  if (missing) return missing;
  ctx.bot.chat(String(args.text || ''));
  return { ok: true, data: { headline: `已发送：${args.text}` } };
}

/** 等服务器回话：一条指令常连着回好几条，取安静下来之前的全部。 */
function waitReplies(bot, timeoutMs) {
  return new Promise((resolve) => {
    let settled = false;
    const lines = [];
    let quiet = null;
    const finish = () => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      clearTimeout(quiet);
      try { bot.removeListener('message', onMessage); } catch (error) { /* 已断开 */ }
      resolve(lines);
    };
    const onMessage = (message) => {
      try {
        lines.push(typeof message === 'string' ? message : message.toString());
      } catch (error) { /* 没有文本的消息 */ }
      clearTimeout(quiet);
      quiet = setTimeout(finish, 300);
      if (quiet.unref) quiet.unref();
    };
    const timer = setTimeout(finish, timeoutMs);
    if (timer.unref) timer.unref();
    bot.on('message', onMessage);
  });
}

/** 执行一条服务器指令；默认关闭，规则在 commands.js，成败看服务器回执。 */
async function command(ctx, args) {
  const missing = requireBot(ctx);
  if (missing) return missing;
  if (!ctx.settings || !ctx.settings.allow_commands) {
    return { ok: false, code: 'commands_disabled',
      reason: '指令被禁用：配置里把 allow_commands 打开才允许执行' };
  }
  const checked = checkCommand(args.text);
  if (!checked.ok) {
    return { ok: false, code: 'command_rejected', reason: checked.reason };
  }
  ctx.bot.chat(checked.text);
  ctx.noteReply(`执行 ${checked.text}`);
  const replies = await waitReplies(ctx.bot, 1500);
  for (const line of replies) ctx.noteReply(line);
  // 一条指令常连回几行，任何一行像失败就按失败算
  const bad = replies.find((line) => looksFailed(line));
  if (bad) throw new Error(`服务器回：${bad}`);
  const reply = replies.length ? replies[replies.length - 1] : '';
  return { ok: true, data: {
    headline: reply ? `/${checked.verb}：${reply.slice(0, 80)}` : `已执行 /${checked.verb}（服务器没回话）`,
  } };
}

function players(ctx) {
  const missing = requireBot(ctx);
  if (missing) return missing;
  const names = Object.keys(ctx.bot.players || {});
  return { ok: true, data: {
    headline: `在线 ${names.length} 人：${names.join('、')}`,
    players: names,
  } };
}

async function look(ctx, args) {
  const missing = requireBot(ctx);
  if (missing) return missing;
  await ctx.bot.look(Number(args.yaw) || 0, Number(args.pitch) || 0, true);
  return { ok: true, data: { headline: '已转向' } };
}

async function equip(ctx, args) {
  const missing = requireBot(ctx);
  if (missing) return missing;
  const item = itemByName(ctx.bot, String(args.item));
  if (!item) {
    return { ok: false, code: 'item_missing', reason: `背包里没有 ${args.item}` };
  }
  await ctx.bot.equip(item, 'hand');
  return { ok: true, data: { headline: `已装备 ${item.name}` } };
}

function findBlock(ctx, args) {
  const missing = requireBot(ctx);
  if (missing) return missing;
  const bad = unknownBlock(ctx.bot, String(args.name));
  if (bad) return { ok: false, code: 'unknown_block', reason: bad };
  const distance = Number(args.maxDistance || 32);
  const block = ctx.bot.findBlock({
    matching: (candidate) => candidate && candidate.name === args.name,
    maxDistance: distance,
  });
  if (!block) {
    return { ok: true, data: {
      headline: `${distance} 格内没找到 ${args.name}`,
      found: false,
    } };
  }
  return { ok: true, data: {
    headline: `最近的 ${args.name} 在 ${vecOf({ position: block.position }).x}, `
      + `${Math.round(block.position.y)}, ${Math.round(block.position.z)}`,
    found: true,
    position: vecOf({ position: block.position }),
  } };
}

/** 广域粗看：回答「这一带是什么地形」，给的是采样画像不是精确计数。 */
function survey(ctx, args) {
  const missing = requireBot(ctx);
  if (missing) return missing;
  const shape = surveyOf(ctx.bot, Number(args.radius || 48), Number(args.step || 4));
  if (!shape) return { ok: false, code: 'not_ready', reason: '状态还没就绪' };
  const names = shape.top.slice(0, 4).map((item) => `${item.name}×${item.count}`);
  const extras = [];
  if (shape.trees) extras.push(`树 ${shape.trees}`);
  if (shape.water) extras.push(`水 ${shape.water}`);
  if (shape.lava) extras.push(`岩浆 ${shape.lava}`);
  if (shape.farmland) extras.push(`耕地 ${shape.farmland}`);
  if (shape.crops) extras.push(`作物 ${shape.crops}`);
  if (shape.ores.length) extras.push(`矿 ${shape.ores.map((item) => item.name).join('/')}`);
  return { ok: true, data: {
    headline: `${shape.radius} 格内主要方块：${names.join('、') || '什么都没有'}`
      + `${extras.length ? `；${extras.join('，')}` : ''}`,
    shape,
  } };
}

function readSign(ctx, args) {
  const missing = requireBot(ctx);
  if (missing) return missing;
  const position = new Vec3(Number(args.x), Number(args.y), Number(args.z));
  const block = ctx.bot.blockAt(position);
  if (!block) return { ok: false, code: 'no_block', reason: '该坐标没有方块' };
  if (!block.name || !block.name.includes('sign')) {
    return { ok: false, code: 'not_sign', reason: `这里是 ${block.name}` };
  }
  const sign = ctx.bot.blockAt(position, false);
  const text = sign && sign.signText
    ? sign.signText.map((line) => (line ? line.toString() : '')).filter(Boolean)
    : [];
  return { ok: true, data: {
    headline: text.length ? `牌上写着：${text.join(' / ')}` : '牌上是空的',
    lines: text,
  } };
}

function scoreboard(ctx) {
  const missing = requireBot(ctx);
  if (missing) return missing;
  const bot = ctx.bot;
  const boards = bot.scoreboards ? Object.values(bot.scoreboards) : [];
  const rows = [];
  for (const board of boards) {
    for (const item of Object.values(board.items || {})) {
      rows.push({ board: board.name || '', name: item.name || '', value: item.value });
    }
  }
  const sidebar = bot.scoreboard
    ? Object.values(bot.scoreboard.items || {}).map((item) => ({
      name: item.name || '', value: item.value }))
    : [];
  return { ok: true, data: {
    headline: sidebar.length || rows.length
      ? `计分板 ${sidebar.length + rows.length} 行` : '当前没有计分板',
    sidebar,
    rows: rows.slice(0, 20),
  } };
}

function stopFollow(ctx) {
  haltPath(ctx.bot);
  const current = ctx.tasks.current;
  if (current && current.op === 'follow') ctx.tasks.settleCurrent('停止跟随');
  return { ok: true, data: { headline: '停止跟随' } };
}

function recipe(ctx, args) {
  const missing = requireBot(ctx);
  if (missing) return missing;
  const wanted = String(args.item);
  const count = Math.max(1, Number(args.count || 1));
  const tree = recipes.buildRecipeTree(ctx.bot, wanted, count, 4);
  if (!tree) {
    return { ok: false, code: 'no_recipe', reason: `没有 ${wanted} 的配方，或它能直接采集` };
  }
  return { ok: true, data: {
    headline: `做 ${count} 个 ${wanted}：${recipes.describeTree(tree)}`,
    tree,
  } };
}



async function dig(ctx, args) {
  const bot = ctx.bot;
  const block = bot.blockAt(new Vec3(Number(args.x), Number(args.y), Number(args.z)));
  if (!block) throw new Error('该坐标没有方块');
  // 工具插件按方块类型挑最快且不会损坏的镐/铲，省去模型自己判断
  if (bot.tool && typeof bot.tool.equipForBlock === 'function') {
    await bot.tool.equipForBlock(block, { requireHarvest: true }).catch(() => {});
  }
  await bot.dig(block);
  return { ok: true, data: { headline: `挖掉了 ${block.name}` } };
}

// 放方块时朝六个方向的邻块试，参照块必须贴着目标位置
const _NEIGHBOURS = [
  [0, 1, 0], [0, -1, 0], [1, 0, 0], [-1, 0, 0], [0, 0, 1], [0, 0, -1],
];

async function place(ctx, args) {
  const bot = ctx.bot;
  const x = Number(args.x);
  const y = Number(args.y);
  const z = Number(args.z);
  const item = itemByName(bot, String(args.item));
  if (!item) throw new Error(`背包里没有 ${args.item}`);
  const dest = new Vec3(x, y, z);
  if (bot.entity && bot.entity.position.distanceTo(dest) > 4.5) {
    throw new Error('离得太远，先走到 (x, y, z) 附近再放');
  }
  await placeAt(bot, item, dest);
  return { ok: true, data: { headline: `在 (${x}, ${y}, ${z}) 放了 ${item.name}` } };
}

/** 往格子里放一块：找相邻实心方块当参照，六个方向轮着试。 */
async function placeAt(bot, item, dest) {
  const spot = bot.blockAt(dest);
  if (!spot) throw new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 不在已加载的区块里`);
  if (spot.boundingBox !== 'empty') throw new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 已经有 ${spot.name}`);
  await bot.equip(item, 'hand');
  let lastError = null;
  for (const [dx, dy, dz] of _NEIGHBOURS) {
    const neighbour = bot.blockAt(dest.offset(dx, dy, dz));
    if (!neighbour || neighbour.boundingBox === 'empty') continue;
    try {
      await bot.placeBlock(neighbour, new Vec3(-dx, -dy, -dz));
      return;
    } catch (error) {
      lastError = error;
    }
  }
  throw lastError || new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 四周没有能靠着放的方块`);
}

// 农作物的成熟 age：到顶或差一级就算能收
const MATURE_AGE = { wheat: 7, carrots: 7, potatoes: 7, beetroots: 3 };
const CROP_NAMES = Object.keys(MATURE_AGE);
const HOE = /_hoe$/;

// 动物与它们的繁殖食物
const ANIMAL_FOOD = {
  cow: 'wheat', sheep: 'wheat', pig: 'carrot', chicken: 'wheat_seeds',
  rabbit: 'carrot', horse: 'golden_apple', donkey: 'golden_apple', llama: 'wheat',
};

// 一次最多填多少格：长方体填错方向会毁一片地，先卡上限
const MAX_FILL = 32;

async function till(ctx) {
  const bot = ctx.bot;
  const hoe = bot.inventory.items().find((item) => HOE.test(item.name));
  if (!hoe) throw new Error('背包里没有锄头，先合一把');
  const candidates = [];
  for (const block of bot.findBlocks({
    matching: (candidate) => candidate && (candidate.name === 'grass_block' || candidate.name === 'dirt'),
    maxDistance: 4,
    count: 6,
  }) || []) {
    const soil = bot.blockAt(block);
    if (!soil) continue;
    const above = bot.blockAt(soil.position.offset(0, 1, 0));
    // 上方是作物或别的方块就锄不动，换下一块
    if (!above || above.name !== 'air') continue;
    candidates.push(soil);
  }
  if (!candidates.length) throw new Error('4 格内没有上方空着的草方块或土');
  await bot.equip(hoe, 'hand');
  for (const soil of candidates.slice(0, 3)) {
    await bot.lookAt(soil.position.offset(0.5, 0.5, 0.5), true);
    await bot.activateBlock(soil);
    await new Promise((resolve) => setTimeout(resolve, 300));
    const after = bot.blockAt(soil.position);
    if (after && after.name === 'farmland') {
      return { ok: true, data: {
        headline: `开垦了 (${soil.position.x}, ${soil.position.y}, ${soil.position.z})`,
      } };
    }
  }
  const last = bot.blockAt(candidates[0].position);
  throw new Error(`锄了 ${Math.min(3, candidates.length)} 块地都没变成耕地，`
    + `最后一块是 ${last ? last.name : '未知'}：确认手里拿着锄头`);
}

async function plant(ctx, args) {
  const bot = ctx.bot;
  const name = String(args.item);
  const seeds = itemByName(bot, name);
  if (!seeds) throw new Error(`背包里没有 ${name}`);
  const farmlands = bot.findBlocks({
    matching: (block) => block && block.name === 'farmland',
    maxDistance: 4,
    count: 6,
  }) || [];
  const free = farmlands.map((position) => bot.blockAt(position))
    .filter((block) => block && (bot.blockAt(block.position.offset(0, 1, 0)) || {}).name === 'air');
  if (!free.length) throw new Error('4 格内没有空着的耕地，先锄地或收掉作物');
  await bot.equip(seeds, 'hand');
  for (const soil of free.slice(0, 3)) {
    await bot.lookAt(soil.position.offset(0.5, 0.5, 0.5), true);
    await bot.activateBlock(soil);
    await new Promise((resolve) => setTimeout(resolve, 300));
    const grown = bot.blockAt(soil.position.offset(0, 1, 0));
    if (grown && grown.name !== 'air') {
      return { ok: true, data: {
        headline: `在 (${soil.position.x}, ${soil.position.y}, ${soil.position.z}) 种下 ${name}，`
          + `上面现在是 ${grown.name}`,
      } };
    }
  }
  throw new Error(`试了 ${Math.min(3, free.length)} 块耕地都没种上 ${name}`);
}

async function harvest(ctx, args, current) {
  const bot = ctx.bot;
  const wanted = args.crop ? [String(args.crop)] : CROP_NAMES;
  const distance = Number(args.maxDistance || 16);
  const mature = [];
  for (const name of wanted) {
    const maxAge = MATURE_AGE[name];
    if (maxAge === undefined) continue;
    const positions = bot.findBlocks({
      matching: (block) => block && block.name === name,
      maxDistance: distance,
      count: 16,
    }) || [];
    for (const position of positions) {
      const block = bot.blockAt(position);
      if (!block) continue;
      const age = Number((block.getProperties() || {}).age);
      if (Number.isFinite(age) && age >= maxAge - 1) mature.push(block);
    }
  }
  if (!mature.length) throw new Error(`${distance} 格内没有成熟的作物`);
  let done = 0;
  for (const target of mature) {
    if (current.cancelled) throw new Error('已取消');
    const live = bot.blockAt(target.position);
    if (!live || live.name !== target.name) continue;
    try {
      if (bot.entity.position.distanceTo(live.position) > 4) {
        bot.pathfinder.setGoal(goalsNear(live.position.x, live.position.y, live.position.z, 2));
        await waitForGoal(bot, 12000);
      }
      await bot.dig(live);
      done += 1;
    } catch (error) { /* 单个作物够不着不算整次失败 */ }
  }
  if (!done) throw new Error(`找到 ${mature.length} 株成熟作物，一株也没收下来`);
  return { ok: true, data: { headline: `收了 ${done} 株作物` } };
}

async function breed(ctx, args) {
  const bot = ctx.bot;
  const kind = String(args.animal || 'cow');
  const foodName = String(args.item || ANIMAL_FOOD[kind] || 'wheat');
  const food = itemByName(bot, foodName);
  if (!food) throw new Error(`背包里没有 ${foodName}`);
  const targets = Object.values(bot.entities)
    .filter((entity) => entity && entity.name === kind && entity.position
      && bot.entity.position.distanceTo(entity.position) <= 8)
    .sort((left, right) => bot.entity.position.distanceTo(left.position)
      - bot.entity.position.distanceTo(right.position))
    .slice(0, 2);
  if (targets.length < 2) throw new Error(`8 格内不到两只 ${kind}`);
  await bot.equip(food, 'hand');
  for (const target of targets) {
    await bot.lookAt(target.position.offset(0, target.height || 1, 0), true);
    await bot.activateEntity(target);
    await new Promise((resolve) => setTimeout(resolve, 400));
  }
  return { ok: true, data: { headline: `喂了 ${targets.length} 只 ${kind}，等它们生小只` } };
}

async function fill(ctx, args, current) {
  const bot = ctx.bot;
  const wanted = String(args.item);
  if (!itemByName(bot, wanted)) throw new Error(`背包里没有 ${wanted}`);
  const from = new Vec3(Number(args.x1), Number(args.y1), Number(args.z1));
  const to = new Vec3(Number(args.x2), Number(args.y2), Number(args.z2));
  const low = new Vec3(Math.min(from.x, to.x), Math.min(from.y, to.y), Math.min(from.z, to.z));
  const high = new Vec3(Math.max(from.x, to.x), Math.max(from.y, to.y), Math.max(from.z, to.z));
  const volume = (high.x - low.x + 1) * (high.y - low.y + 1) * (high.z - low.z + 1);
  if (volume > MAX_FILL) {
    throw new Error(`一次最多填 ${MAX_FILL} 格，这次是 ${volume} 格，分成几次来`);
  }
  const corner = bot.entity.position.distanceTo(low) <= 6
    || bot.entity.position.distanceTo(high) <= 6;
  if (!corner) throw new Error('先走到这片区域的边上再填');
  const targets = [];
  for (let y = low.y; y <= high.y; y += 1) {
    for (let x = low.x; x <= high.x; x += 1) {
      for (let z = low.z; z <= high.z; z += 1) {
        const block = bot.blockAt(new Vec3(x, y, z));
        if (block && block.boundingBox === 'empty') targets.push(new Vec3(x, y, z));
      }
    }
  }
  // 从下往上填：上层的格子才有下层可以靠着放
  targets.sort((left, right) => left.y - right.y);
  let placed = 0;
  for (const dest of targets) {
    if (current.cancelled) throw new Error('已取消');
    const item = itemByName(bot, wanted);
    if (!item) break;
    try {
      await placeAt(bot, item, dest);
      placed += 1;
    } catch (error) { /* 单格失败继续，最后如实报数 */ }
  }
  return { ok: true, data: { headline: `填了 ${placed}/${targets.length} 格 ${wanted}` } };
}

// 垫脚优先用的方块，都在背包里常见
const BUILD_PREFERENCE = ['cobblestone', 'dirt', 'sand', 'stone', 'oak_planks'];

/** 背包里能当垫脚用的方块：优先常见建材，否则拿第一件方块。 */
function bestBlock(bot) {
  const items = (bot.inventory && bot.inventory.items()) || [];
  const blocks = items.filter((item) => bot.registry && bot.registry.blocksByName
    && bot.registry.blocksByName[item.name]);
  if (!blocks.length) return null;
  for (const name of BUILD_PREFERENCE) {
    const found = blocks.find((item) => item.name === name);
    if (found) return found;
  }
  return blocks[0];
}

/** 等身体离开目标格：脚抬到格子以上大半格，身体才不再占着它。 */
function waitForClear(bot, destY, timeoutMs) {
  return new Promise((resolve) => {
    let done = false;
    const finish = (ok) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      try { bot.removeListener('physicsTick', onTick); } catch (error) { /* 已断开 */ }
      resolve(ok);
    };
    const onTick = () => {
      if (bot.entity && bot.entity.position.y > destY + 0.75) finish(true);
    };
    const timer = setTimeout(() => finish(false), timeoutMs);
    if (timer.unref) timer.unref();
    bot.on('physicsTick', onTick);
  });
}

/** 等落地：下一步起跳要站在实地上。 */
function waitForGround(bot, timeoutMs) {
  return new Promise((resolve) => {
    if (bot.entity && bot.entity.onGround) {
      resolve(true);
      return;
    }
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      try { bot.removeListener('physicsTick', onTick); } catch (error) { /* 已断开 */ }
      resolve(true);
    };
    const onTick = () => {
      if (bot.entity && bot.entity.onGround) finish();
    };
    const timer = setTimeout(() => { done = true; resolve(false); }, timeoutMs);
    if (timer.unref) timer.unref();
    bot.on('physicsTick', onTick);
  });
}

/** 垫脚上升：按住跳跃连发往脚下放置，每次落地让开格子即成一格。 */
async function pillar(ctx, args, current) {
  const bot = ctx.bot;
  const count = Math.min(16, Math.max(1, Number(args.count || 3)));
  const wanted = args.item ? String(args.item) : '';
  const chosen = wanted ? itemByName(bot, wanted) : bestBlock(bot);
  if (!chosen) throw new Error(wanted ? `背包里没有 ${wanted}` : '背包里没有能垫脚的方块');
  if (!(bot.registry && bot.registry.blocksByName && bot.registry.blocksByName[chosen.name])) {
    throw new Error(`${chosen.name} 不是方块，垫不了`);
  }
  const startY = bot.entity.position.y;
  let placed = 0;
  let stopReason = '';
  for (let i = 0; i < count; i += 1) {
    if (current.cancelled) { stopReason = '已取消'; break; }
    const item = itemByName(bot, chosen.name);
    if (!item) { stopReason = `方块用完了：${chosen.name}`; break; }
    await waitForGround(bot, 2000);
    await bot.equip(item, 'hand');
    // 脚踩在耕地、台阶这类非整格方块上时，按脚下实心块算目标格
    const standing = bot.blockAt(bot.entity.position.offset(0, -0.1, 0));
    if (!standing || standing.boundingBox === 'empty') {
      stopReason = '脚下没有能靠着的方块';
      break;
    }
    const dest = standing.position.offset(0, 1, 0);
    const occupied = bot.blockAt(dest);
    if (occupied && occupied.name !== 'air') {
      stopReason = `脚下那格是 ${occupied.name}，垫不上去`;
      break;
    }
    await bot.lookAt(dest.offset(0.5, 0.5, 0.5), true);
    bot.setControlState('jump', true);
    let ok = false;
    const deadline = Date.now() + 1500;
    try {
      while (!ok && Date.now() < deadline) {
        // 不 await：按住右键是连发，失败的那几次由 catch 吞掉
        bot.placeBlock(standing, new Vec3(0, 1, 0)).catch(() => {});
        await new Promise((resolve) => setTimeout(resolve, 90));
        const now = bot.blockAt(dest);
        if (now && now.name === chosen.name) ok = true;
      }
    } finally {
      try { bot.setControlState('jump', false); } catch (error) { /* 已断开 */ }
    }
    if (!ok) {
      stopReason = '跳起来也没放上去，头顶可能被挡住';
      break;
    }
    placed += 1;
    await waitForGround(bot, 1500);
  }
  if (!placed) throw new Error(stopReason || '一块都没垫上去');
  await waitForGround(bot, 2000);
  const height = Math.round((bot.entity.position.y - startY) * 10) / 10;
  return { ok: true, data: {
    headline: `垫了 ${placed} 格，升高 ${height} 格${stopReason ? `，后面停住：${stopReason}` : ''}`,
    placed, height,
  } };
}

/** 把背包里的东西递给玩家：走到 1.5 格内、朝向对方丢在脚下。 */
async function giveToPlayer(ctx, args, current) {
  const bot = ctx.bot;
  const who = String(args.name || '').trim();
  if (!who) throw new Error('要递给谁，用 name 指定玩家');
  const target = findPlayerEntity(bot, who);
  if (!target) throw new Error(`附近没有 ${who}`);
  const wanted = String(args.item || '').trim();
  const item = itemByName(bot, wanted);
  if (!item) throw new Error(`背包里没有 ${wanted}`);
  const amount = Number(args.count || 0);
  const count = Math.min(item.count, amount > 0 ? amount : item.count);
  const gap = bot.entity.position.distanceTo(target.position);
  if (gap > 32) throw new Error(`离 ${who} 太远（${Math.round(gap)} 格），先走过去`);
  if (gap > 1.5) {
    bot.pathfinder.setGoal(goalsNear(target.position.x, target.position.y, target.position.z, 1));
    await waitForGoal(bot, 20000);
  }
  if (current.cancelled) throw new Error('已取消');
  await bot.lookAt(target.position.offset(0, 0.5, 0), true);
  await bot.toss(item.type, null, count);
  if (ctx.state) ctx.state.inventory = perception.snapshotInventory(bot);
  const left = itemByName(bot, item.name);
  return { ok: true, data: {
    headline: `把 ${item.name}×${count} 丢到 ${who} 脚边，背包里还剩 ${left ? left.count : 0}`,
    count, remaining: left ? left.count : 0,
  } };
}

async function attack(ctx, args) {
  const bot = ctx.bot;
  const wanted = String(args.name);
  // 玩家实体的 name 恒为 'player'，先按 username 找人，再退回实体类型名
  const target = findPlayerEntity(bot, wanted)
    || Object.values(bot.entities).find(
      (entity) => entity !== bot.entity && entity.name === wanted);
  if (!target) throw new Error(`附近没有 ${wanted}`);
  await swingAt(bot, target);
  return { ok: true, data: { headline: `攻击了 ${wanted}` } };
}

async function collect(ctx, args, current) {
  const bot = ctx.bot;
  const name = String(args.block);
  const bad = unknownBlock(bot, name);
  if (bad) throw new Error(bad);
  const wanted = Math.max(1, Number(args.count || 1));
  const distance = Number(args.maxDistance || 48);
  if (!bot.collectBlock) throw new Error('采集插件未加载');
  // 一次取够：匹配函数会被用来预筛区块调色板，那里传进来的方块没有坐标，
  // 不能用坐标做去重，否则整段区块会被跳过
  const positions = bot.findBlocks({
    matching: (candidate) => candidate && candidate.name === name,
    maxDistance: distance,
    count: wanted,
  });
  const targets = positions.map((position) => bot.blockAt(position)).filter(Boolean);
  if (!targets.length) throw new Error(`${distance} 格内没找到 ${name}`);
  // 一个方块走不过去不该拖垮整批：逐个采，记成功的个数
  const timeout = Number(args.timeoutMs || 120000);
  const deadline = Date.now() + timeout;
  let done = 0;
  let lastError = null;
  for (const block of targets) {
    if (current.cancelled) throw new Error('已取消');
    if (Date.now() >= deadline) break;
    try {
      await bot.collectBlock.collect([block], {
        ignoreNoPath: true,
        timeout: Math.max(1000, deadline - Date.now()),
      });
      done += 1;
    } catch (error) {
      lastError = error;
    }
  }
  if (!done) throw lastError || new Error(`没采到 ${name}`);
  if (ctx.state) ctx.state.inventory = perception.snapshotInventory(bot);
  const note = done < targets.length ? `（${targets.length - done} 个走不过去）` : '';
  return { ok: true, data: { headline: `采集 ${done} 个 ${name}${note}` } };
}

async function craft(ctx, args, current) {
  const bot = ctx.bot;
  const name = String(args.item);
  const count = Math.max(1, Number(args.count || 1));
  const list = bot.recipesAll(null, null, true)
    .filter((recipe) => recipe.result && recipe.result.name === name);
  if (!list.length) throw new Error(`没有 ${name} 的配方，或材料不认识`);
  // 先用手上材料试一次，配方不可行时换下一个
  let done = 0;
  let lastError = null;
  let table = null;
  for (const recipe of list) {
    if (current.cancelled) throw new Error('已取消');
    const needTable = Boolean(recipe.requiresTable);
    try {
      if (needTable) {
        table = findNearestBlock(bot, 'crafting_table', 32);
        if (!table) { lastError = new Error('附近没有工作台'); continue; }
        bot.pathfinder.setGoal(goalsNear(table.position.x, table.position.y, table.position.z, 2));
        await waitForGoal(bot, 20000);
      }
      const making = Math.max(1, Math.ceil((count - done) / (recipe.result.count || 1)));
      await bot.craft(recipe, making, needTable ? bot.blockAt(table.position) : undefined);
      done += making * (recipe.result.count || 1);
      if (done >= count) break;
    } catch (error) {
      lastError = error;
    }
  }
  if (!done) throw lastError || new Error(`合成 ${name} 失败`);
  if (ctx.state) ctx.state.inventory = perception.snapshotInventory(bot);
  return { ok: true, data: { headline: `合成了 ${done} 个 ${name}` } };
}

async function smelt(ctx, args, current) {
  const bot = ctx.bot;
  const name = String(args.item);
  const count = Math.max(1, Number(args.count || 1));
  const furnaceBlock = findNearestBlock(bot, 'furnace', 32)
    || findNearestBlock(bot, 'lit_furnace', 32);
  if (!furnaceBlock) throw new Error('附近没有熔炉');
  bot.pathfinder.setGoal(goalsNear(
    furnaceBlock.position.x, furnaceBlock.position.y, furnaceBlock.position.z, 2));
  await waitForGoal(bot, 20000);
  if (current.cancelled) throw new Error('已取消');
  const furnace = await bot.openFurnace(furnaceBlock);
  try {
    const fuelName = args.fuel ? String(args.fuel) : null;
    if (fuelName) {
      const fuel = itemByName(bot, fuelName);
      if (!fuel) throw new Error(`背包里没有 ${fuelName}`);
      await furnace.putFuel(fuel.type, null, Math.min(fuel.count, count));
    }
    const input = itemByName(bot, name);
    if (!input) throw new Error(`背包里没有 ${name}`);
    await furnace.putInput(input.type, null, Math.min(input.count, count));
    await waitFor(bot, 'update', 5000).catch(() => {});
    await new Promise((resolve) => setTimeout(resolve, 3000));
    await furnace.takeOutput();
    const output = perception.snapshotInventory(bot);
    if (ctx.state) ctx.state.inventory = output;
    return { ok: true, data: { headline: `熔炼完成，背包里有 ${output.length} 种物品` } };
  } finally {
    try { furnace.close(); } catch (error) { /* 已关闭 */ }
  }
}

async function container(ctx, args) {
  const bot = ctx.bot;
  const position = new Vec3(Number(args.x), Number(args.y), Number(args.z));
  const block = bot.blockAt(position);
  if (!block) throw new Error('该坐标没有方块');
  const box = await bot.openContainer(block);
  try {
    const items = box.containerItems().map((item) => ({
      name: item.name, count: item.count,
    }));
    let moved = '';
    if (args.take) {
      const wanted = box.containerItems()
        .filter((item) => item.name === String(args.take));
      for (const item of wanted) await box.withdraw(item.type, null, item.count);
      moved += `取出 ${args.take}×${wanted.reduce((sum, i) => sum + i.count, 0)}；`;
    }
    if (args.put) {
      const held = itemByName(bot, String(args.put));
      if (held) {
        await box.deposit(held.type, null, held.count);
        moved += `存入 ${args.put}×${held.count}；`;
      }
    }
    if (ctx.state) ctx.state.inventory = perception.snapshotInventory(bot);
    return {
      ok: true,
      data: {
        headline: `打开${block.name}：${items.length} 种物品${moved ? '；' + moved : ''}`,
        items,
      },
    };
  } finally {
    try { box.close(); } catch (error) { /* 已关闭 */ }
  }
}

async function sleep(ctx) {
  const bot = ctx.bot;
  const bed = bot.findBlock({
    matching: (candidate) => candidate && candidate.name.endsWith('_bed'),
    maxDistance: 32,
  });
  if (!bed) throw new Error('32 格内没有床');
  bot.pathfinder.setGoal(goalsNear(bed.position.x, bed.position.y, bed.position.z, 2));
  await waitForGoal(bot, 20000);
  await bot.sleep(bed);
  return { ok: true, data: { headline: '睡下了' } };
}

async function fish(ctx) {
  const bot = ctx.bot;
  const rod = bot.inventory.items().find((item) => item.name === 'fishing_rod');
  if (!rod) throw new Error('背包里没有鱼竿');
  await bot.equip(rod, 'hand');
  const caught = await bot.fish();
  return { ok: true, data: { headline: caught ? `钓到 ${caught.name}` : '钓上来一条鱼' } };
}

async function toss(ctx, args) {
  const bot = ctx.bot;
  const item = itemByName(bot, String(args.item));
  if (!item) {
    return { ok: false, code: 'item_missing', reason: `背包里没有 ${String(args.item)}` };
  }
  const wanted = Number(args.count || 0);
  const count = wanted > 0 ? Math.min(wanted, item.count) : item.count;
  await bot.toss(item.type, null, count);
  if (ctx.state) ctx.state.inventory = perception.snapshotInventory(bot);
  return { ok: true, data: { headline: `丢出 ${item.name}×${count}` } };
}

async function eat(ctx) {
  const bot = ctx.bot;
  const food = bot.inventory.items().find(isEdible);
  if (!food) throw new Error('背包里没有吃的');
  await bot.equip(food, 'hand');
  await bot.consume();
  if (ctx.state) {
    ctx.state.food = bot.food;
    ctx.state.inventory = perception.snapshotInventory(bot);
  }
  return { ok: true, data: { headline: `吃了 ${food.name}，饥饿 ${bot.food}/20` } };
}

/** 目标点：寻路用，延迟取 pathfinder 以便缺插件时给出可读错误。 */
function goalsNear(x, y, z, range) {
  const { goals } = require('mineflayer-pathfinder');
  return new goals.GoalNear(x, y, z, range);
}

module.exports = {
  state, task, cancel, chat, command, players, look, equip, findBlock, survey, readSign, scoreboard,
  stopFollow, recipe, dig, place, placeAt, attack, collect, craft, smelt, container, sleep,
  fish, eat, toss, till, plant, harvest, breed, fill, pillar, giveToPlayer, goalsNear,
};
