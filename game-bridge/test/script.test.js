'use strict';

const test = require('node:test');
const assert = require('node:assert');

const { run } = require('../src/games/minecraft/script');

function fakeCallOp(table) {
  const calls = [];
  const callOp = async (name, args) => {
    calls.push({ name, args });
    const entry = table[name];
    if (!entry) return { ok: false, code: 'unknown_op', reason: name };
    return typeof entry === 'function' ? entry(args) : entry;
  };
  return { callOp, calls };
}

test('脚本返回值进 headline', async () => {
  const result = await run({}, { code: 'return 1 + 2' }, { cancelled: false },                            fakeCallOp({}).callOp);
  assert.strictEqual(result.data.headline, '3');
  assert.strictEqual(result.data.result, 3);
});

test('循环里能拿到 op 的 data 并带参数继续调', async () => {
  const { callOp, calls } = fakeCallOp({
    find_block: () => ({ ok: true, data: { found: true, position: { x: 10, y: 64, z: 5 } } }),
    dig: () => ({ ok: true, data: { headline: '挖开' } }),
  });
  const code = `
    const hit = await bot.find_block({ name: 'stone' });
    if (!hit.found) return '没找到';
    for (let i = 0; i < 3; i += 1) {
      await bot.dig({ x: hit.position.x, y: hit.position.y, z: hit.position.z });
    }
    return hit.position.x;
  `;
  const result = await run({}, { code }, { cancelled: false }, callOp);
  assert.strictEqual(result.data.headline, '10');
  assert.strictEqual(calls.filter((item) => item.name === 'dig').length, 3);
  // 沙箱里的对象原型不同，用宽松比较
  assert.deepEqual(calls[1].args, { x: 10, y: 64, z: 5 });
});

test('op 返回 ok:false 时脚本中断', async () => {
  const { callOp } = fakeCallOp({
    dig: () => ({ ok: false, code: 'no_block', reason: '该坐标没有方块' }),
  });
  await assert.rejects(
    run({}, { code: 'await bot.dig({ x: 1, y: 2, z: 3 }); return "不该到这"' },
        { cancelled: false }, callOp),
    /dig: 该坐标没有方块/);
});

test('语法错误带出错行号与那一行原文', async () => {
  const code = ['const a = 1;', 'await bot.chat({text:"x"}', 'return a;'].join('\n');
  const error = await run({}, { code }, { cancelled: false }, fakeCallOp({}).callOp)
    .then(() => null, (e) => e);
  assert.strictEqual(error.kind, 'script_syntax');
  assert.strictEqual(error.line, 2);
  assert.match(error.sourceText, /bot\.chat/);
});

test('运行时错误归为 script_runtime 并定位到行', async () => {
  const code = ['log("开始");', 'const r = null;', 'return r.text.length;'].join('\n');
  const error = await run({}, { code }, { cancelled: false }, fakeCallOp({}).callOp)
    .then(() => null, (e) => e);
  assert.strictEqual(error.kind, 'script_runtime');
  assert.strictEqual(error.line, 3);
  assert.deepStrictEqual(error.logs, ['开始']);
});

test('op 失败保留失败前写下的日志', async () => {
  const { callOp } = fakeCallOp({
    dig: () => ({ ok: false, code: 'no_block', reason: '该坐标没有方块' }),
  });
  const code = ['log("第1步");', 'await bot.dig({ x: 1, y: 2, z: 3 });'].join('\n');
  const error = await run({}, { code }, { cancelled: false }, callOp)
    .then(() => null, (e) => e);
  assert.strictEqual(error.kind, 'op_failed');
  assert.deepStrictEqual(error.logs, ['第1步']);
});

test('log 进 body，取最后 20 行', async () => {
  const code = 'for (let i = 0; i < 3; i += 1) log("第", i, "步"); return "done"';
  const result = await run({}, { code }, { cancelled: false }, fakeCallOp({}).callOp);
  assert.match(result.body, /第 0 步/);
  assert.match(result.body, /第 2 步/);
  assert.strictEqual(result.data.lines, 3);
});

test('外部取消后脚本抛已取消', async () => {
  const current = { cancelled: false };
  setTimeout(() => { current.cancelled = true; }, 80);
  await assert.rejects(
    run({}, { code: 'await sleep(300); return 1' }, current, fakeCallOp({}).callOp),
    /已取消/);
});

