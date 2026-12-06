# 读数：state 的字段与去向

每轮“当前状态”已提供主要坐标、生存数值和周边概况，不必每步再起探测脚本。需要完整物品清单、在线玩家坐标或脚本内实时判断时，再调 `await bot.state({})`。

| 字段 | 去向与用途 |
|---|---|
| `position` | `goto`、`look_at` 和 `place` 的坐标 |
| `entities[].name`、`distance` | `attack`、`follow` 和 `look_at` |
| `inventory[]` | 含 `name`、`count`、`slot`，供 `equip`、`craft`、`toss` 和 `plant` |
| `empty_slots` | 判断背包是否已满 |
| `players_online[]` | 含 `name`、`position`、`distance`，供 `goto`、`follow` 和 `give_to_player` |
| `health`、`food` | 判断打、跑或 `eat` |
| `time.isDay` | 判断白天或黑夜 |
| `held_item`、`armor` | 手持物品及 `head`、`torso`、`legs`、`feet` 护甲 |
| `vehicle` | 判断骑乘载具，未骑乘为 `null` |
| `experience` | 查看经验等级 `level` |

探测脚本只读不写，`return` 带出所需字段。
