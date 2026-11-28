'use strict';

/**
 * 游戏名到实现的登记。
 *
 * 实现契约（games/<name>.js 默认导出）：
 *   name          游戏标识，与握手和 op 清单里的 game 一致
 *   ops()         能力清单，见 protocol 的 ready 事件
 *   connect(settings, emit)  建立游戏连接；emit(eventName, payload) 推事件
 *   disconnect()  断开并清理
 *   call(op, args) 执行一个 op，返回 { ok, data } 或 { ok:false, code, reason }
 */

const registry = new Map();

function register(game) {
  if (!game || typeof game.name !== 'string' || !game.name) {
    throw new Error('游戏实现必须有 name');
  }
  if (registry.has(game.name)) {
    throw new Error(`游戏已登记：${game.name}`);
  }
  registry.set(game.name, game);
}

function get(name) {
  return registry.get(name) || null;
}

function names() {
  return [...registry.keys()];
}

function reset() {
  registry.clear();
}

module.exports = { register, get, names, reset };
