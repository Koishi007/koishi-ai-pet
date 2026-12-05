'use strict';

/** 脚本是唯一会长时间占用身体的动作；判忙、停身与打断都读这一份状态。 */

const { haltPath } = require('./util');

/** 正在跑的脚本；没有则 null。 */
function runningScript(ctx) {
  const script = ctx && ctx.script;
  return script && script.active ? script : null;
}

/** 让身体停下：清掉寻路目标与控制键。 */
function settleBody(ctx) {
  const bot = ctx && ctx.bot;
  haltPath(bot);
  if (!bot) return;
  try {
    bot.clearControlStates();
  } catch (error) {
    // 控制键未启用时不做处理
  }
}

/** 停掉正在跑的脚本；返回是否真的停了一份。 */
function abortScript(ctx, reason) {
  const script = runningScript(ctx);
  if (!script) return false;
  script.cancel(reason || '外部原因');
  return true;
}

/** 停住身体并停掉正在跑的脚本；返回是否真的停了一份脚本。 */
function abortRunning(ctx, reason) {
  settleBody(ctx);
  return abortScript(ctx, reason);
}

module.exports = { runningScript, settleBody, abortScript, abortRunning };
