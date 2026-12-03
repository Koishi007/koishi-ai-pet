'use strict';

/** 脚本执行：模型写一段 JS，在沙箱里按序调用 op，拿返回值继续算。 */

const { fork } = require('node:child_process');
const path = require('node:path');

// 整段脚本的执行上限；由 Op 基类按 script 的 timeout 参数执行
const DEFAULT_TIMEOUT_MS = 120000;
const MAX_TIMEOUT_MS = 300000;
// 沙箱把代码包进 async 函数，栈里的行号减去这一层才是脚本里的行
const WRAPPER_LINE = 1;
// 栈里的文件名要能与本模块的 script.js 区分，否则取到本模块的行号
const SANDBOX_FILE = 'user-script.js';
// 脚本跑在独立进程里：宿主对象不进沙箱，进程按 Node 权限模型禁止读写文件
const SANDBOX_RUNNER = path.join(__dirname, 'script_sandbox.js');
// 取消检查的间隔
const CANCEL_POLL_MS = 50;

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

/** 把任意异常收成 ScriptError：取消优先；子进程带回的 kind 与日志直接用。 */
function diagnose(error, code, logs, current) {
  if (current && current.cancelled) {
    return new ScriptError('已取消', 'script_cancelled', { logs });
  }
  const kind = (error && error.kind)
    || (error && error.name === 'SyntaxError' ? 'script_syntax' : 'script_runtime');
  const message = String((error && error.message) || error);
  const tail = logs.length ? logs : ((error && error.logs) || []);
  return new ScriptError(message, kind, { ...locate(error, code), logs: tail });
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

/** 子进程的启动参数：Node 支持权限模型时禁止读写文件，只放行脚本本体。 */
function sandboxExecArgv() {
  if (!process.allowedNodeEnvironmentFlags.has('--permission')) return [];
  return ['--permission', `--allow-fs-read=${SANDBOX_RUNNER}`];
}

/** 脚本可调用的 op 清单：名字与参数键序，子进程据此绑定位置参数。 */
function scriptOps() {
  const { OPS } = require('./ops');
  return Object.keys(OPS)
    .filter((name) => OPS[name].scriptable !== false)
    .map((name) => ({ name, keys: Object.keys(OPS[name].args || {}) }));
}

/**
 * 跑一段脚本。
 * `callOp(name, args, task)` 由调用方提供，负责把 op 名字映射到实际执行。
 * 超时与取消由 Op 基类负责，这里负责把取消转成子进程的取消消息。
 */
async function run(ctx, args, current, callOp) {
  const code = String((args && args.code) || '').trim();
  if (!code) throw new ScriptError('code 为空', 'script_invalid');
  const ops = scriptOps();

  const child = fork(SANDBOX_RUNNER, [], {
    execArgv: sandboxExecArgv(),
    stdio: ['ignore', 'ignore', 'pipe', 'ipc'],
  });
  let settled = false;
  const watcher = setInterval(() => {
    if (current && current.cancelled) child.send({ t: 'cancel' });
  }, CANCEL_POLL_MS);
  const stop = () => {
    settled = true;
    clearInterval(watcher);
    if (!child.killed) child.kill();
  };

  const outcome = await new Promise((resolve, reject) => {
    const fail = (error) => {
      if (settled) return;
      stop();
      reject(error);
    };
    child.on('error', fail);
    child.on('exit', () => fail(new ScriptError('沙箱进程退出', 'script_runtime')));
    child.on('message', (message) => {
      if (!message || typeof message !== 'object') return;
      if (message.t === 'op') {
        dispatch(message);
        return;
      }
      if (message.t === 'done') {
        if (settled) return;
        stop();
        resolve(message);
        return;
      }
      if (message.t === 'error') {
        if (settled) return;
        stop();
        reject(diagnose(message, code, Array.isArray(message.logs) ? message.logs : [],
                        current));
      }
    });

    async function dispatch(message) {
      if (current && current.cancelled) {
        child.send({ t: 'opResult', id: message.id, cancelled: true });
        return;
      }
      let reply;
      try {
        const raw = await callOp(message.name, message.args || {}, current);
        const ok = !(raw && raw.ok === false);
        reply = { t: 'opResult', id: message.id, ok,
                  code: raw && raw.code, reason: raw && raw.reason,
                  data: ok ? (raw && raw.data !== undefined ? raw.data : raw) : undefined };
      } catch (error) {
        reply = { t: 'opResult', id: message.id, ok: false, code: 'script_runtime',
                  reason: String((error && error.message) || error) };
      }
      if (!settled) child.send(reply);
    }

    child.send({ t: 'start', code, ops });
  });

  const body = outcome.logs.slice(-20).join('\n');
  return {
    ok: true,
    data: {
      headline: outcome.summary,
      result: outcome.hasValue ? outcome.value : undefined,
      logs: outcome.logs.slice(-20),
      lines: outcome.logs.length,
    },
    body,
  };
}

module.exports = {
  run, summarize, ScriptError, DEFAULT_TIMEOUT_MS, MAX_TIMEOUT_MS,
};
