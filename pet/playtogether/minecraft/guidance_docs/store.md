# 仓储：背包满时的处置

`state.empty_slots` 为 0 即背包满。此时挖下来的东西掉在地上捡不起来，堆叠也放不进新的种类。

## 三种处置

1. 附近有箱子：`container({x,y,z, put:'sand,cobblestone'})`，`put` 支持逗号分隔的多个名字。
2. 附近没有箱子：平地站开一格，`place({x,y,z, item:'chest'})` 放一个，再 `container` 存进去。
3. 没有放箱子的材料：`toss` 处置明确无用的东西，例如腐肉、多余的泥土与沙子，空出 2 到 3 格。

`toss` 丢在脚下，狭窄处会被自己捡回来；回执写 `recollected` 时换个位置再丢。

## 取东西

`container({x,y,z, take:'iron_ingot'})` 取出该名字的全部数量。
