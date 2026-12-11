# 挖矿：找矿、下挖与安全

## 找矿

露头和洞内先用 `find_blocks({block:'iron_ore', count:5, maxDistance:40})` 查出前 5 处坐标，再逐个 `goto` 和 `dig`。只要最近的一处用 `nearest_block({block:'iron_ore'})`。已经挖到一格、想一次取走整条时用 `vein({position:{x,y,z}})`，它从那一格沿同种方块跟出全部相连的坐标，含对角相邻，结果可以直接交给 `dig` 逐个挖。批量采露头矿脉用 `collect`，会自动走过去挖并捡掉落物。附近没有目标时，`explore({distance:64})` 换片区再找。

## 阶梯下挖

每下 1 格向前 2 格，留台阶方便回程。`dig` 和 `goto` 只认绝对坐标，起点从 `state` 当前站位取：

```js
const s = await bot.state({});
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

铁矿常见于 `y` 16 以下，钻石接近 `y` -59。挖到 `lava` 即停。

## 安全

| 情况 | 表现与应对 |
|---|---|
| 遇到 `lava` 或 `water` | 液体格挖不动会报错；挖穿流出液体应改道或用实体方块封口 |
| 背包满 | 矿物掉在地上；`state.empty_slots` 为 0 时先存箱或丢杂物再捡 |
| 工具或护甲耐久见底 | 收到 `durability` 事件后换备用件或合成新件 |

镐与备用工具的合成见 `craft`；挖到的矿物怎么存放见 `store`；钻石与黑曜石的用途见 `enchant`。
