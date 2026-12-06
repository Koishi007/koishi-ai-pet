# 脚本：语法、失败语义、错误码与中断

沙箱只有 `bot`、`log()` 和 `sleep(毫秒)`。脚本顺序执行。

三种传参写法等价：`bot.dig({x:1, y:64, z:2})`、`bot.dig(1, 64, 2)` 和 `bot.dig([1, 64, 2])`。

## 失败与结构

| 主题 | 要点 |
|---|---|
| 任一步失败 | 抛异常并停在原地，前面已执行步骤在游戏里依然生效 |
| 排查原因 | 回执 `reason` 含出错行原文、异常消息和已跑步骤 |
| 可预期失败 | 用 `try/catch` 接住缺料或找不到的情况，`catch` 里 `log()` 后继续 |
| 开头与循环 | 先 `await bot.state({})` 读现场；循环加显式上限，避免死循环撞上时限 |
| 结尾 | `log()` 写进度，`return` 给汇总；回执正文只取最近 20 条日志 |

## 错误码

| code | 触发条件 | 处置方式 |
|---|---|---|
| `bad_args` | 参数名、类型或数值越界 | 按回执列出的参数和范围修改 |
| `op_failed` / `failed` | 动作失败 | 看 `reason` 写明的原因和条件 |
| `script_syntax` / `script_runtime` | 脚本语法或运行异常 | 按出错行号和源码原文修正 |
| `script_low_health` | 血量 12 以下且 8 格内有敌对生物 | 先撤离、回血或清怪再重试 |
| `script_cancelled` / `cancelled` / `timeout` | 脚本被中断或超时 | 先读当前状态，拆小再提交 |
| `not_connected` / `disconnected` | 桥断开 | 等重连后再试 |

## 时限与批量上限

- 脚本默认 120 秒，`timeout` 最大 300 秒；更长的活拆成几段。
- 沙箱 `sleep(毫秒)` 单次最多等 30,000 毫秒。
- 区域上限：`fill` 和 `dig_area` 各 32 格，`place_many` 为 24 格，超限直接报错。

## 未知 op 名

写错 `bot.<名>` 不中断脚本：该步跳过并记录“没有 xxx 这个 op，已跳过”，`await` 返回 `undefined`。

## 中断

用户说话或私聊、掉进岩浆、快溺水、踩到火、角色死亡和断线都会立刻停掉脚本，回执带出原因和已跑步骤。中断后先看新状态再行动。

## 示例：砍树与逐块挖取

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

## 示例：配方、采集与合成

```js
const plan = await bot.recipe({ item: 'wooden_pickaxe', count: 1 });
log(plan.headline);
const logs = await bot.collect({ block: 'oak_log', count: 4, maxDistance: 32 });
if (logs.count < 4) return `木头不足: ${logs.count}`;
const made = await bot.craft({ item: 'wooden_pickaxe', count: 1 });
return `合成 ${made.count} 把 ${made.item}`;
```

## 示例：找玩家、等掉落、捡取与回血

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
return `血量 ${now.health}→${after.health}，背包 ${after.inventory.length} 种`;
```

## 示例：把 state 字段喂给其他 op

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

寻路走不到的处理见 `travel`。