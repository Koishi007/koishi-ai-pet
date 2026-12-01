'use strict';

/** 桥入口：参数解析、端口绑定、就绪行与退出清理；配置经 KOISHI_BRIDGE_* 环境变量传入。 */

const { BridgeServer } = require('./server');
const registry = require('./games/registry');
const { readyLine } = require('./protocol');

// 同一条未捕获异常最多记录的次数
const UNCAUGHT_LOG_LIMIT = 5;

const USAGE = `用法：node src/index.js [--port <端口>] [--game <游戏>]

环境变量：
  KOISHI_BRIDGE_TOKEN     握手 token（必填）
  KOISHI_BRIDGE_GAME      游戏名，默认 stub
  KOISHI_BRIDGE_SETTINGS  游戏私有配置的 JSON 字符串

游戏由 koishi-ai-pet 的控制桥客户端拉起，一般不手工执行。
可用游戏：stub、minecraft。`;

function parseArgs(argv) {
  const options = { port: 0, game: process.env.KOISHI_BRIDGE_GAME || 'stub', help: false };
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === '--help' || arg === '-h') {
      options.help = true;
    } else if (arg === '--port') {
      options.port = Number(argv[(index += 1)]);
    } else if (arg === '--game') {
      options.game = argv[(index += 1)];
    } else {
      throw new Error(`未知参数：${arg}`);
    }
  }
  return options;
}

function loadSettings() {
  const raw = process.env.KOISHI_BRIDGE_SETTINGS;
  if (!raw) return {};
  try {
    return JSON.parse(raw);
  } catch (error) {
    throw new Error('KOISHI_BRIDGE_SETTINGS 不是合法 JSON');
  }
}

function loadGame(name) {
  if (name === 'stub') {
    registry.register(require('./games/stub'));
    return;
  }
  if (name === 'minecraft') {
    registry.register(require('./games/minecraft'));
    return;
  }
  throw new Error(`未登记的游戏：${name}`);
}

async function main() {
  let options;
  try {
    options = parseArgs(process.argv.slice(2));
  } catch (error) {
    process.stderr.write(`${error.message}\n${USAGE}\n`);
    process.exit(2);
  }
  if (options.help) {
    process.stdout.write(`${USAGE}\n`);
    return;
  }

  const token = process.env.KOISHI_BRIDGE_TOKEN;
  if (!token) {
    process.stderr.write('缺少 KOISHI_BRIDGE_TOKEN\n');
    process.exit(2);
  }

  let settings;
  try {
    settings = loadSettings();
    loadGame(options.game);
  } catch (error) {
    process.stderr.write(`${error.message}\n`);
    process.exit(2);
  }

  const server = new BridgeServer({
    token,
    game: options.game,
    port: options.port,
    windows: {
      urgent: Number(settings.event_urgent_ms || 1000),
      normal: Number(settings.event_merge_ms || 2000),
    },
  });
  server.settings = settings;

  const port = await server.listen();
  process.stdout.write(`${readyLine(port, options.game)}\n`);

  // 游戏库在连接失败等场景会抛未捕获异常，兜住它，桥不因单次连接失败退出。
  // 同一异常可能每个 tick 重抛，按首行归并计数，超过上限只留一行汇总。
  const seen = new Map();
  const report = (label, value) => {
    const text = String((value && value.stack) || value || '');
    const key = text.split('\n')[0];
    const times = (seen.get(key) || 0) + 1;
    seen.set(key, times);
    if (times <= UNCAUGHT_LOG_LIMIT) {
      process.stderr.write(`${label}: ${text}\n`);
    } else if (times === UNCAUGHT_LOG_LIMIT + 1) {
      process.stderr.write(`${label}: 同一条错误已出现 ${times} 次，后续不再记录：${key}\n`);
    }
  };
  process.on('uncaughtException', (error) => report('uncaught', error));
  process.on('unhandledRejection', (reason) => report('unhandled rejection', reason));

  const shutdown = () => {
    server.close();
    process.exit(0);
  };
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
  process.on('exit', () => server.close());
  watchParent(shutdown);
}

if (require.main === module) {
  main().catch((error) => {
    process.stderr.write(`启动失败：${error && error.stack || error}\n`);
    process.exit(1);
  });
}

/**
 * 父进程退出后自行收场。Windows 不连带杀掉子进程，留下的桥会占端口并占着游戏账号。
 */
function watchParent(shutdown) {
  const parentPid = process.ppid;
  if (!parentPid) return;
  const timer = setInterval(() => {
    try {
      process.kill(parentPid, 0);
    } catch (error) {
      shutdown();
    }
  }, 5000);
  if (timer.unref) timer.unref();
}

module.exports = { parseArgs, loadSettings };