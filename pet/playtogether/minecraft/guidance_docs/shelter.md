# 庇护所：选址与搭法

## 选址判据

| 判据 | 查看字段 | 合格标准 |
|---|---|---|
| 平坦 | `blocks.local.cells[].walkable` | 中心 3×3 均为 `true` |
| 净空 | `blocks.local.cells[].head_clearance` | 至少 2 格，不顶头 |
| 无险 | `blocks.local.cells[].hazard` | 不是 `lava`、`fire` 或 `damage` |
| 靠山 | `blocks.local.cells[].surface` | 邻近 `stone` 类山体，省料 |
| 近水 | `extras.wide.water` | 大于 0，方便引水防火 |
| 有树 | `extras.wide.trees` | 大于 0，方便砍木补墙 |
| 远离怪 | `entities[].isHostile` 和 `distance` | 8 格内无敌对生物 |

`blocks.local` 只覆盖周围 2 格。看远处的选址要先 `goto` 过去再读数。

## 四种地形搭法

| 地形 | 现场条件 | 做法 |
|---|---|---|
| 山脚 | 邻近 `stone` 且净空够 | `dig_area` 往山体挖进 3 格，门口留 1×2 |
| 平地 | 表面是 `grass_block` 或 `dirt` 且开阔 | `fill` 配 `hollow: true` 砌 3×3×3 外壳 |
| 树上 | 树干粗且离地 4 格以上 | `place_many` 铺平台并加围栏 |
| 水边 | `extras.wide.water` 大于 0 且岸上有平地 | 退后 2 格建，不贴水面 |

## 门口朝向与避坑

门开在背风侧，不朝开阔荒野；门朝向怪群反方向时出门即可撤离。

| 避开位置 | 原因 |
|---|---|
| 岩浆 8 格内 | 扩建或挖洞易挖穿灌入岩浆 |
| 水面正上方 | 放不下方块，火把也会被冲掉 |
| 悬崖边 | 后退一步即坠落 |
| 出生点正上方 | 重生时容易卡进墙体 |
| 村庄中央 | 铁傀儡挡路，村民开门引怪 |

长期据点要在白天选址建好。`dusk` 到 `daytime` 转 `false` 约 1 分钟，不够从零盖房；临时过夜看 `night`。
