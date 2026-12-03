'use strict';

/** 查询与轻交互类 op：类内自实现，生命周期在基类。 */

const Vec3 = require('vec3');
const { requireBot, unknownBlock, pointOf, nameOf, vecOf, findPlayerEntity } = require('../util');
const perception = require('../perception');
const { surveyOf } = perception;
const { checkCommand, looksFailed } = require('../commands');
const { waitReplies } = require('../primitives');
const { Op } = require('../../../runtime/op');

class StateOp extends Op {
  async execute() {
  
    const missing = requireBot(this.ctx);
    if (missing) return missing;
    const result = perception.observe(this.ctx);
    const tasks = this.ctx.tasks.snapshot();
    result.data.task = tasks.op ? { op: tasks.op, state: tasks.state, queued: tasks.queued } : null;
    result.data.event_pending = tasks.queued > 0;
    return result;
  }
}

class TaskOp extends Op {
  async execute() {
  
    const snap = this.ctx.tasks.snapshot();
    return { ok: true, data: {
      headline: snap.op ? `${snap.op} ${snap.state}` : '当前没有进行中的动作',
      task: snap.op ? { op: snap.op, state: snap.state } : null,
      queued: snap.queued,
    } };
  }
}

const sleep = (ms) => new Promise((resolve) => {
  const timer = setTimeout(resolve, ms);
  if (timer.unref) timer.unref();
});

// 查结果时最多陪脚本等这么久，超时就返回当前进度
const RESULT_WAIT_MS = 30000;

class ScriptResultOp extends Op {
  async execute() {
    const script = this.ctx.script || null;
    if (!script) {
      return { ok: true, data: { headline: '还没有提交过脚本', script: null, steps: [] } };
    }
    if (script.status === 'running' || script.status === 'queued') {
      await Promise.race([script.done, sleep(RESULT_WAIT_MS)]);
    }
    const queued = this.ctx.tasks.snapshot().queued;
    if (script.status === 'queued') {
      return { ok: true, data: {
        headline: '脚本还在排队，尚未开始',
        script: { state: 'queued', elapsed_ms: 0, steps: 0, calls: 0 },
        steps: [], queued,
      } };
    }
    const steps = script.steps.map((step) => step.describe());
    const calls = script.calls || steps.length;
    const seconds = Math.round((script.elapsedMs || 0) / 100) / 10;
    const total = calls > steps.length ? `共调用 ${calls} 次、${steps.length} 类` : `已调用 ${calls} 个 op`;
    const last = steps.length ? `；最近一步 ${steps[steps.length - 1]}` : '';
    const rest = queued ? `，另有 ${queued} 个排队` : '';
    const done = script.status === 'done';
    let state;
    if (script.status === 'running') {
      state = `仍在执行，已跑 ${seconds} 秒`;
    } else if (done) {
      state = `已完成，用时 ${seconds} 秒：${script.headline || '没有返回值'}`;
    } else if (script.status === 'cancelled') {
      state = `已取消，用时 ${seconds} 秒`;
    } else {
      state = `失败，用时 ${seconds} 秒`;
    }
    const data = {
      headline: `脚本${state}，${total}${last}${rest}`,
      script: { state: script.status, elapsed_ms: script.elapsedMs, steps: steps.length, calls },
      steps,
      queued,
    };
    if (done) {
      data.result = (script.data || {}).result;
      data.logs = (script.data || {}).logs || [];
    }
    return { ok: true, data, body: done ? script.body : (script.failureText || '') };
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
    const wanted = String(this.args.name || '').trim();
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
  
    const { current, dropped } = this.ctx.tasks.abort('取消');
    const total = (current ? 1 : 0) + dropped;
    return { ok: true, data: {
      headline: total ? `已取消 ${total} 个动作` : '当前没有动作可取消' } };
  }
}

module.exports = { StateOp, TaskOp, ScriptResultOp, PlayersOp, LookOp, LookAtOp, ScoreboardOp, ReadSignOp, FindBlockOp, SurveyOp, ChatOp, CommandOp, CancelOp };
