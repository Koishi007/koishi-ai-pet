# 液体：装桶、倒桶与灌溉

## 装桶

两步：`find_blocks` 拿坐标，`use` 装成桶。取岩浆把 `water` 换成 `lava`。

`find_blocks({block:'water'})` 的 `positions` 里液体行带 `source` 与 `level`：`level=0` 是源头，`1` 到 `7` 是流水，`8` 是下落水。只有源头能装满桶，挑 `source:true` 的那一行。手上要拿空桶 `bucket`，没有先 `equip({item:'bucket'})`；桶的合成见 `craft`。

```js
const found = await bot.find_blocks({ block: 'water', count: 8, maxDistance: 32 });
const source = found.positions.find((row) => row.source);
if (!source) throw new Error('32 格内没有水源');
await bot.equip({ item: 'bucket' });
const got = await bot.use({ position: source.position });
```

| code | 触发条件 | 处置方式 |
|---|---|---|
| `not_source` | 坐标上是流水 | 换 `source:true` 的坐标 |
| `item_missing` | 手上不是空桶 | `equip({item:'bucket'})`；没有桶先用 3 个铁锭 `craft` |
| `fill_failed` | 用桶后背包未出现满桶 | 确认目标是源头且上方无遮挡 |

成功时 `action` 为 `liquid`，返回 `item`、`count`、`liquid` 与源头 `position`。气泡柱是 `bubble_column`，不在 `water` 结果里。

## 倒桶

手上是装满的桶，`use` 就按桶里的东西倒；不给坐标时倒在自己朝前那一格，给了坐标就倒在那一格。

| 手上的桶 | 倒出来 | 判成功的依据 |
|---|---|---|
| `water_bucket`、`lava_bucket`、`powder_snow_bucket` | 落点生成 `water`、`lava`、`powder_snow` | 落点方块变成对应名字 |
| `cod_bucket` 等六种鱼桶 | 放出对应生物 | 落点 4 格内出现该实体 |
| `milk_bucket` | 自己喝掉，不放进世界 | 背包里少一个 |

落点必须是空气，被别的方块占着会报 `occupied`，先 `dig` 挖开；落点已是同种液体时直接算成，不重复倒。倒液体走视线射线，视线被挡或距离超过 4 格都会报 `pour_failed`，回执里带那一格实际是什么、手上还拿着什么。

| code | 处置方式 |
|---|---|
| `occupied` | 先 `dig` 挖开那格，或换一格 |
| `not_water` | 鱼桶只能对着水倒 |
| `pour_failed` | 确认视线没被挡、距离在 4 格内，换一格再倒 |

## 灌溉

灌溉把水坑坐标写进 `sow` 的 `water`，由它挖开那格再倒水，见 `farm`。`sow` 走的就是上面这套倒桶实现。