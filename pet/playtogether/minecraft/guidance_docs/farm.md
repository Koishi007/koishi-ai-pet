# 农业：农田、引水与养殖

## 农田尺寸

水源的湿润范围是水平 4 格，一格水能覆盖 9×9 的耕地。超出这个范围的耕地退化成干土，作物停止生长。

| 规模 | 布局 | 作物格数 |
|---|---|---|
| 3×3 | 正中一格水 | 8 |
| 5×5 | 正中一格水 | 24 |
| 9×9 | 正中一格水 | 80 |

选址判据三条：地面是 `grass_block` 或 `dirt`，中心 3×3 能站人，8 格内没有岩浆与流动水。能站人看当前状态「周边」行的 `可通行 N/M`，它只覆盖周围 2 格，远处的候选点先 `goto` 过去再读一次。

## 开垦与播种

`till`、`sow`、`plant` 的位置全部由调用方给，不自己找地。先把脚下的地面读出来，再按相对坐标划范围：

```js
const s = await bot.state({});
const x = Math.floor(s.position.x);
const y = Math.floor(s.position.y) - 1;   // 脚下那块方块的 y
const z = Math.floor(s.position.z);
const face = await bot.scan_area({
  x1: x - 4, y1: y, z1: z - 4,
  x2: x + 4, y2: y, z2: z + 4,
  layout: { axis: 'y', at: [y] },
});
return face.layout.rows.join('\n');
```

`area` 只写平面四边，纵向取脚下那块方块往下 3 格到往上 4 格：

```js
const s = await bot.state({});
const x = Math.floor(s.position.x);
const y = Math.floor(s.position.y) - 1;
const z = Math.floor(s.position.z);
const done = await bot.sow({
  area: { x1: x - 4, z1: z - 4, x2: x + 4, z2: z + 4 },
  seed: 'wheat_seeds',
  skip: [{ x: x + 1, y, z }],
  water: [{ x: x + 2, y, z }],
});
return done.headline;
```

| 参数 | 说明 |
|---|---|
| `area` | 只写 `x1`、`z1`、`x2`、`z2`；纵向以脚下那块方块为基准，往下 3 格到往上 4 格 |
| `cells` | 要种的坐标 `[{x,y,z}]`；给了就不看 `area` |
| `water` | 要放水的格 `[{x,y,z}]`；先挖开那格再倒水，自动排除在种植范围外；背包没有 `water_bucket` 只记失败 |
| `skip` | 区域里留空的格，写地面方块自己的坐标 |

每一列从上往下找第一块草方块、土或耕地。上方是 `short_grass`、`tall_grass` 这类草，先破坏草再锄地；上方压着别的方块，这一格跳过。

一次最多做 64 格，剩下的坐标在回执 `rest` 里，照着再调一次。回执给 `planted`、`tilled`、`water`、`skipped`；`skipped` 里每格带 `reason`。

`till` 收同一套 `area`、`cells`、`skip`，只锄地不播种：

```js
const s = await bot.state({});
const x = Math.floor(s.position.x);
const z = Math.floor(s.position.z);
const opened = await bot.till({
  area: { x1: x - 4, z1: z - 4, x2: x + 4, z2: z + 4 },
});
return opened.headline;
```

已经是耕地的格算进 `already`，不再锄一次；回执给 `tilled`、`already`、`skipped`、`rest`。

## 引水

水坑坐标写进 `sow` 的 `water`。它挖掉那格，装上 `water_bucket` 对着坑底倒水，回执的 `water` 给 `placed` 与 `failed`。没有水桶只进 `failed`，不拦播种；缺桶先按 `liquid` 主题用 `find_blocks` 加 `use` 装一只。

只有 `level` 为 0 的源头能装满，流动水报 `not_source`。水面不挡走路。取液体与装桶的细节见 `liquid`。

## 播种与收割

