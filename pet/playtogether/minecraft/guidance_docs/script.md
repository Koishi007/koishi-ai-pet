# 脚本：语法、失败语义与写法

沙箱只有 `bot`、`log()`、`sleep(毫秒)`。整段顺序执行，默认上限 120 秒，`timeout` 可改到 300 秒以内。

三种调用写法等价：`bot.dig({x:1,y:64,z:2})`、`bot.dig(1, 64, 2)`、`bot.dig([1, 64, 2])`。

## 失败

| 情况 | 表现 |
|---|---|
| 任一步失败 | 抛异常，脚本停在原地，前面执行的步骤已经在游戏里生效 |
| 查看失败原因 | 回执的 `reason` 含出错行原文、异常消息与已跑步骤 |
| 可预期的失败 | `try/catch` 能接住，例如找不到方块、缺料；`catch` 里的 `log()` 留下原因后脚本继续 |

## 结构

| 位置 | 内容 |
|---|---|
| 开头 | `const s = await bot.state({})` 给出坐标、背包与附近实体 |
| 循环 | 带显式上限，例如 `for (let i = 0; i < 6; i += 1)`；无上限的循环会撞上 120 秒时限 |
| 结尾 | `log()` 写进度，`return` 给结果；回执正文就是这些日志 |

```js
const s = await bot.state({});
const target = await bot.find_block({ block: 'oak_log', maxDistance: 32 });
if (!target.found) return '附近没有树';
await bot.goto(target);
for (let i = 0; i < 3; i += 1) {
  const near = await bot.find_block({ block: 'oak_log', maxDistance: 8 });
  if (!near.found) break;
  await bot.goto(near.position);
  try { await bot.dig(near.position); } catch (e) { log('这块挖不动：' + e.message); }
}
return '砍完了';
```

## 示例：配方、采集、合成

```js
const plan = await bot.recipe({ item: 'wooden_pickaxe', count: 1 });
log(plan.headline);
const logs = await bot.collect({ block: 'oak_log', count: 4, maxDistance: 32 });
if (logs.count < 4) return `木头不足: ${logs.count}`;
const made = await bot.craft({ item: 'wooden_pickaxe', count: 1 });
return `合成 ${made.count} 把 ${made.item}`;
```

## 示例：找玩家、等掉落、捡取、回血

```js
const now = await bot.state({});
const owner = now.players_online.find((p) => p.position);
if (!owner) return '看不到玩家位置';
await bot.goto(owner.position);
await bot.wait({ until: [{ type: 'drop', maxDistance: 6 }], timeoutMs: 20000 });
const got = await bot.pickup({});
log(`捡到 ${got.items.map((i) => `${i.name}×${i.count}`).join('、')}`);
if (now.food < 18) {
  await bot.eat({});
  await bot.wait({ until: [{ path: 'health', op: 'gte', value: 16 }] });
}
const after = await bot.state({});
return `血量 ${now.health}→${after.health}，背包 ${after.inventory.length} 格`;
```

## 示例：state 的字段喂给别的 op

```js
const now = await bot.state({});
const pick = now.inventory.find((item) => item.name.endsWith('_pickaxe'));
if (pick) await bot.equip({ item: pick.name });
const foe = now.entities.find((entity) => entity.name.toLowerCase().includes('zombie')
  && entity.distance <= 6);
if (foe) await bot.attack({ name: foe.name });
const pal = now.players_online.find((player) => player.position);
if (pal) await bot.goto(pal.position);
return `主手 ${now.held_item ? now.held_item.name : '空手'}，白天 ${now.time.isDay}`;
```

## 示例：多条件等待

```js
const done = await bot.wait({
  until: [
    { type: 'clear', maxDistance: 8 },
    { type: 'daytime', value: true },
  ],
  timeoutMs: 60000,
});
return `等到了：${done.met.join('、')}`;
```
