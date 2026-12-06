'use strict';

/** 查询与轻交互类 op：类内自实现，生命周期在基类。 */

const { requireBot, unknownBlock, pointOf, nameOf, vecOf, findPlayerEntity,
  notFoundResult, loneValue, TREE_BLOCK, treeLike } = require('../util');
const perception = require('../perception');
const recipes = require('../recipes');
const { checkCommand, looksFailed } = require('../commands');
const { waitReplies, pause } = require('../primitives');
const { abortRunning } = require('../running');
const { Op } = require('../../../runtime/op');

// 服务器单行聊天上限，超出的部分会被截掉
const CHAT_LIMIT = 256;
// 切段发送的间隔，太密会被服务器当刷屏
const CHAT_GAP_MS = 300;

/** 按上限把长文本切成几段，优先在句读处断开，切不动就硬切。 */
function splitChat(text) {
  const value = String(text || '');
  if (value.length <= CHAT_LIMIT) return [value];
  const parts = [];
  let rest = value;
  while (rest.length > CHAT_LIMIT) {
    const window = rest.slice(0, CHAT_LIMIT);
    const cut = Math.max(window.lastIndexOf('。'), window.lastIndexOf('！'),
      window.lastIndexOf('？'), window.lastIndexOf('\n'), window.lastIndexOf('，'));
    const at = cut > CHAT_LIMIT / 2 ? cut + 1 : CHAT_LIMIT;
    parts.push(rest.slice(0, at));
    rest = rest.slice(at);
  }
  if (rest) parts.push(rest);
  return parts;
}

class StateOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const bot = this.ctx.bot;
    const held = bot.heldItem || null;
    return { ok: true, data: {
      name: bot.username,
      position: vecOf(bot.entity),
      health: bot.health,
      food: bot.food,
      saturation: typeof bot.foodSaturation === 'number' ? bot.foodSaturation : null,
      // 陆地上没有氧气条，这个字段省掉
      ...(typeof bot.oxygenLevel === 'number' ? { oxygenLevel: bot.oxygenLevel } : {}),
      experience: bot.experience
        ? { level: bot.experience.level || 0, points: bot.experience.points || 0 } : null,
      time: bot.time && typeof bot.time.timeOfDay === 'number'
        ? { timeOfDay: bot.time.timeOfDay, isDay: bot.time.timeOfDay < 13000 } : null,
      inventory: perception.snapshotInventory(bot),
      empty_slots: bot.inventory && typeof bot.inventory.emptySlotCount === 'function'
        ? bot.inventory.emptySlotCount() : null,
      held_item: held ? { name: held.name, count: held.count } : null,
      armor: perception.armorState(bot),
      vehicle: bot.vehicle
        ? { name: bot.vehicle.name || '', position: vecOf(bot.vehicle) }
        : null,
      entities: perception.nearbyEntities(bot),
      players_online: perception.onlinePlayers(bot),
    } };
  }
}

class PlayersOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const names = Object.keys(this.ctx.bot.players || {});
    return { ok: true, data: {
      headline: `在线 ${names.length} 人：${names.join('、')}`,
      count: names.length,
      players: names,
    } };
  }
}

class LookOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    await this.ctx.bot.look(Number(this.args.yaw) || 0, Number(this.args.pitch) || 0, true);
    return { ok: true, data: { headline: '已转向' } };
  }
}

/** 转头看向玩家或生物的头部，或某个坐标点；有人说话后看他就用它。 */
class LookAtOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const bot = this.ctx.bot;
    const args = this.args || {};
    // 只传一个非数字值时按位置绑定会落到 x 上，那里装的是玩家名
    const lone = loneValue(args);
    const wanted = String(lone !== undefined && !Number.isFinite(Number(lone))
      ? lone : (args.name || '')).trim();
    if (wanted) {
      const lower = wanted.toLowerCase();
      const target = findPlayerEntity(bot, wanted)
        || Object.values(bot.entities).find(
          (entity) => entity !== bot.entity && String(entity.name || '').toLowerCase() === lower,
        );
      if (!target || !target.position) {
        return { ok: false, code: 'no_target', reason: `附近找不到 ${wanted}` };
      }
      await bot.lookAt(target.position.offset(0, target.height || 1.6, 0), true);
      return { ok: true, data: { headline: `转头看向 ${wanted}` } };
    }
    const missed = notFoundResult(args);
    if (missed) return missed;
    const point = pointOf(args);
    await bot.lookAt(point, true);
    return { ok: true, data: { headline: '转头看向指定坐标' } };
  }
}

class ScoreboardOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const bot = this.ctx.bot;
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
}

class ReadSignOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const missed = notFoundResult(this.args);
    if (missed) return missed;
    const position = pointOf(this.args);
    const block = this.ctx.bot.blockAt(position);
    if (!block) return { ok: false, code: 'no_block', reason: '该坐标没有方块' };
    if (!block.name || !block.name.includes('sign')) {
      return { ok: false, code: 'not_sign', reason: `这里是 ${block.name}` };
    }
    const sign = this.ctx.bot.blockAt(position, false);
    const text = sign && sign.signText
      ? sign.signText.map((line) => (line ? line.toString() : '')).filter(Boolean)
      : [];
    return { ok: true, data: {
      headline: text.length ? `牌上写着：${text.join(' / ')}` : '牌上是空的',
      position: vecOf(block),
      lines: text,
    } };
  }
}

