'use strict';

/** 合成树推演：只读 bot 的注册表与配方库，不产生动作。 */

function itemNameOf(bot, id) {
  if (!bot || !bot.registry || !bot.registry.items) return '';
  const info = bot.registry.items[id];
  return info && info.name ? info.name : '';
}

/** 递归展开合成树：把「做 N 个 X 要什么」摊成原料清单，只读推演。 */
function buildRecipeTree(bot, itemName, count, depth, seen = new Set()) {
  if (!bot || depth <= 0 || !itemName) return null;
  const key = `${itemName}x${count}`;
  if (seen.has(key)) return null;
  seen.add(key);

  let recipes;
  try {
    const Recipe = require('prismarine-recipe')(bot.version);
    const def = bot.registry && bot.registry.itemsByName
      ? bot.registry.itemsByName[itemName]
      : null;
    if (!def) return null;
    recipes = Recipe.Recipe.find(def.id);
  } catch (error) {
    return null;
  }
  if (!recipes || !recipes.length) return null;

  const recipe = recipes[0];
  const perCraft = (recipe.result && recipe.result.count) || 1;
  const crafts = Math.ceil(count / perCraft);
  const ingredients = [];
  const shape = recipe.inShape || recipe.ingredients;
  const flattened = Array.isArray(shape) ? shape.flat(2) : [];
  const tally = {};
  for (const entry of flattened) {
    if (!entry || entry.id === null || entry.id === undefined) continue;
    const name = itemNameOf(bot, entry.id);
    if (!name) continue;
    // 配方库对「1 原木出 4 木板」这类给出负数，按比例折算，取绝对值即所需原料
    const unit = Math.abs(entry.count || 1);
    tally[name] = (tally[name] || 0) + unit * crafts;
  }
  let raw = true;
  for (const [name, need] of Object.entries(tally)) {
    const sub = buildRecipeTree(bot, name, need, depth - 1, seen);
    if (sub) raw = false;
    ingredients.push({ name, count: need, from: sub });
  }
  return { name: itemName, count, crafts, requiresTable: !!recipe.requiresTable,
           ingredients, raw };
}

/** 把合成树压成一行可读文本；只到第二层，免得事件里塞太多。 */
function describeTree(tree) {
  const parts = tree.ingredients
    .slice(0, 6)
    .map((entry) => `${entry.name}×${entry.count}`)
    .join('、');
  const extra = tree.ingredients.length > 6 ? ` 等 ${tree.ingredients.length} 种` : '';
  const table = tree.requiresTable ? '（要工作台）' : '';
  return `${parts}${extra}${table}`;
}

module.exports = { buildRecipeTree, describeTree };
