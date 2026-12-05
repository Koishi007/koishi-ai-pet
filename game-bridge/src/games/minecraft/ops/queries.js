'use strict';

/** 查询与轻交互类 op：类内自实现，生命周期在基类。 */

const Vec3 = require('vec3');
const { requireBot, unknownBlock, pointOf, nameOf, vecOf, findPlayerEntity } = require('../util');
const perception = require('../perception');
const { surveyOf } = perception;
const { checkCommand, looksFailed } = require('../commands');
const { waitReplies } = require('../primitives');
const { abortRunning } = require('../running');
const { Op } = require('../../../runtime/op');

class StateOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const bot = this.ctx.bot;
    const equipment = (bot.entity && bot.entity.equipment) || {};
    const held = bot.heldItem || null;
    return { ok: true, data: {
      name: bot.username,
      position: vecOf(bot.entity),
      health: bot.health,
      food: bot.food,
      saturation: typeof bot.foodSaturation === 'number' ? bot.foodSaturation : null,
      oxygenLevel: typeof bot.oxygenLevel === 'number' ? bot.oxygenLevel : null,
      experience: bot.experience
        ? { level: bot.experience.level || 0, points: bot.experience.points || 0 } : null,
      time: bot.time && typeof bot.time.timeOfDay === 'number'
        ? { timeOfDay: bot.time.timeOfDay, isDay: bot.time.timeOfDay < 13000 } : null,
      inventory: perception.snapshotInventory(bot),
      empty_slots: bot.inventory && typeof bot.inventory.emptySlotCount === 'function'
        ? bot.inventory.emptySlotCount() : null,
      held_item: held ? { name: held.name, count: held.count } : null,
      armor: {
        head: equipment[1] ? equipment[1].name : null,
        torso: equipment[2] ? equipment[2].name : null,
        legs: equipment[3] ? equipment[3].name : null,
        feet: equipment[4] ? equipment[4].name : null,
      },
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
/** 位置参数按 args 顺序绑成 name/x/y；三个数字落在 name、x、y 上时还原成坐标。 */
function shiftedPoint(args) {
  const numeric = (value) => typeof value === 'number'
    || /^-?\d+(\.\d+)?$/.test(String(value === undefined ? '' : value));
  if (!numeric(args.name) || !numeric(args.x) || !numeric(args.y) || args.z !== undefined) {
    return null;
  }
  return new Vec3(Number(args.name), Number(args.x), Number(args.y));
}

class LookAtOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const bot = this.ctx.bot;
    const wanted = String(this.args.name || '').trim();
    // 位置参数按 args 顺序绑成 name/x/y；三个数字就是坐标
    const shifted = shiftedPoint(this.args);
    if (shifted) {
      await bot.lookAt(shifted.offset(0, 1.6, 0), true);
      return { ok: true, data: { headline: '转头看向指定坐标' } };
    }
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
    const point = pointOf(this.args);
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

class FindBlockOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const bad = unknownBlock(this.ctx.bot, nameOf(this.args));
    if (bad) return { ok: false, code: 'unknown_block', reason: bad };
    const distance = Number(this.args.maxDistance || 32);
    const block = this.ctx.bot.findBlock({
      matching: (candidate) => candidate && candidate.name === nameOf(this.args),
      maxDistance: distance,
    });
    if (!block) {
      return { ok: true, data: {
        headline: `${distance} 格内没找到 ${nameOf(this.args)}`,
        found: false,
        item: nameOf(this.args),
        position: null,
      } };
    }
    return { ok: true, data: {
      headline: `最近的 ${nameOf(this.args)} 在 ${vecOf(block).x}, `
        + `${Math.round(block.position.y)}, ${Math.round(block.position.z)}`,
      found: true,
      item: block.name,
      position: vecOf(block),
    } };
  }
}

class SurveyOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const shape = surveyOf(this.ctx.bot, Number(this.args.radius || 48), Number(this.args.step || 4));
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
}

class ChatOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    this.ctx.bot.chat(String(this.args.text || ''));
    return { ok: true, data: { headline: `已发送：${this.args.text}` } };
  }
}

class CommandOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    if (!this.ctx.settings || !this.ctx.settings.allow_commands) {
      return { ok: false, code: 'commands_disabled',
        reason: '指令被禁用：配置里把 allow_commands 打开才允许执行' };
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

module.exports = { StateOp, PlayersOp, LookOp, LookAtOp, ScoreboardOp, ReadSignOp, FindBlockOp, SurveyOp, ChatOp, CommandOp, CancelOp, EnvSnapshotOp };
