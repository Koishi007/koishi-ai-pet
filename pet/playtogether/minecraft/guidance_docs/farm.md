# 农业：开垦、引水、播种与收割

## 耕种

从零开新地可直接调 `sow({seed:'wheat_seeds'})`，把找地、锄开和种下合为一步。成片经营或维护现有农田按下面流程操作：

| 步 | 动作 | 前提 |
|---|---|---|
| 1 | `find_block({block:'grass_block', maxDistance:16})` | 找草方块或泥土坐标 |
| 2 | `till` | 4 格内有上方空的草方块或土，手上有锄头 |
| 3 | 引水 | 开垦处 4 格内有水源，无水时耕地退化、作物难长 |
| 4 | `plant({item:'wheat_seeds'})` | 4 格内有空耕地，也可传指定坐标 |
| 5 | `harvest` | 16 格内有成熟或差一级熟的作物，收完自动捡掉落物 |

`till` 和 `plant` 半径均为 4 格，一次 1 格，多格需循环。支持 `wheat_seeds`、`carrot`、`potato` 和 `beetroot_seeds`，传作物方块名会自动换算成种子。

## 引水、催熟与养殖

- 引水：`take_liquid({liquid:'water'})` 找水源装成 `water_bucket`，再用 `place` 放到田边；只有 `level` 为 0 的源头能装满，流动水报 `not_source`。
- 催熟：`bonemeal` 催熟 8 格内未熟作物，默认 3 个骨粉、单次最多 16 个；耗尽后按自然速度生长。
- 繁殖：`breed` 需要 8 格内有两只同类动物和对应食物：牛、羊、羊驼用 `wheat`，猪、兔用 `carrot`，鸡用 `wheat_seeds`，马、驴用 `golden_apple`。
