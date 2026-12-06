# 庇护所：选址与搭法

## 选址判据

| 判据 | 怎么看 | 合格线 |
|---|---|---|
| 平坦 | `env_snapshot` 的 `blocks.local.cells[].walkable` | 中心 3×3 都 true |
| 净空 | 同上的 `head_clearance` | 至少 2 格，站着不顶头 |
| 无险 | 同上的 `hazard` | 不是 lava、fire、damage |
| 靠山 | `blocks.local.cells[].surface` | 有一面是 stone 类，省材料 |
| 近水 | `extras.wide.water` 大于 0 | 浇水、防火都用得上 |
| 有树 | `extras.wide.trees` 大于 0 | 就地取木头补墙 |
| 远离怪 | `entities[].isHostile` 与 `distance` | 8 格内没有敌对生物 |

`blocks.local` 只覆盖自己周围 2 格，远处的位置先用 `goto` 走过去再读数。

## 四种地形

| 地形 | 判据 | 做法 |
|---|---|---|
| 山脚 | 旁边是 stone、上方净空够 | `dig_area` 往里挖 3 格，门口留 1×2 |
| 平地 | 表面 grass_block 或 dirt，四面开阔 | `fill` 砌 3×3×3 外壳，`hollow: true` |
| 树上 | 树干粗、离地 4 格以上 | 平台加围栏，`place_many` 铺地板 |
| 水边 | `extras.wide.water` 大于 0 且岸上有平地 | 退后 2 格建，别贴水面 |

水面和岩浆边缘不适合长期住：`place` 在液体格上放不下，脚下的水还会把火把冲掉。

## 门口朝向

门要开在背风面，也就是不朝开阔方向。`dig_area` 挖洞时用 1×2 的开口，`fill` 砌房时留一格空。

`state.position` 与门的相对方位决定了逃跑路线：门开在被怪包围的反面，出门就能往远处跑。

## 需要避开的选址

| 情况 | 原因 |
|---|---|
| 岩浆 8 格内 | 挖穿岩壁会灌进来 |
| 水面正上方 | `place` 放不下方块，火把也会灭 |
| 悬崖边 | 后退一步就掉下去 |
| 出生点正上方 | 重生时撞进墙里 |
| 村庄中央 | 铁傀儡会挡路，村民开门引怪 |

## 与过夜的关系

选址在白天做，天黑前必须建好。`dusk` 事件到 `daytime` 转 false 之间约一分钟，不够从零盖房。

临时过夜看 `night` 那一份，长期据点按上面的判据挑。
