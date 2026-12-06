# 背包：查看、换手与丢弃

`state.inventory` 是按名字的清单，每项含 `name`、`count`、`slot`；`empty_slots` 是剩余空位。

| 目的 | op |
|---|---|
| 换手上的东西 | `equip({item:'stone_pickaxe'})` |
| 穿护甲 | `equip({item:'iron_helmet'})`，按物品自带的槽位穿，回执的 `slot` 是落点 |
| 拿盾或图腾 | `equip({item:'totem_of_undying'})`，默认进副手，主手留给武器 |
| 指定槽位 | `equip({item:'iron_helmet', slot:'head'})`，`slot` 取 `head`、`chest`、`legs`、`feet`、`hand`、`off-hand` |
| 丢掉 | `toss({item:'rotten_flesh', count:17})`，`count` 省略即全丢 |
| 捡地上的掉落物 | `pickup({item:'cobblestone', maxDistance:8})` |
| 存取箱子 | `container`，见 `store` |

穿没穿上以 `state.armor` 为准：`equip` 没把物品放进槽位时回 `equip_failed`。

背包满时新种类挖不进来、掉落物也捡不起，处置方式见 `store`。

`toss` 丢在脚下，站位过窄时物品会回到背包。