/** 一个或多个名字：数组、逗号或空白分隔的字符串都收。 */
function nameList(value) {
  if (Array.isArray(value)) return value.map((item) => String(item).trim()).filter(Boolean);
  return String(value || '').split(/[,，\s]+/).filter(Boolean);
}

/** 一次查多处同种方块：按距离升序给出前 count 个坐标。 */
class FindBlocksOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const bot = this.ctx.bot;
    const names = nameList(this.args.block);
    if (!names.length) {
      return { ok: false, code: 'bad_args', reason: 'find_blocks 缺少方块名' };
    }
    // 未知的名字跳过，剩下能查的照常查；全不认识才报错
    const known = [];
    const skipped = [];
    for (const name of names) {
      if (unknownBlock(bot, name)) skipped.push(name);
      else known.push(name);
    }
    if (!known.length) {
      return { ok: false, code: 'unknown_block',
        reason: `${skipped.join('、')} 都不是方块名` };
    }
    const distance = Number(this.args.maxDistance || 32);
    const count = Math.min(32, Math.max(1, Number(this.args.count) || 5));
    const label = known.join('、');
    const skipNote = skipped.length ? `，跳过了不认识的 ${skipped.join('、')}` : '';
    // 多取几倍候选：建筑也用同名木头，先把没有树叶与树干的滤掉
    const positions = bot.findBlocks({
      matching: (candidate) => candidate && known.includes(candidate.name),
      maxDistance: distance,
      count: Math.max(count * 4, 16),
    }) || [];
    const rows = positions
      .map((position) => bot.blockAt(position))
      .filter((block) => block && (!TREE_BLOCK.test(block.name) || treeLike(bot, block)))
      .map((block) => ({
        name: block.name,
        position: vecOf(block),
        distance: Math.round(bot.entity.position.distanceTo(block.position) * 10) / 10,
      }))
      .sort((left, right) => left.distance - right.distance)
      .slice(0, count);
    if (!rows.length) {
      return { ok: true, data: {
        headline: `${distance} 格内没找到 ${label}${skipNote}`,
        found: false,
        item: label,
        position: null,
        count: 0,
        positions: [],
        skipped,
      } };
    }
    return { ok: true, data: {
      headline: `${distance} 格内找到 ${rows.length} 处 ${label}${skipNote}`,
      found: true,
      item: rows[0].name,
      position: rows[0].position,
      count: rows.length,
      positions: rows,
      skipped,
    } };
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

class ChatOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const text = String(this.args.text || '');
    if (!text.trim()) {
      return { ok: false, code: 'empty_text', reason: '聊天内容为空' };
    }
    // 服务器单行上限 256 字符，超了会被截断；按句读切段发，别丢后半句
    const chunks = splitChat(text);
    for (const chunk of chunks) {
      this.ctx.bot.chat(chunk);
      if (chunks.length > 1) await pause(CHAT_GAP_MS);
    }
    return { ok: true, data: {
      headline: chunks.length > 1
        ? `已发送 ${chunks.length} 段：${text.slice(0, 40)}${text.length > 40 ? '…' : ''}`
        : `已发送：${text}`,
      text,
      parts: chunks.length,
    } };
  }
}

class CommandOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    if (!this.ctx.settings || !this.ctx.settings.allow_commands) {
      return { ok: false, code: 'commands_disabled',
        reason: '指令被禁用，配置里 allow_commands 未开启' };
    }
    const checked = checkCommand(this.args.text);
    if (!checked.ok) {
      return { ok: false, code: 'command_rejected', reason: checked.reason };
    }
    this.ctx.bot.chat(checked.text);
    this.ctx.noteReply(`执行 ${checked.text}`);
    const replies = await waitReplies(this.ctx.bot, 1500);
    for (const line of replies) this.ctx.noteReply(line);
    // 一条指令常连回几行，任何一行像失败就按失败算
    const bad = replies.find((line) => looksFailed(line));
    if (bad) throw new Error(`服务器回：${bad}`);
    const reply = replies.length ? replies[replies.length - 1] : '';
    return { ok: true, data: {
      headline: reply ? `/${checked.verb}：${reply.slice(0, 80)}` : `已执行 /${checked.verb}（服务器没回话）`,
      command: checked.text,
      reply,
      replies,
    } };
  }
}

class CancelOp extends Op {
  async execute() {
  
    const stopped = abortRunning(this.ctx, '取消');
    return { ok: true, data: {
      headline: stopped ? '已取消正在跑的脚本' : '当前没有动作可取消' } };
  }
}

/** 环境快照：八块结构化读数，供 Python 拼当前环境章节。 */
class EnvSnapshotOp extends Op {
  async execute() {
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const { envSnapshot } = require('../snapshot');
    const mode = ['lite', 'standard', 'full'].includes(String(this.args.mode))
      ? String(this.args.mode) : 'standard';
    return { ok: true, data: envSnapshot(this.ctx.bot, this.ctx, mode) };
  }
}

module.exports = { StateOp, PlayersOp, LookOp, LookAtOp, ScoreboardOp, ReadSignOp, FindBlocksOp, RecipeOp, ChatOp, CommandOp, CancelOp, EnvSnapshotOp };
