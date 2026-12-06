# 骑乘：上下载具、座位数与骑乘时的动作

## 载具与座位

| 载具 | 座位数 |
|---|---|
| 船、木筏、箱子船、骆驼 | 2 |
| 矿车、马、驴、骡、羊驼、猪、炽足兽 | 1 |

`mount(name?)` 先找 8 格内载具，没有再扩到 32 格，走到 3 格内坐上去；`name` 可传 `boat`、`minecart`、`horse` 等，省略则找最近可用载具。满员时在走过去前报错。

`dismount()` 下车。上下车都要等服务器确认，3 秒未确认按失败报出。

## 骑乘时的动作

| 可直接做 | 执行前自动下车 |
|---|---|
| `fish`、`attack`、`dig`、`place`、`craft`、`equip`、`eat`、`state`、`chat`、`look`、`look_at`、`wait`、`sow`、`bonemeal` | `goto`、`goto_block`、`explore`、`follow`、`collect`、`pillar`、`fill`、`dig_area`、`place_many`、`container`、`smelt`、`take_liquid`、`give_to_player`、`pickup`、`breed`、`sleep`、`read_sign` |

右列动作在脚本里触发前自动下车，不用手写 `dismount()`。

## 移动与限制

`mount` 只负责坐上去，不会驾驶移动；要移动先 `dismount()` 再 `goto`。

骑乘时 `attack` 索敌 16 格、近战 4 格；目标超出 4 格时在骑乘状态下走不动，需先下车追击。

`fish` 找 5×5、深 2 的静止水域。在船上时水域在 4 格内可直接抛竿，太远报“船离合格水域 N 格，先划过去或下船”。

猪和炽足兽要有鞍，马要先驯服，不满足时 3 秒后报“没能坐上”。当前载具看 `state.vehicle`，未骑乘为 `null`。

`goto`、`explore` 与 `follow` 的用法见 `travel`，鞍与工具的合成见 `craft`。
