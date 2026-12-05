# 赶路：四种走法

| 目标 | op |
|---|---|
| 已知坐标 | `goto({x,y,z})` |
| 已知某种方块的最近一个 | `goto_block({block:'crafting_table'})` |
| 不确定方向 | `explore({distance:64})` |
| 跟着玩家 | `follow({name:'Yearn4Kiss'})`，`stop_follow` 结束 |

## 走不到的情况

- 回执写「寻路超时」或「卡住」时，换一个目标点，或先挖通挡路的方块。
- 目标在高处时 `pillar` 垫上去，或绕坡。
- 目标在水下或岩浆边时，代价通常大于收益。

`follow` 是阻塞调用：一直跑到对方离开视野或被取消。边走边做别的场景，跟一段后 `stop_follow` 收尾。
