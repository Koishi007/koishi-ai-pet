'use strict';

/**
 * 挖掘时长：按原版 getDigSpeed 的次序算工具倍率与各项修正，给出挖一格的毫秒数。
 * 核心只认手持物品、目标方块与一组状态修正；bot 上的状态由 digTimeFor 取。
 */

const MINEABLE_PREFIX = 'mineable/';
const WATER_BLOCKS = new Set(['water', 'flowing_water']);
// 挖掘疲劳四档，再深的一律按最低档
const FATIGUE_MULTIPLIERS = [1, 0.3, 0.09, 0.0027];
const FATIGUE_FLOOR = 8.1e-4;
// 原版 getDestroyProgress 的两个惩罚：采得动、采不动
const HARVEST_PENALTY = 30;
const MISMATCH_PENALTY = 100;
const TICK_MS = 50;

/** 采得动这个方块的工具属于哪一类，六把镐都是 pickaxe；镐与剪刀混在一起就交不出唯一的一类。 */
function toolClasses(registry, block) {
  const items = registry.items || {};
  const classes = Object.keys(block.harvestTools || {})
    .map((id) => String((items[id] || {}).name || ''))
    .filter(Boolean)
    .map((name) => {
      const cut = name.lastIndexOf('_');
      return cut < 0 ? name : name.slice(cut + 1);
    });
  if (!classes.length) return [];
  return [...new Set(classes)].filter((one) => classes.every((other) => other === one));
}

/**
 * 方块可能落在哪几个材料组：数据表里直接有的原名，与从采得动的工具推出来的 mineable/<类>。
 * 现代数据用 mineable/pickaxe 这类键，旧版用 rock、wood，两边都靠原名命中。
 */
function materialGroups(registry, block) {
  const materials = registry.materials || {};
  const groups = [];
  for (const part of String(block.material || '').split(';')) {
    if (part && materials[part] && !groups.includes(part)) groups.push(part);
  }
  for (const toolClass of toolClasses(registry, block)) {
    const key = MINEABLE_PREFIX + toolClass;
    if (materials[key] && !groups.includes(key)) groups.push(key);
  }
  return groups;
}

/** 这套工具在这个方块上的基础倍率；对它没有加成是 1。 */
function toolMultiplier(registry, item, block) {
  if (!item) return 1;
  const materials = registry.materials || {};
  for (const group of materialGroups(registry, block)) {
    const speed = Number((materials[group] || {})[item.type]);
    if (speed > 0) return speed;
  }
  return 1;
}

/** 附魔等级：名字是字符串时按包含匹配，是编号时按注册表里的编号对。 */
function enchantLevel(registry, name, enchantments) {
  const descriptor = (registry.enchantmentsByName || {})[name];
  for (const enchant of enchantments) {
    if (!enchant) continue;
    if (typeof enchant.name === 'string') {
      if (enchant.name.includes(name)) return Number(enchant.lvl) || 0;
    } else if (descriptor && enchant.name === descriptor.name) {
      return Number(enchant.lvl) || 0;
    }
  }
  return 0;
}

/** 状态效果的等级，0 级算 1 级；没有这个效果是 0。 */
function effectLevel(registry, name, effects) {
  const descriptor = (registry.effectsByName || {})[name];
  if (!descriptor) return 0;
  const effect = effects[descriptor.id];
  return effect ? Number(effect.amplifier || 0) + 1 : 0;
}

function fatigueMultiplier(level) {
  return FATIGUE_MULTIPLIERS[level] || FATIGUE_FLOOR;
}

/**
 * 挖掉一格的毫秒数；挖不动是 Infinity。
 *
 * @param item      手持物品，可为 null：只用到它的 type 与 enchants
 * @param block     要挖的方块：hardness、material、harvestTools 与 canHarvest(type)
 * @param modifiers {creative, effects, inWater, onGround, enchantments}；enchantments 是装备上全部
 *                  附魔，不填就用物品自带的那些
 */
function digTime(registry, item, block, modifiers) {
  const mods = modifiers || {};
  if (mods.creative) return 0;
  const hardness = Number(block.hardness);
  if (!(hardness > 0)) return Infinity;

  let speed = toolMultiplier(registry, item, block);
  const enchantments = mods.enchantments || (item && item.enchants) || [];
  const efficiency = enchantLevel(registry, 'efficiency', enchantments);
  if (efficiency > 0 && speed > 1) speed += efficiency * efficiency + 1;

  const effects = mods.effects || {};
  const haste = Math.max(effectLevel(registry, 'Haste', effects),
    effectLevel(registry, 'ConduitPower', effects));
  if (haste > 0) speed *= 1 + 0.2 * haste;

  const fatigue = effectLevel(registry, 'MiningFatigue', effects);
  if (fatigue > 0) speed *= fatigueMultiplier(fatigue);

  if (mods.inWater && enchantLevel(registry, 'aqua_affinity', enchantments) === 0) speed /= 5;
  if (mods.onGround === false) speed /= 5;

  const penalty = block.canHarvest(item ? item.type : null) ? HARVEST_PENALTY : MISMATCH_PENALTY;
  const delta = speed / hardness / penalty;
  if (!(delta > 0)) return Infinity;
  if (delta >= 1) return 0;
  return Math.ceil(1 / delta) * TICK_MS;
}

/** 手上与头盔上的附魔：效率与水下速掘都可能挂在头盔上。 */
function equipmentEnchantments(bot, held) {
  const slots = (bot.inventory && bot.inventory.slots) || {};
  const headSlot = typeof bot.getEquipmentDestSlot === 'function'
    ? bot.getEquipmentDestSlot('head') : -1;
  const head = slots[headSlot];
  return [...((held && held.enchants) || []), ...((head && head.enchants) || [])];
}

/** 眼睛所在那一格是不是水，原版 isEyeInFluid。 */
function eyeInWater(bot) {
  if (typeof bot._getBlockAtEyeLevel !== 'function') return false;
  const eye = bot._getBlockAtEyeLevel();
  return Boolean(eye && WATER_BLOCKS.has(String(eye.name)));
}

/** 挖一格要多久。 */
function digTimeFor(bot, block) {
  const entity = bot.entity || {};
  return digTime(bot.registry || {}, bot.heldItem || null, block, {
    creative: (bot.game || {}).gameMode === 'creative',
    effects: entity.effects || {},
    inWater: eyeInWater(bot),
    onGround: entity.onGround !== false,
    enchantments: equipmentEnchantments(bot, bot.heldItem || null),
  });
}

/** 覆盖 bot.digTime；bot.dig 也读它。 */
function applyDigTime(bot) {
  bot.digTime = (block) => digTimeFor(bot, block);
}

module.exports = { applyDigTime, digTime, toolMultiplier, materialGroups };