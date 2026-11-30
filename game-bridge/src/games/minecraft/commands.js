'use strict';

/** 服务器指令：白名单、选择器禁令与回执判定，规则集中在此，不在调用处放宽。 */

// 放行的动词：够用且后果可控。/fill /kill /gamerule /op /ban 一律不放
const ALLOWED = new Set([
  'give', 'tp', 'time', 'weather', 'summon', 'locate',
  'effect', 'enchant', 'setblock', 'list', 'seed',
]);

const MAX_LENGTH = 200;

// 失败回执的典型措辞，命中即判失败
const FAILURE_HINTS = [
  'unknown', 'error', 'invalid', 'not found', 'no player', 'permission',
  'usage:', 'cannot', 'could not', 'failed', 'too many', 'not loaded', 'out of range',
  'no structure', 'no biome', '[here]',
];

/** 校验一条指令；不通过时给模型可读的原因。 */
function checkCommand(text) {
  const raw = String(text || '').trim();
  if (!raw.startsWith('/')) return { ok: false, reason: '指令要以 / 开头' };
  if (raw.length > MAX_LENGTH) {
    return { ok: false, reason: `指令太长，最多 ${MAX_LENGTH} 字` };
  }
  const body = raw.slice(1).trim();
  const verb = (body.split(/\s+/)[0] || '').toLowerCase();
  if (!verb) return { ok: false, reason: '指令少了动词' };
  if (!ALLOWED.has(verb)) {
    return { ok: false, verb, reason: `/${verb} 不在白名单里，能用的只有 ${[...ALLOWED].join('、')}` };
  }
  // 目标选择器一条指令就能波及全服，除 /list 外都不允许
  if (verb !== 'list' && raw.includes('@')) {
    return { ok: false, verb, reason: '带 @ 的选择器被禁止，改用具体名字或坐标' };
  }
  return { ok: true, verb, text: raw };
}

/** 服务器回执是否表示失败。 */
function looksFailed(reply) {
  const text = String(reply || '').toLowerCase();
  if (!text) return false;
  return FAILURE_HINTS.some((hint) => text.includes(hint));
}

/** 探一次「能不能执行指令」：发一条无害查询，看服务器回什么。 */
function probeAccess(bot) {
  return new Promise((resolve) => {
    if (!bot || typeof bot.chat !== 'function') {
      resolve({ allowed: null, reason: '还没连上' });
      return;
    }
    let settled = false;
    const finish = (reply) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      try { bot.removeListener('message', onMessage); } catch (error) { /* 已断开 */ }
      resolve({ allowed: reply ? !looksFailed(reply) : null, reason: reply || '' });
    };
    const onMessage = (message) => {
      let text = '';
      try { text = typeof message === 'string' ? message : message.toString(); }
      catch (error) { text = ''; }
      finish(text);
    };
    const timer = setTimeout(() => finish(''), 2000);
    if (timer.unref) timer.unref();
    bot.on('message', onMessage);
    // /seed 没有副作用，且只有 OP 能用：回种子说明有权限，回 unknown/permission 说明没有
    try { bot.chat('/seed'); } catch (error) { finish(''); }
  });
}

module.exports = { ALLOWED, MAX_LENGTH, checkCommand, looksFailed, probeAccess };