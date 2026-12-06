# 骑乘：上下载具、座位数与骑乘时的动作

## 载具与座位

| 载具 | 座位 |
|---|---|
| 船、木筏、箱子船 | 2 |
| 骆驼 | 2 |
| 矿车、马、驴、骡、羊驼、猪、炽足兽 | 1 |

`mount(name?)` 找 8 格内的载具，没有就扩到 32 格，走到 3 格内再坐上去；`name` 可写 `boat`、`minecart`、`horse`，不写就找最近的载具。载具满员会在走过去之前报错。

`dismount()` 从当前载具下来。两个动作都要等服务器回执，3 秒没确认按失败报。

## 骑乘时能做什么

| 可以直接做 | 会先下车 |
|---|---|
| `fish`、`attack`、`dig`、`place`、`craft`、`equip`、`eat`、`state`、`chat`、`look`、`wait` | `goto`、`goto_block`、`explore`、`follow`、`collect`、`pillar`、`fill`、`dig_area`、`place_many`、`container`、`smelt`、`take_liquid`、`give_to_player`、`pickup`、`breed`、`sleep`、`read_sign` |

右列动作在脚本里执行前会自动下车，不需要先写 `dismount()`。

## 移动与限制

载具没有驾驶动作：`mount` 只负责坐上去，不会开船、骑马或推矿车。要移动先 `dismount()`，再用 `goto` 走。

骑乘时 `attack` 的索敌范围是 16 格、近战距离 4 格；目标超出 4 格会尝试走近，骑乘状态下走不动，先下来再追。

`fish` 找 5x5、深 2 的静止水域。在船上时，水域在 4 格内直接抛竿；水域太远会报「船离合格水域 N 格」，不会先尝试上岸。

猪、炽足兽要有鞍，马要先驯服。`mount` 只发一次交互，没鞍或没驯服时坐不上去，3 秒后报「没能坐上」。

当前载具看 `state.vehicle` 或 `env_snapshot.agent.vehicle`，不在载具上是 `null`。
