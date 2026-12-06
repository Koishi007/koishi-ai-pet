# 合成与熔炼：缺料与工作台

## 合成

| 步 | op | 回执说明 |
|---|---|---|
| 查原料 | `recipe({item:'stone_axe'})` | 返回原料、数量和是否要工作台，缺料写成“缺 X×N（现有 M）” |
| 补原料 | `collect`、`dig` 或 `craft` 中间产物 | 缺哪种补哪种 |
| 合成 | `craft` | 自动找 32 格内工作台，没有就把背包里的放下，有木板也会先合成再放 |

材料不足时回执会写明缺哪种、缺多少。

## 熔炼

`smelt({item:'iron_ore', count:2})` 找 32 格内熔炉，没有时报“附近没有熔炉”。8 个圆石 `craft({item:'furnace'})` 得熔炉，放到地上可用。

至少烧出 1 个后停下时，`stopped` 说明原因：

| stopped | 含义 | 后续 |
|---|---|---|
| `done` | 烧够数量 | 无 |
| `fuel_out` | 燃料先烧完 | 补燃料再调 `smelt`，炉里剩料接着烧 |
| `timeout` | 到脚本时限 | 已烧好的已取回，再调一次收尾 |

1 个都没烧出就熄火或超时时直接报错，返回 `out_of_fuel` 或 `smelt_timeout`。

`fuelSource` 说明燃料来源：`added` 为本次投入、`carried` 为沿用余火、`in_slot` 为燃料槽原有。`fuelLeft` 为剩余秒数，0 表示烧完即停。

### 熔炉状态

燃料点燃后即离开燃料槽，查看熔炉要传入熔炉坐标调 `container`，不能省坐标：

| 字段 | 判断依据 |
|---|---|
| `burning` | `true` 表示还在烧；`false` 且 `input` 非空表示缺燃料 |
| `fuelSeconds` | 剩余燃烧秒数 |
| `input`、`fuel` | 输入槽和燃料槽当前内容 |

烧到一半停下时，`input` 有料且 `burning` 为 `false`，补燃料可继续烧完。

## 常见链

原木 → `oak_planks` → `stick` → `crafting_table` → `wooden_pickaxe`、`stone_pickaxe` → `stone_axe`。

矿石来源见 `mine`，做出来的东西怎么分装见 `store`。
