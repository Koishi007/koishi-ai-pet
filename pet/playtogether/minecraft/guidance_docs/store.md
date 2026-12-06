# 仓储：背包满时的处置

`state.empty_slots` 为 0 即背包已满。此时挖掉的方块会掉在地上捡不起来，同类半堆之外的新物品也放不进背包。

## 三种处置

| 条件 | 做法 | 说明 |
|---|---|---|
| 附近有储物容器 | `container({put:'sand,cobblestone'})` | 不传坐标自动找 24 格内箱子、木桶或潜影盒，不打开熔炉 |
| 附近没有箱子 | `place({block:'chest'})` 配 `container` | 目标格与站位同列时，`place` 会先让开一格再放 |
| 没有造箱材料 | `toss` 丢弃明确无用的杂物 | 如腐肉、多余泥土或沙子，腾出 2 个～3 个空位 |

`toss` 按当前朝向的水平方向丢出。

多个箱子要分仓时，先 `find_blocks({block:['chest','barrel'], count:8})` 拿全部坐标，再按 `positions` 逐个 `container({position:{x,y,z}, put:'...'})` 存。

## 容器读写与回执

容量按堆叠上限计算：同类半堆先补满，空槽放整堆。`put` 和 `take` 均收逗号分隔物品名，放不下或取不出时跳过该项继续处理。

| 字段 | 含义 |
|---|---|
| `stored`、`taken` | 实际存入、取出总件数 |
| `missingPut`、`missingTake` | 背包或容器里没有的名字 |
| `skippedPut`、`skippedTake` | 存不下或取不出的物品，附未完成件数和原因 |

`empty_slots` 为 0 时 `take` 不会执行，需先腾 1 个空位。传熔炉坐标调 `container` 可读 `burning`、`fuelSeconds`、`input` 和 `fuel`，但 `put` 只支持储物容器。

换手、穿甲与丢弃的写法见 `inventory`；缺木板造箱子时先看 `craft`。
