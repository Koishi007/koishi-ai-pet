'use strict';

/** 桩实现：不连任何游戏，只为联调协议、节流与工具注册。 */

const name = 'stub';

const OPS = [
  {
    name: 'state', async: false, timeout: 5, args: {},
    desc: '状态快照：桩实现固定返回一个计数值',
  },
  {
    name: 'goto', async: true, timeout: 10,
    args: { x: 'number', y: 'number', z: 'number' },
    desc: '寻路到坐标，受理即返回，完成推 task_done',
  },
  {
    name: 'echo', async: false, timeout: 5,
    args: { text: 'string' },
    desc: '原样返回一段文本，用于验证参数透传',
  },
];

let emit = () => {};
let counter = 0;
let currentTask = null;

module.exports = {
  name,

  ops() {
    return OPS;
  },

  catalog() {
    return OPS;
  },

  connect(settings, emitFn, onReady) {
    emit = emitFn || (() => {});
    counter = 0;
    currentTask = null;
    // 桩实现没有真实连接，握手后立即可用
    if (typeof onReady === 'function') onReady();
  },

  disconnect() {
    emit = () => {};
    currentTask = null;
  },

  async call(op, args, options) {
    const toolCallId = (options || {}).toolCallId || '';
    if (op === 'state') {
      counter += 1;
      return {
        ok: true,
        data: {
          headline: `桩状态第 ${counter} 次读取`,
          body: '桩实现没有真实世界，只回报调用次数。',
          counter,
          task: currentTask,
        },
      };
    }
    if (op === 'echo') {
      return { ok: true, data: { headline: `回声：${args.text}`, text: args.text } };
    }
    if (op === 'goto') {
      if (currentTask) {
        return { ok: false, code: 'busy', reason: `正在执行 ${currentTask.op}` };
      }
      currentTask = { op: 'goto', state: 'running', args };
      const finished = currentTask;
      setTimeout(() => {
        finished.state = 'done';
        currentTask = null;
        emit('task_done', {
          headline: '已到达目标点',
          kind: 'goto',
          tool_call_id: toolCallId,
          ok: true,
          __delivery: { cls: 'immediate' },
        });
      }, 50).unref();
      return { ok: true, data: { headline: '已受理寻路', task: currentTask } };
    }
    return { ok: false, code: 'unknown_op', reason: op };
  },
};
