'use strict';

/** 工作方块类 op：合成、熔炼、附魔、铁砧与锻造台。 */

const { requireBot, itemByName, findNearestBlock, waitForGoal, nameOf, vecOf,
  notFoundResult } = require('../util');
const { point } = require('../structures');
const perception = require('../perception');
const recipes = require('../recipes');
const { placeCraftingTable, goalsNear, withDeadline, pause } = require('../primitives');
const { walkNear } = require('../navigation');
const { Op } = require('../../../runtime/op');

// 产出槽轮询间隔，毫秒
const SMELT_POLL_MS = 500;
// 连续这么多次轮询无产出且进度不动，判炉子熄灭
const IDLE_POLLS = 3;
// 尚未观察到点燃时的宽限轮询次数
const STARTUP_POLLS = 12;
// 烧炼一个物品所需秒数
const SMELT_SECONDS = 10;

const STOP_TEXT = { done: '', fuel_out: '，燃料烧完了', timeout: '，到时限' };

// 每种燃料可燃烧的秒数
const FUEL_SECONDS = {
  coal: 80, charcoal: 80, coal_block: 800, blaze_rod: 120, dried_kelp_block: 200,
};

// 燃料选取的优先顺序
const FUEL_ORDER = ['coal', 'charcoal', 'coal_block', 'blaze_rod', 'dried_kelp_block'];

// 木板、原木、木头可作燃料
const WOOD_FUEL = /(_planks|_log|_wood)$/;

// 搜索半径与操作距离，单位格；APPROACH_MS 为毫秒
const WORK_SCAN = 32;
const WORK_REACH = 4.5;
const WORK_APPROACH_RANGE = 3;
const APPROACH_MS = 10000;

// 铁砧的三级损耗状态
const ANVIL_NAMES = ['anvil', 'chipped_anvil', 'damaged_anvil'];

