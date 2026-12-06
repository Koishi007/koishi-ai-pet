# 农业：开垦、引水、播种与收割

## 顺序

| 步 | 动作 | 前提 |
|---|---|---|
| 1 | `find_block({block:'grass_block', maxDistance:16})` | 给出草地方块坐标 |
| 2 | `till` | 4 格内有上方空的草方块或土，手上有锄头 |
| 3 | 引水 | 开垦处 4 格内有水源，无水时小麦不长 |
| 4 | `plant({item:'wheat_seeds'})` | 4 格内有空着的耕地 |
| 5 | `harvest` | 作物 age 到顶或差一级 |

`till` 与 `plant` 的作用半径都是 4 格，一次处理一格，多格由循环处理。

`harvest` 收完会顺手捡起掉落的作物与种子，不用再单独调 `pickup`。

## 引水

`take_liquid({liquid:'water'})` 就近找水源并装成 `water_bucket`，再用 `place` 放到田边。

只有源头能装满桶，流动的液体装不上，回执是 `not_source`。

## 动物

`breed` 需要两只同类动物与对口食物：牛、羊用 `wheat`，鸡用 `wheat_seeds`，猪用 `carrot`。

## 催熟

`bonemeal` 催熟 8 格内没熟的作物，一次最多 16 个骨粉；骨粉耗尽后作物按自然速度生长。
