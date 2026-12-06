'use strict';

/** 合成类 op：合成、熔炼与配方查询。 */

const {
  requireBot, itemByName, findNearestBlock, waitForGoal, nameOf, vecOf,
} = require('../util');
const perception = require('../perception');
const recipes = require('../recipes');
const { placeCraftingTable, goalsNear } = require('../primitives');
const { Op } = require('../../../runtime/op');

// 产出槽轮询间隔
const SMELT_POLL_MS = 500;
// 连续这么多次没产出、没燃料、进度不动，判炉子熄了
const IDLE_POLLS = 3;
// 还没见过炉子点着时给更长的宽限，等它点燃
const STARTUP_POLLS = 12;
// 烧一个要的秒数
const SMELT_SECONDS = 10;

const STOP_TEXT = { done: '', fuel_out: '，燃料烧完了', timeout: '，到时限' };

// 一个燃料能烧的秒数
const FUEL_SECONDS = {
  coal: 80, charcoal: 80, coal_block: 800, blaze_rod: 120, dried_kelp_block: 200,
};

// 手挑燃料的优先顺序：先挑烧得久的，木头放后面
const FUEL_ORDER = ['coal', 'charcoal', 'coal_block', 'blaze_rod', 'dried_kelp_block'];

// 木板、原木、木头都能当燃料
const WOOD_FUEL = /(_planks|_log|_wood)$/;

/** 缺料方案里已备齐的比例，用来把最接近的配方排在前面。 */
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

class CraftOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const name = nameOf(this.args);
    const count = Math.max(1, Number(this.args.count || 1));
    const def = bot.registry && bot.registry.itemsByName && bot.registry.itemsByName[name];
    if (!def) throw new Error(`没有叫「${name}」的物品`);
    // 配方要按物品 id 查；结果的 RecipeItem 只有 id，没有名字
    const list = bot.recipesAll(def.id, null, true);
    if (!list.length) throw new Error(`没有 ${name} 的配方`);
    // 同一物品常有多个配方变体，先筛掉材料不齐的
    const candidates = list.map((recipe) => {
      const making = Math.max(1, Math.ceil(count / (recipe.result.count || 1)));
      return { recipe, making, missing: recipes.missingOf(bot, recipe, making) };
    });
    const usable = candidates.filter((item) => item.missing.length === 0);
    if (!usable.length) {
      const plans = candidates
        .map((item) => ({ missing: item.missing, ratio: missingRatio(item.missing) }))
        .sort((left, right) => right.ratio - left.ratio)
        .slice(0, 2)
        .map((item) => item.missing
          .map((row) => `${row.name}×${row.need}（有 ${row.have}）`).join('、'))
        .filter(Boolean);
      throw new Error(`合成 ${name} 缺少材料：${plans.join(' 或 ')}`);
    }
    let done = 0;
    let lastError = null;
    let lastAttempt = null;
    let table = null;
    let expired = false;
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
            // 走不到跟前也照样试：够得着就能用台子
            try {
              await waitForGoal(bot, this.within(20000));
            } catch (error) {
              if (bot.entity.position.distanceTo(table.position) > 4.5) throw error;
            }
          }
        }
        await bot.craft(recipe, making, needTable ? bot.blockAt(table.position) : undefined);
        done += making * (recipe.result.count || 1);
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
    const furnaceBlock = findNearestBlock(bot, 'furnace', 32)
      || findNearestBlock(bot, 'lit_furnace', 32);
    if (!furnaceBlock) throw new Error('附近没有熔炉');
    bot.pathfinder.setGoal(goalsNear(
      furnaceBlock.position.x, furnaceBlock.position.y, furnaceBlock.position.z, 2));
    // 走不到跟前也照样试：够得着就能开，寻路失败不该让整次熔炼作废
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
      // 背包没料但炉里还有上次剩下的，就接着烧完取回
      if (!input && !loaded) {
        return { ok: false, code: 'no_input',
          reason: `背包和熔炉里都没有 ${name}` };
      }
      const fuel = fuelChoice(bot, this.args);
      // 燃料槽空、炉子没在烧且没有可投的燃料：停手
      if (!furnace.fuelItem() && !(Number(furnace.fuelSeconds) > 0) && !fuel) {
        throw new Error('背包里没有能当燃料的东西，炉子也没在烧');
      }
      const target = Math.min(count, loaded + (input ? input.count : 0));
      const toPut = target - loaded;
      // 炉里留下的成品先取走，单独报，不算进本次烧出来的数量
      let cleared = '';
      const pending = furnace.outputItem();
      if (pending) {
        cleared = `${pending.name}×${pending.count}`;
        await furnace.takeOutput();
      }
      let fuelUsed = '';
      // 炉里原有的燃料也算数：之前的调用投过，本次沿用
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
        // added 本次投的；carried 炉里本来在烧；in_slot 燃料槽有料；空串是没找到燃料
        fuelSource,
        fuelLeft,
        position: vecOf(furnaceBlock),
      } };
    } finally {
      try { furnace.close(); } catch (error) { /* 已关闭 */ }
    }
  }
}

/** 取产出：炉子熄了就收手。 */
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

/** 炉子在烧：方块点着了，或者进度在走、燃料还有剩。 */
function isBurning(bot, furnace, position, lastProgress) {
  if (position && litAt(bot, position)) return true;
  if (Number(furnace.fuelSeconds) > 0) return true;
  const progress = Number(furnace.progress);
  return Number.isFinite(progress) && progress > lastProgress;
}

/** 方块自带的点燃状态；低版本没有这个属性时返回 false。 */
function litAt(bot, position) {
  const block = bot.blockAt(position);
  if (!block) return false;
  if (block.name === 'lit_furnace') return true;
  if (typeof block.getProperties !== 'function') return false;
  const props = block.getProperties() || {};
  return props.lit === true || props.lit === 'true';
}

/** 燃料：参数指定就用指定的，否则从背包挑最好烧的。 */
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

/** 一个燃料能烧多少秒；认不出返回 0。 */
function fuelSecondsOf(name) {
  if (FUEL_SECONDS[name]) return FUEL_SECONDS[name];
  if (WOOD_FUEL.test(name)) return 15;
  return 0;
}

class RecipeOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const wanted = nameOf(this.args);
    const count = Math.max(1, Number(this.args.count || 1));
    const tree = recipes.buildRecipeTree(this.ctx.bot, wanted, count, 4);
    if (!tree) {
      return { ok: false, code: 'no_recipe', reason: `没有 ${wanted} 的配方，或它能直接采集` };
    }
    return { ok: true, data: {
      headline: `做 ${count} 个 ${wanted}：${recipes.describeTree(tree)}`,
      tree,
    } };
  }
}

module.exports = { CraftOp, SmeltOp, RecipeOp };
