#!/usr/bin/env node
'use strict';

/**
 * 正版登录：跑一次设备码授权，把 token 缓存到应用数据目录。
 *
 * 用法：
 *     node scripts/login_minecraft.js --account <邮箱> [--cache-dir <目录>] [--check] [--logout]
 *
 * 缓存与 settings.json 同目录，不随源码目录覆盖而丢失；桌宠面板会传入同一路径。
 * 桥是隐藏子进程，stdout 只留就绪行，因此设备码必须由调用方转给用户。
 */

const fs = require('fs');
const os = require('os');
const path = require('path');

// 优先用桥自带的依赖；从别处调用时退回常规解析
function loadPrismarineAuth() {
  const candidates = ['../game-bridge/node_modules/prismarine-auth', 'prismarine-auth'];
  let lastError = null;
  for (const id of candidates) {
    try {
      return require(id);
    } catch (error) {
      lastError = error;
    }
  }
  throw new Error(`找不到 prismarine-auth，先在 game-bridge 里执行 npm install（${lastError && lastError.message}）`);
}

const { Authflow, Titles } = loadPrismarineAuth();

const USAGE = `用法：node scripts/login_minecraft.js --account <邮箱> [--cache-dir <目录>] [--machine] [--check] [--logout]

  --account    正版账号的登录邮箱；同一账号下次登录要填相同值
  --cache-dir  token 缓存目录，默认与 settings.json 同目录
  --machine    机器可读模式，设备码以 KOISHI_MC_CODE 前缀单行输出，供桌宠面板解析
  --check      只检查缓存是否存在，不发起登录
  --logout     清掉缓存

登录成功后 token 缓存下来，桌宠启动会话时直接复用。`;

function defaultCacheDir() {
  if (process.platform === 'win32') {
    const base = process.env.APPDATA || path.join(os.homedir(), 'AppData', 'Roaming');
    return path.join(base, 'KoishiAI', 'minecraft_auth');
  }
  if (process.platform === 'darwin') {
    return path.join(os.homedir(), 'Library', 'Application Support', 'KoishiAI', 'minecraft_auth');
  }
  const base = process.env.XDG_CONFIG_HOME || path.join(os.homedir(), '.config');
  return path.join(base, 'KoishiAI', 'minecraft_auth');
}

function parseArgs(argv) {
  const options = {
    account: '', cacheDir: defaultCacheDir(),
    check: false, logout: false, help: false, machine: false,
  };
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === '--help' || arg === '-h') {
      options.help = true;
    } else if (arg === '--account') {
      options.account = argv[(index += 1)] || '';
    } else if (arg === '--cache-dir') {
      options.cacheDir = argv[(index += 1)] || defaultCacheDir();
    } else if (arg === '--check') {
      options.check = true;
    } else if (arg === '--logout') {
      options.logout = true;
    } else if (arg === '--machine') {
      options.machine = true;
    } else {
      throw new Error(`未知参数：${arg}`);
    }
  }
  return options;
}

function cacheEntries(cacheDir) {
  if (!fs.existsSync(cacheDir)) return [];
  // 文件名形如 <hash>_live-cache.json，按账号哈希打头
  return fs.readdirSync(cacheDir).filter((name) => name.includes('_live-cache'));
}

async function login(account, cacheDir, { machine = false } = {}) {
  fs.mkdirSync(cacheDir, { recursive: true });
  const flow = new Authflow(account, cacheDir, {
    flow: 'live',
    // 必须与 minecraft-protocol 默认一致：MinecraftJava 的 title 会被 Xbox Live 拒为 403
    authTitle: Titles.MinecraftNintendoSwitch,
  }, (code) => {
    if (machine) {
      // 面板拉起时由 Python 解析这一行并打开浏览器
      process.stdout.write(`KOISHI_MC_CODE ${code.verification_uri} ${code.user_code}\n`);
      return;
    }
    process.stdout.write('\n');
    process.stdout.write(`  打开 ${code.verification_uri}\n`);
    process.stdout.write(`  输入代码 ${code.user_code}\n`);
    process.stdout.write('\n  等待授权...\n');
  });
  const token = await flow.getMinecraftJavaToken({ fetchProfile: true });
  return token && token.profile ? token.profile : null;
}

async function main() {
  let options;
  try {
    options = parseArgs(process.argv.slice(2));
  } catch (error) {
    process.stderr.write(`${error.message}\n\n${USAGE}\n`);
    return 2;
  }
  if (options.help) {
    process.stdout.write(`${USAGE}\n`);
    return 0;
  }
  if (!options.account) {
    process.stderr.write(`缺少 --account\n\n${USAGE}\n`);
    return 2;
  }

  if (options.logout) {
    fs.rmSync(options.cacheDir, { recursive: true, force: true });
    process.stdout.write(`已清除 ${options.cacheDir}\n`);
    return 0;
  }

  if (options.check) {
    const entries = cacheEntries(options.cacheDir);
    if (entries.length === 0) {
      process.stderr.write(`没有缓存，先运行 node scripts/login_minecraft.js --account ${options.account}\n`);
      return 1;
    }
    for (const name of entries) {
      process.stdout.write(`缓存：${path.join(options.cacheDir, name)}\n`);
    }
    return 0;
  }

  if (!options.machine) {
    process.stdout.write(`账号：${options.account}\n`);
    process.stdout.write(`缓存：${options.cacheDir}\n`);
  }
  const profile = await login(options.account, options.cacheDir, { machine: options.machine });
  if (!profile) {
    process.stderr.write('登录未返回档案，确认该账号已购买 Minecraft Java 版\n');
    return 1;
  }
  process.stdout.write(options.machine
    ? `KOISHI_MC_DONE ${profile.name}\n`
    : `登录完成：${profile.name}\n`);
  return 0;
}

if (require.main === module) {
  main().then((code) => {
    process.exit(code);
  }).catch((error) => {
    process.stderr.write(`登录失败：${(error && error.message) || error}\n`);
    process.exit(1);
  });
}

module.exports = { parseArgs, cacheEntries, defaultCacheDir };
