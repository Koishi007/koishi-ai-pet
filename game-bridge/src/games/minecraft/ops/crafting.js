'use strict';

/** 合成类 op：合成、熔炼与配方查询。 */

const {
  requireBot, itemByName, findNearestBlock, waitFor, waitForGoal, nameOf, vecOf,
} = require('../util');
const perception = require('../perception');
const recipes = require('../recipes');
const { placeCraftingTable, goalsNear } = require('../primitives');
const { Op } = require('../../../runtime/op');

class CraftOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const name = nameOf(this.args);
    const count = Math.max(1, Number(this.args.count || 1));
    const def = bot.registry && bot.registry.itemsByName && bot.registry.itemsByName[name];
    if (!def) throw new Error(`没有叫「${name}」的物品，用游戏 id`);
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
        .map((item) => item.missing
          .map((row) => `${row.name}×${row.need}（有 ${row.have}）`).join('、'))
        .filter(Boolean);
      throw new Error(`合成 ${name} 缺少材料：${plans.join(' 或 ')}`);
    }
    let done = 0;
    let lastError = null;
    let lastAttempt = null;
    let table = null;
    for (const { recipe } of usable) {
      if (this.cancelled) throw new Error('已取消');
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
            await waitForGoal(bot, 20000);
          }
        }
        await bot.craft(recipe, making, needTable ? bot.blockAt(table.position) : undefined);
        done += making * (recipe.result.count || 1);
        if (done >= count) break;
      } catch (error) {
        lastError = error;
      }
    }
    if (!done) {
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
      headline: `合成了 ${done} 个 ${name}`,
      item: name, count: done,
    } };
  }
}

class SmeltOp extends Op {
  async execute() {
  
    const bot = this.ctx.bot;
    const name = nameOf(this.args);
    const count = Math.max(1, Number(this.args.count || 1));
    const furnaceBlock = findNearestBlock(bot, 'furnace', 32)
      || findNearestBlock(bot, 'lit_furnace', 32);
    if (!furnaceBlock) throw new Error('附近没有熔炉');
    bot.pathfinder.setGoal(goalsNear(
      furnaceBlock.position.x, furnaceBlock.position.y, furnaceBlock.position.z, 2));
    await waitForGoal(bot, 20000);
    if (this.cancelled) throw new Error('已取消');
    const furnace = await bot.openFurnace(furnaceBlock);
    try {
      const fuelName = this.args.fuel ? nameOf(this.args, 'fuel') : null;
      if (fuelName) {
        const fuel = itemByName(bot, fuelName);
        if (!fuel) throw new Error(`背包里没有 ${fuelName}`);
        await furnace.putFuel(fuel.type, null, Math.min(fuel.count, count));
      }
      const input = itemByName(bot, name);
      if (!input) throw new Error(`背包里没有 ${name}`);
      await furnace.putInput(input.type, null, Math.min(input.count, count));
      await waitFor(bot, 'update', 5000).catch(() => {});
      // 熔一格要几秒，等到产出槽有东西再取，最多等 30 秒
      const smeltDeadline = Date.now() + 30000;
      while (Date.now() < smeltDeadline && !furnace.outputItem()) {
        if (this.cancelled) throw new Error('已取消');
        await new Promise((resolve) => setTimeout(resolve, 500));
      }
      if (furnace.outputItem()) await furnace.takeOutput();
      const output = perception.snapshotInventory(bot);
      if (this.ctx.state) this.ctx.state.inventory = output;
      return { ok: true, data: {
        headline: `熔炼完成，背包里有 ${output.length} 种物品`,
        item: name,
        position: vecOf(furnaceBlock),
        items: output,
      } };
    } finally {
      try { furnace.close(); } catch (error) { /* 已关闭 */ }
    }
  }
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
