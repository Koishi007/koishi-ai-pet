'use strict';

/** 游戏名到实现的登记；games/<name>.js 默认导出 name、ops、connect、disconnect、call。 */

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
