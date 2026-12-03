'use strict';

/** 脚本沙箱子进程：只跑模型写的代码，op 调用经 IPC 交回桥进程执行。 */

const vm = require('node:vm');

const MAX_LOGS = 200;
const MAX_SLEEP_MS = 30000;
// 同步段的上限：死循环在这里被 vm 掐断，异步等待不受它约束
const SYNC_TIMEOUT_MS = 10000;

let cancelled = false;
const pending = new Map();
let nextId = 1;

/** 沙箱侧异常：错误分类与日志随错误一起回桥进程，行号由那边从栈里取。 */
class ScriptError extends Error {
  constructor(message, kind, logs) {
    super(message);
    this.name = 'ScriptError';
    this.kind = kind || 'script_runtime';
    this.logs = logs || [];
  }
}

/** 脚本返回值压成一行可读文本；循环引用退化成字符串。 */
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

/** 按 keys 顺序绑定位置参数，键名末尾的 `?` 是可选标记。 */
function bindArgs(values, keys) {
  const list = keys || [];
  if (!list.length) return {};
  const out = {};
  for (let index = 0; index < list.length; index += 1) {
    const value = values[index];
    if (value === undefined) break;
    out[list[index].replace(/\?$/, '')] = value;
  }
  return out;
}

/** 调用参数归一：对象原样返回，数组与单值按位置绑定。 */
function argsOf(args, keys) {
  if (args === undefined || args === null) return {};
  if (Array.isArray(args)) return bindArgs(args, keys);
  if (typeof args === 'object') return args;
  return bindArgs([args], keys);
}

function reply(message) {
  process.send(message, () => process.exit(0));
}

function rejectPending(error) {
  for (const slot of pending.values()) slot({ cancelled: true, error });
  pending.clear();
}

function scriptCancelled() {
  return new ScriptError('已取消', 'script_cancelled', []);
}

function callOp(name, args) {
  const id = nextId;
  nextId += 1;
  return new Promise((resolve) => {
    pending.set(id, (message) => {
      pending.delete(id);
      if (message.cancelled) {
        resolve({ cancelled: true });
        return;
      }
      resolve(message);
    });
    process.send({ t: 'op', id, name, args });
  });
}

function makeBot(ops) {
  const bot = {};
  for (const op of ops) {
    bot[op.name] = async (...values) => {
      if (cancelled) throw scriptCancelled();
      const args = values.length === 1 ? argsOf(values[0], op.keys) : bindArgs(values, op.keys);
      const raw = await callOp(op.name, args);
      if (raw.cancelled) throw scriptCancelled();
      if (raw.ok === false) {
        throw new ScriptError(`${op.name}: ${raw.reason || raw.code || '失败'}`, 'op_failed');
      }
      return raw.data !== undefined ? raw.data : raw;
    };
  }
  return bot;
}

function sleep(ms) {
  const span = Math.min(MAX_SLEEP_MS, Math.max(0, Number(ms) || 0));
  const stepMs = Math.max(1, Math.min(50, span));
  return new Promise((resolve, reject) => {
    const started = Date.now();
    const timer = setInterval(() => {
      if (cancelled) {
        clearInterval(timer);
        reject(scriptCancelled());
        return;
      }
      if (Date.now() - started >= span) {
        clearInterval(timer);
        resolve();
      }
    }, stepMs);
  });
}

async function main() {
  const init = await new Promise((resolve) => process.once('message', resolve));
  const code = String(init.code || '');
  const logs = [];

  process.on('message', (message) => {
    if (!message || typeof message !== 'object') return;
    if (message.t === 'cancel') {
      cancelled = true;
      rejectPending(scriptCancelled());
      return;
    }
    if (message.t === 'opResult') {
      const slot = pending.get(message.id);
      if (slot) slot(message);
    }
  });

  const sandbox = {
    bot: makeBot(init.ops || []),
    log: (...items) => {
      logs.push(items.map((item) => (typeof item === 'string' ? item : summarize(item)))
        .join(' '));
      if (logs.length > MAX_LOGS) logs.shift();
    },
    sleep,
  };

  try {
    const context = vm.createContext(sandbox, { codeGeneration: { strings: false, wasm: false } });
    const value = await vm.runInContext(`(async () => {\n${code}\n})()`, context,
                                        { filename: 'user-script.js', timeout: SYNC_TIMEOUT_MS });
    if (cancelled) throw scriptCancelled();
    reply({
      t: 'done',
      summary: summarize(value),
      hasValue: value !== undefined,
      value: safeValue(value),
      logs,
    });
  } catch (error) {
    const shown = error instanceof ScriptError ? error : null;
    reply({
      t: 'error',
      name: (error && error.name) || 'Error',
      message: String((error && error.message) || error),
      stack: String((error && error.stack) || ''),
      kind: shown ? shown.kind : '',
      logs: shown && shown.logs && shown.logs.length ? shown.logs : logs,
    });
  }
}

/** 返回值要经 IPC 传回，能转 JSON 就传原值，转不了只传文本。 */
function safeValue(value) {
  try {
    JSON.stringify(value);
    return value === undefined ? null : value;
  } catch (error) {
    return summarize(value);
  }
}

main();