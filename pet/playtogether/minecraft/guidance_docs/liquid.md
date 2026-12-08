# 液体：取水、取岩浆与装桶

## 取液体

`take_liquid({liquid:'water'})` 在 32 格内只挑源头装成 `water_bucket`，`liquid:'lava'` 装成 `lava_bucket`；省略 `liquid` 先找水再找岩浆。背包要有空桶 `bucket`，桶的合成见 `craft`。

已知坐标可传 `take_liquid({x:822, y:74, z:1383})`，也能把 `find_blocks` 结果里的 `positions[0]` 整段传进去。站在源头旁用 `use({x:822, y:74, z:1383})` 同样能装桶，两条路都只认源头。

| code | 触发条件 | 处置方式 |
|---|---|---|
| `not_found` | 范围内没有目标液体 | 扩大 `maxDistance` 或换处寻找 |
| `not_liquid` | 坐标上不是液体 | 用 `find_blocks({block:'water'})` 查准确坐标 |
| `not_source` | 坐标是流动水，或范围内只有流动水 | 报错里带最近源头的坐标，把它传给 `take_liquid`；没给就扩大 `maxDistance` 或换处找 |
| `item_missing` | 背包没有空桶 | 用 3 个铁锭 `craft({item:'bucket'})` 补上 |
| `too_far` | 站位超过 5 格 | 寻路没到岸边，换一侧靠近 |
| `fill_failed` | 用桶后背包未出现满桶 | 确认目标是源头且上方无遮挡 |

成功时返回 `item`、`count`、`liquid` 和源头 `position`。

## 放液体与灌溉

灌溉把水坑坐标写进 `sow` 的 `water`，由它挖开那格再倒水，见 `farm`。`place` 只认方块物品，水桶由 `sow` 处理。
