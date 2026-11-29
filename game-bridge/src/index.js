'use strict';

/**
 * 桥的入口：参数解析、端口绑定、就绪行、退出清理。
 *
 * 环境变量：
 *   KOISHI_BRIDGE_TOKEN   握手 token，必填，不走命令行
 *   KOISHI_BRIDGE_GAME    游戏名，默认桩实现
 *   KOISHI_BRIDGE_SETTINGS 游戏私有配置的 JSON 字符串
 *
 * stdout 只输出一行就绪信息，前缀固定。其余日志走 stderr。
 */

const { BridgeServer } = require('./server');
const registry = require('./games/registry');
const { readyLine } = require('./protocol');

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

  // 游戏库在连接失败等场景会抛未捕获异常，兜住它：桥不该因单次连接失败退出
  process.on('uncaughtException', (error) => {
    process.stderr.write(`uncaught: ${error && error.stack || error}\n`);
  });
  process.on('unhandledRejection', (reason) => {
    process.stderr.write(`unhandled rejection: ${reason}\n`);
  });

  const shutdown = () => {
    server.close();
    process.exit(0);
  };
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
  process.on('exit', () => server.close());
}

if (require.main === module) {
  main().catch((error) => {
    process.stderr.write(`启动失败：${error && error.stack || error}\n`);
    process.exit(1);
  });
}

module.exports = { parseArgs, loadSettings };