test('空 code 直接拒绝', async () => {
  await assert.rejects(run({}, { code: '   ' }, { cancelled: false }, fakeCallOp({}).callOp),
                       /code 为空/);
});

test('位置参数与数组按 op 声明的键序绑定', async () => {
  const { callOp, calls } = fakeCallOp({
    goto: () => ({ ok: true, data: { headline: '到了' } }),
  });
  const code = `
    await bot.goto(1, 2, 3);
    await bot.goto([4, 5, 6]);
    await bot.goto({ x: 7, y: 8, z: 9, range: 2 });
    return 'done';
  `;
  await run({}, { code }, { cancelled: false }, callOp);
  // 沙箱传出的对象原型不同，按序列化结果比较
  assert.deepStrictEqual(calls.map((item) => JSON.stringify(item.args)), [
    JSON.stringify({ x: 1, y: 2, z: 3 }),
    JSON.stringify({ x: 4, y: 5, z: 6 }),
    JSON.stringify({ x: 7, y: 8, z: 9, range: 2 }),
  ]);
});

test('单个值绑到第一个键', async () => {
  const { callOp, calls } = fakeCallOp({
    equip: () => ({ ok: true, data: { headline: '拿上了' } }),
  });
  await run({}, { code: 'await bot.equip("iron_sword"); return 1;' },
            { cancelled: false }, callOp);
  assert.strictEqual(JSON.stringify(calls[0].args), JSON.stringify({ item: 'iron_sword' }));
});

test('scriptable 为 false 的 op 不绑进沙箱', async () => {
  const code = `
    return [typeof bot.dig, typeof bot.script, typeof bot.voxel_snapshot,
            typeof bot.cancel, typeof bot.script_result].join(',');
  `;
  const result = await run({}, { code }, { cancelled: false }, fakeCallOp({}).callOp);
  assert.strictEqual(result.data.result, 'function,undefined,undefined,undefined,undefined');
});

test('脚本里拿不到宿主的 process', async () => {
  const result = await run({}, { code: 'return typeof process' }, { cancelled: false },
                           fakeCallOp({}).callOp);
  assert.strictEqual(result.data.result, 'undefined');
});

test('脚本借构造函数也拿不到文件读权限', async () => {
  const code = `
    try {
      const proc = bot.dig.constructor('return process')();
      return proc.permission && proc.permission.has('fs.read') ? 'allowed' : 'blocked';
    } catch (error) {
      return 'blocked';
    }
  `;
  const result = await run({}, { code }, { cancelled: false },
                           fakeCallOp({ dig: () => ({ ok: true, data: {} }) }).callOp);
  assert.strictEqual(result.data.result, 'blocked');
});

test('循环里同签名的 op 调用在 steps 里只留一条', async () => {
  const { ScriptOp } = require('../src/games/minecraft/ops/scripting');

  const ctx = {
    bot: {}, settings: {}, state: {},
    tasks: { snapshot: () => ({ op: 'script', state: 'done', queued: 0 }) },
  };
  const script = new ScriptOp('script', ctx, {
    code: 'for (let i = 0; i < 5; i += 1) await bot.dig({ x: 1, y: 64, z: 2 });\nreturn "ok";',
  }, {
    needsBot: false,
    createOp: (name, innerCtx, args) => {
      const op = new (require('../src/runtime/op').Op)(name, innerCtx, args, {});
      op.execute = async () => ({ ok: true, data: { headline: `挖了 ${name}` } });
      return op;
    },
  });

  await script.run();
  assert.strictEqual(script.calls, 5);
  assert.strictEqual(script.steps.length, 1);
  assert.strictEqual(script.steps[0].count, 5);
});

test('_invoke 在派发层拒绝 scriptable 为 false 的 op', async () => {
  const { ScriptOp } = require('../src/games/minecraft/ops/scripting');
  let created = 0;
  const op = new ScriptOp('script', {}, {}, {
    needsBot: false,
    createOp: () => { created += 1; return null; },
  });
  assert.strictEqual((await op._invoke('voxel_snapshot', {})).code,
                     'op_not_callable_from_script');
  assert.strictEqual(created, 0);
  assert.strictEqual((await op._invoke('dig', {})).code, 'unknown_op');
  assert.strictEqual(created, 1);
});
