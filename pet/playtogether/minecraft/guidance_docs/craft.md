# 合成与熔炼：缺料与工作台

## 合成

| 步 | op | 回执 |
|---|---|---|
| 查原料 | `recipe({item:'stone_axe'})` | 原料、数量与是否需要工作台；缺料写成「缺 X×N（现有 M）」 |
| 补原料 | `collect`、`dig` 或中间产物的 `craft` | 同上 |
| 合成 | `craft` | 自动使用最近的工作台，附近没有时背包里的会放下来 |

材料不足时回执写明缺哪种、缺多少。

## 熔炼

`smelt({item:'iron_ore', count:2})` 需要熔炉，附近没有时回执写「附近没有熔炉」。

8 个圆石 `craft({item:'furnace'})` 得到一个熔炉，放到地上之后可以熔炼。

| stopped | 含义 | 后续 |
|---|---|---|
| `done` | 烧够了 | — |
| `fuel_out` | 燃料先烧完 | 补燃料后再调 `smelt`，炉里的料接着烧 |
| `timeout` | 到脚本时限 | 已烧好的已取回，剩下的再调一次 |

`fuelSource` 说明这次烧的燃料从哪来：`added` 本次投的、`carried` 炉里本来在烧、
`in_slot` 燃料槽里还有。`fuelLeft` 是炉里还剩几秒燃料，0 表示烧完就停。

### 熔炉状态

燃料在点着瞬间就离开燃料槽，物品列表看不出还在不在烧，靠 `container` 的字段判断：

| 字段 | 判断依据 |
|---|---|
| `burning` | true 表示还在烧；false 且 `input` 非空表示缺燃料 |
| `fuelSeconds` | 剩余燃烧秒数 |
| `input` / `fuel` | 输入槽与燃料槽各自的内容 |

烧到一半停下时 `input` 里还有料、`burning` 为 false，此时补燃料能续上，料不会白费。

## 常见链

原木 → 木板（`oak_planks`）→ 木棍（`stick`）→ 工作台（`crafting_table`）→ 木镐、石镐 → 石斧。