| 动作 | op | 范围与前提 |
|---|---|---|
| 开垦 | `till` | 区域或坐标，见上；只锄地不播种 |
| 整片播种 | `sow` | 区域或坐标，见上；清草、锄地、播种一起做 |
| 补种 | `plant({item:'wheat_seeds', cells:[{x,y,z}]})` | 区域或坐标，见上；只认已有耕地，草方块与土不种 |
| 催熟 | `bonemeal` | 8 格内未熟作物，默认 3 个骨粉，单次最多 16 |
| 收割 | `harvest` | 16 格内成熟或差一级熟的作物，收完自动捡掉落物；捡不起来时回执写明还剩几件 |

`plant` 支持 `wheat_seeds`、`carrot`、`potato`、`beetroot_seeds`，传作物方块名会自动换算成种子。它只补种已有耕地，回执给 `planted`、`skipped`、`rest`；要把土开成田用 `till` 或 `sow`。

## 圈养

`breed` 要求 8 格内有两只同类动物，围栏边长不超过 7 格，动物才散不出这个范围。

| 步 | 动作 |
|---|---|
| 1 | 以两只动物的位置为中心围 5×5 栅栏，边框 16 格 |
| 2 | 开口处用 `place({x, y, z, block:'oak_fence_gate'})` 换成栅栏门 |
| 3 | 进出用 `use({x, y, z})` 开关门 |

```js
const s = await bot.state({});
const x = Math.floor(s.position.x);
const y = Math.floor(s.position.y);
const z = Math.floor(s.position.z);
const cells = [];
for (let d = -1; d <= 1; d += 1) {
  cells.push([d, -2], [d, 2], [-2, d], [2, d]);
}
cells.push([-2, -2], [2, -2], [-2, 2], [2, 2]);
let placed = 0;
for (const [dx, dz] of cells) {
  try {
    await bot.place({ x: x + dx, y, z: z + dz, block: 'oak_fence' });
    placed += 1;
  } catch (e) { log(`(${x + dx}, ${z + dz}) 放不下：${e.message}`); }
}
return `围栏 ${placed}/${cells.length} 格`;
```

栅栏高 1 格，动物跳不出来。门开着时动物会挤出来。

## 引动物进圈

手持对口食物时，附近的同类动物会朝自己走过来。围栏先留一面开口，引进去再补。

| 步 | 动作 |
|---|---|
| 1 | 围三面栅栏，留一面开口 |
| 2 | `equip({item:'wheat'})` 拿对口食物，食物与繁殖用的一致 |
| 3 | `goto` 走到动物旁，再往围栏里走，动物会跟着 |
| 4 | 动物进圈后 `place` 补上开口那几格 |

`breed` 只喂身边 8 格内的动物，不会让它们跟着走，引路要单独做。动物离得远时先 `goto` 到它身边再折返，一次引一只。

## 剪羊毛与挤奶

| 动作 | 前提 | 调用 |
|---|---|---|
| 剪羊毛 | 手上拿 `shears` | `use({name:'sheep'})` |
| 挤牛奶 | 手上拿 `bucket` | `use({name:'cow'})` |
| 取蘑菇煲 | 手上拿 `bowl`，对象是哞菇 | `use({name:'mooshroom'})` |

`use` 按名字找 32 格内最近的一只实体，先走到 4.5 格内再右键；动物会走动，走完按新位置再取一次。走不过去时回执写明坐标与原因，垂直落差大的还会指明用 `pillar` 还是逐格挖通。手上没拿对东西时右键不报错，也不会有产出。

剪刀要 2 个铁锭 `craft({item:'shears'})`，桶要 3 个铁锭 `craft({item:'bucket'})`。挤一次奶消耗一个空桶，得到 `milk_bucket`。

牛奶清掉身上全部状态效果，力量、速度这些正面效果也一起清掉。把 `milk_bucket` 拿在手上调 `use()` 喝。

## 繁殖

`breed` 需要 8 格内有两只同类动物和对口食物，一次喂两只：

| 动物 | 食物 |
|---|---|
| 牛、绵羊、羊驼 | `wheat` |
| 猪、兔子 | `carrot` |
| 鸡 | `wheat_seeds` |
| 马、驴 | `golden_apple` |

单独喂一只用 `use({name:'cow'})`，与剪毛、挤奶是同一个入口，按名字找 32 格内最近的一只。