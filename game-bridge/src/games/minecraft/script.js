'use strict';

/** 脚本执行：模型写一段 JS，在沙箱里按序调用 op，拿返回值继续算。 */

const vm = require('node:vm');

// 整段脚本的执行上限；由 Op 基类按 script 的 timeout 参数执行
const DEFAULT_TIMEOUT_MS = 120000;
const MAX_TIMEOUT_MS = 300000;
// 日志最多留这么多行，超出丢最早的
const MAX_LOGS = 200;
// sleep 单次上限，防止脚本里写 sleep(1e9) 卡死
const MAX_SLEEP_MS = 30000;

/** 把脚本返回值压成一行可读文本：对象走 JSON，循环引用退化成字符串。 */
function summarize(value) {
  if (value === undefined) return '没有返回值';
  if (value === null) return 'null';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  try {
    const text = JSON.stringify(value);
    return text === undefined ? String(value) : text;
  } catch (error) {
    return String(value);
  }
}

/**
 * 跑一段脚本。
 * `callOp(name, args, task)` 由调用方提供，负责把 op 名字映射到实际执行。
 * 超时与取消由 Op 基类负责，这里只在每次调用前后核对取消标记。
 */
async function run(ctx, args, current, callOp) {
  const code = String((args && args.code) || '').trim();
  if (!code) throw new Error('code 为空');

  const logs = [];
  const bot = {};
  for (const name of Object.keys(require('./ops').OPS)) {
    if (name === 'script') continue;
    // 每个 op 包一层：ok:false 转成异常，data 直接返回，脚本里 await 就能拿到结果
    bot[name] = async (payload) => {
      if (current.cancelled) throw new Error('已取消');
      const raw = await callOp(name, payload || {}, current);
      if (raw && raw.ok === false) {
        throw new Error(`${name}: ${raw.reason || raw.code || '失败'}`);
      }
      return raw && raw.data !== undefined ? raw.data : raw;
    };
  }

  const sandbox = {
    bot,
    log: (...items) => {
      logs.push(items.map((item) => (typeof item === 'string' ? item : summarize(item)))
        .join(' '));
      if (logs.length > MAX_LOGS) logs.shift();
    },
    sleep: (ms) => new Promise((resolve) => {
      const span = Math.min(MAX_SLEEP_MS, Math.max(0, Number(ms) || 0));
      const timer = setTimeout(resolve, span);
      if (timer.unref) timer.unref();
    }),
  };

  const value = await vm.runInNewContext(`(async () => {\n${code}\n})()`, sandbox,
                                         { filename: 'script.js' });
  if (current.cancelled) throw new Error('已取消');

  const body = logs.slice(-20).join('\n');
  return {
    ok: true,
    data: {
      headline: summarize(value),
      result: value,
      logs: logs.slice(-20),
      lines: logs.length,
    },
    body,
  };
}

module.exports = { run, summarize, DEFAULT_TIMEOUT_MS, MAX_TIMEOUT_MS };