/** 有坐标就校验该格，否则找最近的同名方块。 */
function findWorkstation(op, bot, names, label, hint) {
  if (op.args.position !== undefined || op.args.x !== undefined) {
    const dest = point(op.args);
    const block = bot.blockAt(dest);
    if (!block) throw new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 不在已加载的区块里`);
    if (!names.includes(block.name)) {
      throw new Error(`(${dest.x}, ${dest.y}, ${dest.z}) 是 ${block.name}，不是${label}`);
    }
    return block;
  }
  const found = bot.findBlocks({
    matching: (block) => block && names.includes(block.name),
    maxDistance: WORK_SCAN,
    count: 1,
  }) || [];
  if (!found.length) throw new Error(`${WORK_SCAN} 格内没有${label}，先${hint}`);
  return bot.blockAt(found[0]);
}

/** 走到可开界面的距离，够不着时报坐标与原因。 */
async function approachBlock(op, bot, block, label) {
  if (bot.entity.position.distanceTo(block.position) <= WORK_REACH) return;
  const stopped = await walkNear(op.ctx, block.position, WORK_APPROACH_RANGE,
    op.within(APPROACH_MS));
  if (bot.entity.position.distanceTo(block.position) <= WORK_REACH) return;
  const spot = `${block.position.x}, ${block.position.y}, ${block.position.z}`;
  const why = stopped && stopped.message ? stopped.message : '停在附近但还差一点';
  throw new Error(`(${spot}) 的${label}够不着：${why}`);
}

/** 缺料方案里已备齐的比例。 */
function missingRatio(rows) {
  let need = 0;
  let have = 0;
  for (const row of rows) {
    const count = Math.max(0, Number(row.need) || 0);
    need += count;
    have += Math.min(Math.max(0, Number(row.have) || 0), count);
  }
  return need ? have / need : 0;
}

// 窗口内容与服务端脱节时的报错
const WINDOW_DESYNC = /updateSlot|transaction for clicking|did not fire/i;

async function closeStrayWindow(bot) {
  const window = bot.currentWindow;
  if (!window) return;
  try {
    await bot.closeWindow(window);
  } catch (error) { /* 已经关了 */ }
}

function countOfType(bot, type) {
  return ((bot.inventory && bot.inventory.items()) || [])
    .filter((item) => item.type === type)
    .reduce((sum, item) => sum + item.count, 0);
}

/** 合成一次；窗口脱节时关窗重开，服务端会重发整包内容。 */
async function craftWithResync(bot, recipe, making, tableBlock) {
  try {
    return await bot.craft(recipe, making, tableBlock);
  } catch (error) {
    if (!WINDOW_DESYNC.test(String(error && error.message))) throw error;
    await closeStrayWindow(bot);
    return bot.craft(recipe, making, tableBlock);
  }
}

class CraftOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const name = nameOf(this.args);
    const count = Math.max(1, Number(this.args.count || 1));
    const def = bot.registry && bot.registry.itemsByName && bot.registry.itemsByName[name];
    if (!def) throw new Error(`没有叫「${name}」的物品`);
    // 配方按物品 id 查，RecipeItem 只有 id 没有名字
    const list = bot.recipesAll(def.id, null, true);
    if (!list.length) throw new Error(`没有 ${name} 的配方`);
    // 同一物品可能有多个配方变体
    const candidates = list.map((recipe) => {
      const making = Math.max(1, Math.ceil(count / (recipe.result.count || 1)));
      return { recipe, making, missing: recipes.missingOf(bot, recipe, making) };
    });
    const usable = candidates.filter((item) => item.missing.length === 0);
    if (!usable.length) {
      const ranked = candidates
        .map((item) => ({ missing: item.missing, ratio: missingRatio(item.missing) }))
        .sort((left, right) => right.ratio - left.ratio);
      const plans = ranked.slice(0, 3)
        .map((item) => item.missing
          .map((row) => `${row.name}×${row.need}（有 ${row.have}）`).join('、'))
        .filter(Boolean);
      const more = ranked.length > plans.length
        ? `，另有 ${ranked.length - plans.length} 种配方` : '';
      throw new Error(`合成 ${name} 缺少材料：${plans.join(' 或 ')}${more}`);
    }
    let done = 0;
    let lastError = null;
    let lastAttempt = null;
    let table = null;
    let expired = false;
    await closeStrayWindow(bot);
    for (const { recipe } of usable) {
      if (this.cancelled) throw new Error('已取消');
      if (this.remainingMs() <= 0) { expired = true; break; }
      const needTable = Boolean(recipe.requiresTable);
      const making = Math.max(1, Math.ceil((count - done) / (recipe.result.count || 1)));
      lastAttempt = { recipe, making };
      try {
        if (needTable) {
          table = findNearestBlock(bot, 'crafting_table', 32)
            || await placeCraftingTable(bot);
          if (bot.entity.position.distanceTo(table.position) > 3) {
            bot.pathfinder.setGoal(
              goalsNear(table.position.x, table.position.y, table.position.z, 2));
            try {
              await waitForGoal(bot, this.within(20000));
            } catch (error) {
              if (bot.entity.position.distanceTo(table.position) > 4.5) throw error;
            }
          }
        }
        const before = countOfType(bot, def.id);
        await craftWithResync(bot, recipe, making,
          needTable ? bot.blockAt(table.position) : undefined);
        // 按背包实际增量记账：服务端没接受时客户端会以为自己合成了
        const gained = countOfType(bot, def.id) - before;
        if (gained <= 0) throw new Error('合成后背包数量没有增加，客户端与服务端不同步');
        done += gained;
        if (done >= count) break;
      } catch (error) {
        lastError = error;
      }
    }
    if (!done && !expired) {
      const lack = lastAttempt
        ? recipes.missingOf(bot, lastAttempt.recipe, lastAttempt.making) : [];
      if (lack.length) {
        const rows = lack.map((row) => `${row.name}×${row.need}（有 ${row.have}）`).join('、');
        throw new Error(`合成 ${name} 缺少材料：${rows}`);
      }
      if (lastError && WINDOW_DESYNC.test(String(lastError.message || ''))) {
        // 文案里不能出现英文 timeout：explainError 会把整句替换成「超时」
        const why = String(lastError.message).replace(/did not fire within timeout of \d+ms/i,
          '窗口同步超时');
        throw new Error(`合成 ${name} 失败：背包与服务端可能不同步（${why}）；`
          + '先开一次箱子让背包重新同步，再试合成');
      }
      throw lastError || new Error(`合成 ${name} 失败`);
    }
    if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
    return { ok: true, data: {
      headline: `合成了 ${done} 个 ${name}${expired ? '（到时限）' : ''}`,
      item: name, count: done, timedOut: expired,
    } };
  }
}

class SmeltOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const name = nameOf(this.args);
    const count = Math.max(1, Number(this.args.count || 1));
    const deadline = Date.now() + this.remainingMs();
    // 正在烧的熔炉叫 lit_furnace，与未点燃的按距离取最近的一个
    const furnaceBlock = bot.findBlock({
      matching: (block) => block && (block.name === 'furnace' || block.name === 'lit_furnace'),
      maxDistance: 32,
    });
    if (!furnaceBlock) throw new Error('附近没有熔炉');
    bot.pathfinder.setGoal(goalsNear(
      furnaceBlock.position.x, furnaceBlock.position.y, furnaceBlock.position.z, 2));
    // 寻路失败但已够得着时继续
    try {
      await waitForGoal(bot, Math.max(1000, Math.min(20000, deadline - Date.now())));
    } catch (error) {
      if (bot.entity.position.distanceTo(furnaceBlock.position) > 4.5) throw error;
    }
    if (this.cancelled) throw new Error('已取消');
    const furnace = await bot.openFurnace(furnaceBlock);
    try {
      const input = itemByName(bot, name);
      const inSlot = furnace.inputItem();
      if (inSlot && inSlot.name !== name) {
        throw new Error(`熔炉输入槽里是 ${inSlot.name}，不是 ${name}`);
      }
      const loaded = inSlot ? Math.min(Number(inSlot.count) || 0, count) : 0;
      // 背包没料但炉里还有上次剩下的，继续烧完
      if (!input && !loaded) {
        return { ok: false, code: 'no_input',
          reason: `背包和熔炉里都没有 ${name}` };
      }
      const fuel = fuelChoice(bot, this.args);
      // 燃料槽空、炉子没在烧且无可用燃料时中止
      if (!furnace.fuelItem() && !(Number(furnace.fuelSeconds) > 0) && !fuel) {
        throw new Error('背包里没有能当燃料的东西，炉子也没在烧');
      }
      const target = Math.min(count, loaded + (input ? input.count : 0));
      const toPut = target - loaded;
      // 炉里已有的成品单独报，不计入本次产出
      let cleared = '';
      const pending = furnace.outputItem();
      if (pending) {
        cleared = `${pending.name}×${pending.count}`;
        await furnace.takeOutput();
      }
      let fuelUsed = '';
      // 炉里原有的燃料本次沿用
      let fuelSource = '';
      const carried = Number(furnace.fuelSeconds) > 0;
      if (fuel && !furnace.fuelItem()) {
        const per = fuelSecondsOf(fuel.name) || SMELT_SECONDS;
        const need = Math.max(1, Math.ceil((toPut * SMELT_SECONDS) / per));
        await furnace.putFuel(fuel.type, null, Math.min(fuel.count, need));
        fuelUsed = fuel.name;
        fuelSource = 'added';
      } else if (carried) {
        fuelSource = 'carried';
      } else if (furnace.fuelItem()) {
        fuelSource = 'in_slot';
      }
      if (toPut > 0) await furnace.putInput(input.type, null, toPut);
      const collected = await collectOutput(this, furnace, target, deadline,
                                            furnaceBlock.position);
      const remaining = Math.max(0, target - collected.count);
      const fuelLeft = Number(furnace.fuelSeconds) > 0 ? Math.round(furnace.fuelSeconds) : 0;
      if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
      if (!collected.count) {
        const tail = collected.stopped === 'fuel_out'
          ? `燃料在烧完 ${remaining} 个之前就没了，补燃料后再调 smelt 能接着烧`
          : `${remaining} 个还在熔炉里`;
        return { ok: false, code: collected.stopped === 'fuel_out' ? 'out_of_fuel' : 'smelt_timeout',
          reason: `一个 ${name} 也没烧出来${STOP_TEXT[collected.stopped]}，${tail}` };
      }
      return { ok: true, data: {
        headline: `熔炼 ${collected.count} 个 ${name}${STOP_TEXT[collected.stopped]}`
          + (remaining ? `，${remaining} 个还在熔炉里` : '')
          + (cleared ? `，另外取回炉里原有的 ${cleared}` : ''),
        item: name,
        taken: collected.count,
        remaining,
        stopped: collected.stopped,
        cleared,
        fuel: fuelUsed,
        // added 本次投入；carried 炉内已在烧；in_slot 槽内有料；空串为没找到燃料
        fuelSource,
        fuelLeft,
        position: vecOf(furnaceBlock),
      } };
    } finally {
      try { furnace.close(); } catch (error) { /* 已关闭 */ }
    }
  }
}

/** 轮询取产出，炉子熄灭时结束。 */
async function collectOutput(op, furnace, target, deadline, position) {
  const bot = op.ctx.bot;
  let count = 0;
  let idle = 0;
  let seenBurning = false;
  let lastProgress = Number(furnace.progress);
  let stopped = 'timeout';
  while (count < target) {
    if (Date.now() >= deadline) break;
    if (op.cancelled) throw new Error('已取消');
    const output = furnace.outputItem();
    if (output) {
      const got = Math.max(1, Number(output.count) || 1);
      await furnace.takeOutput();
      count += Math.min(got, target - count);
      idle = 0;
      continue;
    }
    if (isBurning(bot, furnace, position, lastProgress)) {
      idle = 0;
      seenBurning = true;
    } else if ((idle += 1) >= (seenBurning ? IDLE_POLLS : STARTUP_POLLS)) {
      stopped = 'fuel_out';
      break;
    }
    const progress = Number(furnace.progress);
    if (Number.isFinite(progress)) lastProgress = progress;
    await new Promise((resolve) => {
      const timer = setTimeout(resolve, SMELT_POLL_MS);
      if (timer.unref) timer.unref();
    });
  }
  if (count >= target) stopped = 'done';
  return { count, stopped };
}

/** 熔炉是否在燃烧。 */
function isBurning(bot, furnace, position, lastProgress) {
  if (position && litAt(bot, position)) return true;
  if (Number(furnace.fuelSeconds) > 0) return true;
  const progress = Number(furnace.progress);
  return Number.isFinite(progress) && progress > lastProgress;
}

/** 方块点燃状态；低版本无该属性时返回 false。 */
function litAt(bot, position) {
  const block = bot.blockAt(position);
  if (!block) return false;
  if (block.name === 'lit_furnace') return true;
  if (typeof block.getProperties !== 'function') return false;
  const props = block.getProperties() || {};
  return props.lit === true || props.lit === 'true';
}

/** 燃料：参数指定就用指定的，否则从背包选取。 */
function fuelChoice(bot, args) {
  const wanted = args && args.fuel ? nameOf(args, 'fuel') : '';
  if (wanted) {
    const named = itemByName(bot, wanted);
    if (!named) throw new Error(`背包里没有 ${wanted}`);
    return named;
  }
  const items = bot.inventory.items();
  for (const name of FUEL_ORDER) {
    const found = items.find((item) => item.name === name);
    if (found) return found;
  }
  return items.find((item) => WOOD_FUEL.test(item.name))
    || items.find((item) => item.name === 'stick')
    || null;
}

/** 该燃料可燃烧的秒数；认不出返回 0。 */
function fuelSecondsOf(name) {
  if (FUEL_SECONDS[name]) return FUEL_SECONDS[name];
  if (WOOD_FUEL.test(name)) return 15;
  return 0;
}

// 开界面后等三个选项同步的上限，毫秒
const ENCHANT_READY_MS = 4000;

// 放入槽位后等服务器回包，毫秒
const ENCHANT_SETTLE_MS = 400;

// 附魔等级罗马数字只到 5，更高用阿拉伯数字
const ROMAN = ['', 'I', 'II', 'III', 'IV', 'V'];

/** 附魔名与等级拼成文本；id 认不出时只给等级。 */
function enchantLabel(bot, expected) {
  if (!expected || typeof expected.enchant !== 'number' || expected.enchant < 0) return '';
  const table = (bot.registry && bot.registry.enchantments) || {};
  const found = Object.values(table).find((entry) => entry && entry.id === expected.enchant);
  const level = expected.level > 0 ? (ROMAN[expected.level] || String(expected.level)) : '';
  if (!found) return level;
  return `${found.name}${level ? ' ' + level : ''}`;
}

/** 等附魔选项同步完成；超时返回 false。 */
function waitEnchantReady(table, timeoutMs) {
  const ready = () => (table.enchantments || []).every((slot) => slot.level >= 0);
  if (ready()) return Promise.resolve(true);
  return new Promise((resolve) => {
    let timer = null;
    const done = (value) => {
      if (timer) clearTimeout(timer);
      table.removeListener('ready', onReady);
      resolve(value);
    };
    const onReady = () => done(true);
    timer = setTimeout(() => done(false), timeoutMs);
    if (timer.unref) timer.unref();
    table.once('ready', onReady);
  });
}

/** 给了 choice 用它，否则选等级最高的一档。 */
function pickEnchantChoice(table, asked) {
  const slots = table.enchantments || [];
  if (asked !== undefined && asked !== null && asked !== '') {
    const index = Number(asked);
    if (!Number.isInteger(index) || index < 0 || index > 2) {
      throw new Error(`choice 只能是 0、1、2，收到 ${JSON.stringify(asked)}`);
    }
    if (!slots[index] || slots[index].level < 0) {
      throw new Error(`第 ${index + 1} 档用不了：经验等级不够或青金石不足`);
    }
    return index;
  }
  let best = -1;
  slots.forEach((slot, index) => {
    if (!slot || slot.level < 0) return;
    if (best < 0 || slot.level > slots[best].level) best = index;
  });
  if (best < 0) throw new Error('三个附魔选项都用不了：经验等级不够或青金石不足');
  return best;
}

class EnchantOp extends Op {
  async execute() {

    const bot = this.ctx.bot;
    const missed = notFoundResult(this.args);
    if (missed) return missed;
    const table = findWorkstation(this, bot, ['enchanting_table'], '附魔台',
      "craft({item:'enchanting_table'}) 放下");
    await approachBlock(this, bot, table, '附魔台');
    const wanted = nameOf(this.args, ['item']);
    const target = wanted ? itemByName(bot, wanted) : bot.heldItem;
    if (!target) {
      throw new Error(wanted ? `背包里没有 ${wanted}` : '手上没有要附魔的物品，用 equip 拿到手上或传 item');
    }
    const lapis = itemByName(bot, 'lapis_lazuli');
    if (!lapis) throw new Error('背包里没有 lapis_lazuli，附魔要消耗青金石');
    return this.runAtTable(bot, table, target, lapis);
  }

  async runAtTable(bot, table, target, lapis) {
    let window = null;
    try {
      window = await bot.openEnchantmentTable(table);
      await window.putTargetItem(target);
      await pause(ENCHANT_SETTLE_MS);
      await window.putLapis(lapis);
      const synced = await waitEnchantReady(window, Math.min(ENCHANT_READY_MS, this.remainingMs()));
      const options = (window.enchantments || []).map((slot) => ({
        level: slot.level,
        enchant: enchantLabel(bot, slot.expected),
      }));
      if (!synced || options.every((slot) => slot.level < 0)) {
        throw new Error('附魔选项没出来：经验等级不够，或附魔台周围书架不足，或青金石没放进去');
      }
      const choice = pickEnchantChoice(window, this.args.choice);
      const enchanted = await window.enchant(choice);
      await window.takeTargetItem();
      return { ok: true, data: {
        headline: `附魔 ${target.name}：第 ${choice + 1} 档，等级 ${options[choice].level}`
          + `${options[choice].enchant ? '，' + options[choice].enchant : ''}`,
        item: (enchanted && enchanted.name) || target.name,
        choice,
        level: options[choice].level,
        enchantments: options,
        position: vecOf(table),
      } };
    } finally {
      if (window) {
        try { window.close(); } catch (error) { /* 已经关了 */ }
      }
    }
  }
}

// 开界面后等产出同步的上限，毫秒
const OPEN_MS = 3000;
const OUTPUT_WAIT_MS = 2500;
const OUTPUT_POLL_MS = 100;

/** 背包里没有时抛出带物品名的错误。 */
function needItem(bot, name, what) {
  const item = itemByName(bot, name);
  if (!item) throw new Error(`背包里没有 ${name}${what ? `，${what}` : ''}`);
  return item;
}

class AnvilOp extends Op {
  async execute() {
    const bot = this.ctx.bot;
    const wanted = String(this.args.item || '').trim();
    if (!wanted) throw new Error('anvil 缺少 item：要修、要合并或要改名的那件');
    const block = findWorkstation(this, bot, ANVIL_NAMES, '铁砧',
      "craft({item:'anvil'}) 放下");
    await approachBlock(this, bot, block, '铁砧');
    const main = needItem(bot, wanted);
    const second = this.secondItem(bot, main);
    const name = String(this.args.name || '').trim();
    if (!second && !name) {
      throw new Error(`${wanted} 没有可用的修补材料，也没有给 name；`
        + `先备 ${this.materialName(bot, main) || '对应材料'}，或用 name 改名`);
    }
    const creative = Boolean(bot.game && bot.game.gameMode === 'creative');
    const cost = this.xpCost(bot, main, second, name, creative);
    const level = (bot.experience && bot.experience.level) || 0;
    if (!creative && cost > level) {
      throw new Error(`经验不够：这一步要 ${cost} 级，现在 ${level} 级`);
    }
    let window = null;
    try {
      window = await withDeadline(bot.openAnvil(block), Math.min(OPEN_MS, this.remainingMs()),
        '打开铁砧界面超时');
      if (second) await window.combine(main, second, name);
      else await window.rename(main, name);
      if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
      return { ok: true, data: {
        headline: second
          ? `修好 ${wanted}，花 ${cost} 级经验`
          : `把 ${wanted} 改名为 ${name}，花 ${cost} 级经验`,
        item: wanted,
        with: second ? second.name : '',
        name,
        cost,
        levelLeft: (bot.experience && bot.experience.level) || 0,
        position: vecOf(block),
      } };
    } catch (error) {
      throw new Error(this.explain(bot, error, wanted));
    } finally {
      if (window) {
        try { window.close(); } catch (error) { /* 已经关了 */ }
      }
    }
  }

  /** 第二件：显式给了 with 就用它，否则取这件装备的材料。 */
  secondItem(bot, main) {
    const asked = String(this.args.with || '').trim();
    if (asked) return needItem(bot, asked);
    const material = this.materialName(bot, main);
    return material ? itemByName(bot, material) : null;
  }

  /** 数据表里的修补材料名，认不出返回空串。 */
  materialName(bot, item) {
    const def = bot.registry && bot.registry.itemsByName
      && bot.registry.itemsByName[item.name];
    const list = def && def.repairWith;
    return Array.isArray(list) && list.length ? list[0] : '';
  }

  /** 这一步要几级经验；算不出时返回 0。 */
  xpCost(bot, main, second, name, creative) {
    try {
      const Item = require('prismarine-item')(bot.registry);
      const { xpCost } = Item.anvil(main, second || null, creative, name || '');
      return Number(xpCost) || 0;
    } catch (error) {
      return 0;
    }
  }

  /** 把插件抛出的英文断言转成中文原因。 */
  explain(bot, error, wanted) {
    const text = String((error && error.message) || '');
    if (/anvil-able/i.test(text)) {
      return `${wanted} 和第二件合不了：同名装备才能合耐久与附魔，材料修补要对得上装备`;
    }
    if (/enough xp/i.test(text)) return '经验不够，先攒等级再来';
    if (/Name is too long/i.test(text)) return '名字最多 35 个字符';
    return text || '铁砧没做成';
  }
}

class SmithOp extends Op {
  async execute() {
    const bot = this.ctx.bot;
    const wanted = String(this.args.item || '').trim();
    if (!wanted) throw new Error('smith 缺少 item：要升级的装备');
    const block = findWorkstation(this, bot, ['smithing_table'], '锻造台',
      "craft({item:'smithing_table'}) 放下");
    await approachBlock(this, bot, block, '锻造台');
    const base = needItem(bot, wanted);
    const material = needItem(bot, String(this.args.material || 'netherite_ingot'),
      '升级要一块下界合金锭');
    let window = null;
    try {
      window = await withDeadline(bot.openBlock(block), Math.min(OPEN_MS, this.remainingMs()),
        '打开锻造台界面超时');
      const slots = smithSlots(window);
      if (slots.template !== null) {
        const template = needItem(bot, String(this.args.template
          || 'netherite_upgrade_smithing_template'), '1.20 起升级要这块模板');
        await putInto(bot, window, template, slots.template);
      }
      await putInto(bot, window, base, slots.base);
      await putInto(bot, window, material, slots.addition);
      const output = await waitForOutput(window, slots.output, this.within(OUTPUT_WAIT_MS));
      if (!output) {
        throw new Error('锻造台没有产出：确认装备能升级、模板与锭都对，且槽位没放错');
      }
      await bot.putAway(slots.output);
      if (this.ctx.state) this.ctx.state.inventory = perception.snapshotInventory(bot);
      return { ok: true, data: {
        headline: `升级完成：${output.name}×${output.count}`,
        item: output.name,
        from: wanted,
        material: material.name,
        position: vecOf(block),
      } };
    } finally {
      if (window) {
        try { window.close(); } catch (error) { /* 已经关了 */ }
      }
    }
  }
}

/** 槽位布局：1.20 起四槽，模板、装备、材料、产出；更早三槽。 */
function smithSlots(window) {
  const start = Number(window.inventoryStart);
  if (start >= 4) return { template: 0, base: 1, addition: 2, output: 3 };
  return { template: null, base: 0, addition: 1, output: 2 };
}

/** 把一件物品放进指定槽位。 */
function putInto(bot, window, item, slot) {
  return bot.transfer({
    window,
    itemType: item.type,
    metadata: item.metadata,
    count: 1,
    nbt: item.nbt,
    sourceStart: window.inventoryStart,
    sourceEnd: window.inventoryEnd,
    destStart: slot,
    destEnd: slot + 1,
  });
}

/** 轮询产出槽，服务器计算完成后才有内容。 */
async function waitForOutput(window, slot, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const item = (window.slots || [])[slot];
    if (item) return item;
    await pause(OUTPUT_POLL_MS);
  }
  const last = (window.slots || [])[slot];
  return last || null;
}

module.exports = { CraftOp, SmeltOp, EnchantOp, AnvilOp, SmithOp };
