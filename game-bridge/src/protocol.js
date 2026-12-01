'use strict';

/** 四类消息的格式与校验；单行 JSON，不合法就返回带 code 的错误而不抛异常。 */

const PROTOCOL_VERSION = 1;

// 握手失败的稳定错误码
const CODES = {
  UNAUTHORIZED: 'unauthorized',
  VERSION_MISMATCH: 'version_mismatch',
  NOT_CONNECTED: 'not_connected',
  BAD_MESSAGE: 'bad_message',
  UNKNOWN_OP: 'unknown_op',
  UNKNOWN_ID: 'unknown_id',
  TIMEOUT: 'timeout',
  BUSY: 'busy',
  OP_FAILED: 'op_failed',
};

function parse(raw) {
  let message;
  try {
    message = JSON.parse(raw);
  } catch (error) {
    return { ok: false, code: CODES.BAD_MESSAGE, reason: '不是合法 JSON' };
  }
  if (!message || typeof message !== 'object' || Array.isArray(message)) {
    return { ok: false, code: CODES.BAD_MESSAGE, reason: '消息必须是对象' };
  }
  if (typeof message.type !== 'string') {
    return { ok: false, code: CODES.BAD_MESSAGE, reason: '缺少 type' };
  }
  return { ok: true, message };
}

function validateHello(message) {
  if (typeof message.id !== 'string' || !message.id) {
    return { ok: false, code: CODES.BAD_MESSAGE, reason: 'hello 缺少 id' };
  }
  if (typeof message.token !== 'string') {
    return { ok: false, code: CODES.BAD_MESSAGE, reason: 'hello 缺少 token' };
  }
  if (message.version !== PROTOCOL_VERSION) {
    return {
      ok: false, code: CODES.VERSION_MISMATCH,
      supported: [PROTOCOL_VERSION],
    };
  }
  return { ok: true };
}

function validateCall(message) {
  if (typeof message.id !== 'string' || !message.id) {
    return { ok: false, code: CODES.BAD_MESSAGE, reason: 'call 缺少 id' };
  }
  if (typeof message.op !== 'string' || !message.op) {
    return { ok: false, code: CODES.BAD_MESSAGE, reason: 'call 缺少 op' };
  }
  const args = message.args === undefined ? {} : message.args;
  if (args === null || typeof args !== 'object' || Array.isArray(args)) {
    return { ok: false, code: CODES.BAD_MESSAGE, reason: 'call.args 必须是对象' };
  }
  const toolCallId = message.tool_call_id === undefined ? '' : message.tool_call_id;
  if (typeof toolCallId !== 'string') {
    return { ok: false, code: CODES.BAD_MESSAGE, reason: 'call.tool_call_id 必须是字符串' };
  }
  return { ok: true, args, toolCallId };
}

function reply(id, ok, extra) {
  return JSON.stringify({ type: 'reply', id, ok, ...(extra || {}) });
}

function event(name, payload) {
  return JSON.stringify({ type: 'event', event: name, ...(payload || {}) });
}

/** 就绪行的固定前缀：stdout 只认这一行，npm install 的输出不混进来。 */
const READY_PREFIX = 'KOISHI_BRIDGE_READY ';

function readyLine(port, game) {
  return READY_PREFIX + JSON.stringify({ port, game, protocol: PROTOCOL_VERSION });
}

function isReadyLine(line) {
  return typeof line === 'string' && line.startsWith(READY_PREFIX);
}

module.exports = {
  PROTOCOL_VERSION, CODES, READY_PREFIX,
  parse, validateHello, validateCall, reply, event, readyLine, isReadyLine,
};
