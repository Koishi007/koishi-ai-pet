# 挖矿：找矿、下挖与安全

## 找矿

露头与洞里用 `find_block({block:'iron_ore', maxDistance:40})` 拿到坐标，再 `goto` 与 `dig`。

批量采露头矿脉用 `collect`，它自己走过去挖。

附近没有目标时 `explore({distance:64})` 换一块地方再看。

## 阶梯下挖

每下 2 格、向前 2 格，留出台阶方便回程。`dig` 与 `goto` 只收绝对坐标，
坐标从 `state` 的当前站位算：

```js
let s = await bot.state({});
let x = Math.round(s.position.x);
let y = Math.floor(s.position.y);
let z = Math.round(s.position.z);
for (let step = 0; step < 8; step += 1) {
  await bot.dig({ x, y: y - 1, z });
  await bot.dig({ x: x + 1, y: y - 1, z });
  await bot.goto({ x: x + 2, y: y - 1, z });
  x += 2;
  y -= 1;
}
```

矿层参考：铁常见于 y 16 以下，钻石接近 y -59。挖到 `lava` 即为深度下限。

## 安全

| 情况 | 表现 |
|---|---|
| 挖到 `lava` 或 `water` 的边缘 | 回执写明方块名 |
| 背包满 | 挖下来的东西掉在地上；`state.empty_slots` 为 0 即满，有空位才捡得起来 |
| 工具耐久见底 | 推 `durability` 事件 |
