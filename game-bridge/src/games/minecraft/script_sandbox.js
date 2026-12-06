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

// 坐标键：x/y/z 与 x1..z2
const COORD_KEY = /^[xyz]\d?$/;

/** 值能当坐标点用时返回点；{position:{x,y,z}} 与整个 op 结果都收。 */
function pointValue(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const point = value.position && typeof value.position === 'object' ? value.position : value;
  if (!Number.isFinite(Number(point.x)) || !Number.isFinite(Number(point.y))
      || !Number.isFinite(Number(point.z))) return null;
  return point;
}

/** 按 keys 顺序绑定位置参数，键名末尾的 `?` 是可选标记；多出来的值挂在 __extra 上报。 */
function bindArgs(values, keys) {
  const list = keys || [];
  const out = {};
  // 首参是点时绑到 position，其余值继续按剩余键绑定
  const point = pointValue(values[0]);
  if (point && list.includes('position')
      && COORD_KEY.test(list[0].replace(/\?$/, ''))) {
    out.position = point;
    const rest = list.filter((key) => key !== 'position'
      && !COORD_KEY.test(key.replace(/\?$/, '')));
    for (let index = 1; index < values.length; index += 1) {
      const key = rest[index - 1];
      if (key === undefined) {
        out.__extra = values.slice(index);
        break;
      }
      out[key.replace(/\?$/, '')] = values[index];
    }
    return out;
  }
  for (let index = 0; index < list.length; index += 1) {
    const value = values[index];
    if (value === undefined) break;
    out[list[index].replace(/\?$/, '')] = value;
  }
  if (values.length > list.length) out.__extra = values.slice(list.length);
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

/** 未登记的 op 名给一个空实现：这一步跳过并记一行日志，脚本继续往下跑。 */
function skippedOp(name, log, skipped) {
  return async () => {
    skipped.push(name);
    log(`没有 ${name} 这个 op，已跳过`);
    return undefined;
  };
}

/** `__extra` 是位置传参多出来的值，没有对应参数名，直接报错。 */
function checkExtra(name, args, keys) {
  if (!args || !Array.isArray(args.__extra) || !args.__extra.length) return args;
  const extra = args.__extra.map((item) => summarize(item)).join('、');
  delete args.__extra;
  const accepts = (keys || []).map((key) => key.replace(/\?$/, '')).join('、') || '无参数';
  throw new ScriptError(`${name} 只收 ${accepts}，多给了 ${extra}`, 'bad_args');
}

/** `blocked` 是存在但脚本调不到的 op，它们保持 undefined；其余未登记的名字都跳过。 */
function makeBot(ops, blocked, log, skipped) {
  const bot = {};
  for (const op of ops) {
    bot[op.name] = async (...values) => {
      if (cancelled) throw scriptCancelled();
      const bound = values.length === 1 ? argsOf(values[0], op.keys) : bindArgs(values, op.keys);
      const args = checkExtra(op.name, bound, op.keys);
      const raw = await callOp(op.name, args);
      if (raw.cancelled) throw scriptCancelled();
      if (raw.ok === false) {
        throw new ScriptError(`${op.name}: ${raw.reason || raw.code || '失败'}`, 'op_failed');
      }
      return raw.data !== undefined ? raw.data : raw;
    };
  }
  const reserved = new Set(blocked || []);
  // 这几个名字留给运行时：bot 被当成 thenable 会反复调用 then
  for (const name of ['then', 'toJSON', 'inspect', 'constructor']) reserved.add(name);
  return new Proxy(bot, {
    get(target, name) {
      if (typeof name !== 'string' || name in target) return target[name];
      if (reserved.has(name)) return undefined;
      return skippedOp(name, log, skipped);
    },
  });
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

  const writeLog = (...items) => {
    logs.push(items.map((item) => (typeof item === 'string' ? item : summarize(item)))
      .join(' '));
    if (logs.length > MAX_LOGS) logs.shift();
  };

  const skipped = [];
  const sandbox = {
    bot: makeBot(init.ops || [], init.blocked || [], writeLog, skipped),
    log: writeLog,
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
      skipped,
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
      skipped,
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