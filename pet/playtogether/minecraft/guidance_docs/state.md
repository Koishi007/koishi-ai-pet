# 读数：state 的字段与去向

每轮场景描述给出大致局势；精确数字来自一段 `const s = await bot.state({})` 探测。

| 字段 | 去向 |
|---|---|
| `position` | `goto`、`look_at`、`place` 的坐标 |
| `entities[].name` 与 `distance` | `attack`、`follow`、`look_at` |
| `inventory[].name` | `equip`、`craft`、`toss`、`plant` |
| `players_online[].position` | `goto`、`follow` |
| `empty_slots` | 背包是否已满 |
| `health`、`food` | 打、跑、吃的判断依据 |
| `time.isDay` | 过夜与否 |
| `held_item`、`armor` | 先装备哪一件 |

探测脚本只读不写，`return` 带出所需的字段。
