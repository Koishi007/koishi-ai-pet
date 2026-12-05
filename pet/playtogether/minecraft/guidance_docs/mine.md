# 挖矿：找矿、下挖与安全

## 找矿

露头与洞里用 `find_block({name:'iron_ore', maxDistance:40})`，拿到坐标后 `goto` 再 `dig`。

批量采露头矿脉用 `collect`，它自己走过去挖。

附近没有目标时 `explore({distance:64})` 换一块地方再看。

## 阶梯下挖

每下 2 格、向前 2 格，留出台阶方便回程：

```js
let y = Math.floor((await bot.state({})).position.y);
for (let step = 0; step < 8; step += 1) {
  await bot.dig({ x: 0, y: y - 1, z: 0, rel: true });
  await bot.dig({ x: 1, y: y - 1, z: 0, rel: true });
  await bot.goto({ x: 2, y: y - 1, z: 0, rel: true });
  y -= 1;
}
```

矿层参考：铁常见于 y 16 以下，钻石接近 y -59。挖到 `lava` 即为深度下限。

## 安全

- 挖到 `lava` 或 `water` 的边缘，回执会写明方块名。
- 背包满时挖下来的东西掉在地上；`state.empty_slots` 为 0 即满，掉落的物品要等有空位才捡得起来。
- 工具耐久见底会推 `durability` 事件。
