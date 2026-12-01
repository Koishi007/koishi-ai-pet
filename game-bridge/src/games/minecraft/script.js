'use strict';

/** 脚本执行：模型写一段 JS，在沙箱里按序调用 op，拿返回值继续算。 */

const vm = require('node:vm');

const { argsOf, bindArgs } = require('./util');

// 整段脚本的执行上限；由 Op 基类按 script 的 timeout 参数执行
const DEFAULT_TIMEOUT_MS = 120000;
const MAX_TIMEOUT_MS = 300000;
// 日志最多留这么多行，超出丢最早的
const MAX_LOGS = 200;
// sleep 单次上限，防止脚本里写 sleep(1e9) 卡死
const MAX_SLEEP_MS = 30000;
// 沙箱把代码包进 async 函数，栈里的行号减去这一层才是脚本里的行
const WRAPPER_LINE = 1;
// 失败回执带上最后这么多行日志
const TAIL_LOGS = 5;
// 栈里的文件名要能与本模块的 script.js 区分，否则取到本模块的行号
const SANDBOX_FILE = 'user-script.js';

/** 脚本异常：分类、出错行、出错那行原文与失败前的日志。 */
class ScriptError extends Error {
  constructor(message, kind, extra) {
    super(message);
    this.name = 'ScriptError';
    this.kind = kind || 'script_runtime';
    const more = extra || {};
    this.line = more.line || 0;
    this.sourceText = more.sourceText || '';
    this.logs = more.logs || [];
  }
}

/** 从栈里取脚本行号与那一行原文；栈里没有沙箱帧时返回空对象。 */
function locate(error, code) {
  const stack = String((error && error.stack) || '');
  const match = stack.match(new RegExp(`${SANDBOX_FILE.replace('.', '\\.')}:(\\d+)`));
  if (!match) return {};
  const line = Number(match[1]) - WRAPPER_LINE;
  if (!Number.isFinite(line) || line < 1) return {};
  const rows = code.split('\n');
  const sourceText = rows[line - 1] !== undefined ? rows[line - 1].trim() : '';
  return { line, sourceText };
}

/** 把任意异常收成 ScriptError：取消优先，语法与运行时按 error.name 归类。 */
function diagnose(error, code, logs, current) {
  const tail = logs.slice(-TAIL_LOGS);
  if (current && current.cancelled) {
    return new ScriptError('已取消', 'script_cancelled', { logs: tail });
  }
  if (error instanceof ScriptError) {
    return new ScriptError(error.message, error.kind,
                           { ...locate(error, code), logs: tail.length ? tail : error.logs });
  }
  // 沙箱里的错误来自另一个 realm，instanceof 判不出类型
  const kind = error && error.name === 'SyntaxError' ? 'script_syntax' : 'script_runtime';
  return new ScriptError(String((error && error.message) || error), kind,
                         { ...locate(error, code), logs: tail });
}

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
  if (!code) throw new ScriptError('code 为空', 'script_invalid');

  const logs = [];
  const bot = {};
  for (const name of Object.keys(require('./ops').OPS)) {
    if (name === 'script') continue;
    const keys = Object.keys(require('./ops').OPS[name].args || {});
    // 每个 op 包一层：接受对象、数组与 (x, y, z) 这类位置参数；
    // ok:false 转成异常，data 直接返回，脚本里 await 就能拿到结果
    bot[name] = async (...values) => {
      if (current.cancelled) throw new ScriptError('已取消', 'script_cancelled');
      const args = values.length === 1 ? argsOf(values[0], keys) : bindArgs(values, keys);
      const raw = await callOp(name, args, current);
      if (raw && raw.ok === false) {
        throw new ScriptError(`${name}: ${raw.reason || raw.code || '失败'}`, 'op_failed');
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

  try {
    const value = await vm.runInNewContext(`(async () => {\n${code}\n})()`, sandbox,
                                           { filename: SANDBOX_FILE });
    if (current.cancelled) throw new ScriptError('已取消', 'script_cancelled');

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
  } catch (error) {
    throw diagnose(error, code, logs, current);
  }
}

module.exports = {
  run, summarize, ScriptError, DEFAULT_TIMEOUT_MS, MAX_TIMEOUT_MS,
};
