# 背包：查看、换手与丢弃

`state.inventory` 按物品整理清单，含 `name`、`count` 和 `slot`；`empty_slots` 是剩余空位。带耐久的物品另有 `durability:{left,max}`，没有耐久的为 `null`。

| 目的 | op | 说明 |
|---|---|---|
| 拿手上 | `equip({item:'stone_pickaxe'})` | 未传 `slot` 时工具和杂物进主手 |
| 穿护甲 | `equip({item:'iron_helmet'})` | 按物品自带槽位穿，回执 `slot` 是落点 |
| 拿盾或图腾 | `equip({item:'totem_of_undying'})` | 默认进副手，主手留给武器 |
| 指定槽位 | `equip({item:'iron_helmet', slot:'head'})` | `slot` 取 `head`、`chest`、`legs`、`feet`、`hand` 和 `off-hand` |
| 查耐久 | `state` | `held_item.durability`、`inventory[*].durability` 与 `armor.*.durability` 都是 `{left,max}` |
| 丢弃 | `toss({item:'rotten_flesh', count:17})` | 省略 `count` 全丢 |
| 捡掉落物 | `pickup({item:'cobblestone', maxDistance:16})` | 不传 `item` 捡全部；背包满先丢杂物 |
| 递给玩家 | `give_to_player({name:'Steve', item:'bread', count:4})` | 走到 32 格内玩家脚边丢出 |
| 存取箱子 | `container` | 见 `store` |

`state.armor` 的每件是 `{name,durability}`，空槽为 `null`。穿戴结果以它为准；槽位被占或失败时 `equip` 返回 `equip_failed`。
`toss` 按当前朝向的水平方向丢出；撞墙弹回或紧接着调 `pickup` 都会把东西捡回来，回执报 `recollected`。
存储管理见 `store`。
