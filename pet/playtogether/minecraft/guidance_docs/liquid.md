# 液体：取水、取岩浆与装桶

## 取液体

`take_liquid({liquid:'water'})` 就近找源头，装成 `water_bucket`；`liquid:'lava'` 装成 `lava_bucket`，
`liquid` 省略时先找水再找岩浆。背包里有 `bucket` 时才装得成。

已知坐标直接写成 `take_liquid({x:822,y:74,z:1383})`，`find_block` 的结果可整段传进去。

| code | 触发条件 | 决策依据 |
|---|---|---|
| `not_liquid` | 坐标上是别的方块 | `find_block({block:'water'})` 给液体格坐标 |
| `not_source` | 液体是流动的 | 只有 level 0 的源头装得满 |
| `item_missing` | 背包没有空桶 | `craft({item:'bucket'})` 能补上 |
| `too_far` | 站位超过 5 格 | 寻路没走到液体旁边 |

成功时 `item` 是成品名，`count` 是装到的数量，`position` 是源头坐标。

## 放液体

装满的桶用 `place` 放到一格空气上：`place({x:829,y:71,z:1381, block:'water_bucket'})`。
目标格得是空气，液体格挖不动，参照块只能是相邻的实心方块。

## 与农业的关系

开垦处 4 格内需要水，`farm` 的引水就是 `take_liquid` 加 `place`。
