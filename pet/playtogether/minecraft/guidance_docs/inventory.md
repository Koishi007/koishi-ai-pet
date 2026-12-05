# 背包：查看、换手与丢弃

`state.inventory` 是按名字的清单，每项含 `name`、`count`、`slot`；`empty_slots` 是剩余空位。

| 目的 | op |
|---|---|
| 换手上的东西 | `equip({item:'stone_pickaxe'})` |
| 丢掉 | `toss({item:'rotten_flesh', count:17})`，`count` 省略即全丢 |
| 捡地上的掉落物 | `pickup({item:'cobblestone', maxDistance:8})` |
| 存取箱子 | `container`，见 `store` |

背包满时新种类挖不进来、掉落物也捡不起，处置方式见 `store`。

`toss` 丢在脚下，站位过窄时物品会回到背包。
