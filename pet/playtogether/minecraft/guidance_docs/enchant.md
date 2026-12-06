# 附魔：附魔台布置与附魔流程

## 台子布置

5×5 的范围里边框放书架，附魔台在正中：

```text
B B B B B
B . . . B
B . E . B
B . . . B
B B B B B
```

`B` 是书架，`E` 是附魔台，`.` 是空气。

书架与附魔台之间必须空着，对角线中间的格子有方块挡着，那个书架就不算数。书架可以放在附魔台同层，也可以放上一层，两层都摆能覆盖更多位置。

边框 16 个书架全部有效，生效 15 个就封顶，三档最高到 30 级。周围一个书架都没有时只剩 8 级以下的两档。

## 材料

| 物品 | 配方 | 16 个书架要的量 |
|---|---|---|
| `enchanting_table` | 4 个 `obsidian`、2 个 `diamond`、1 本 `book` | 1 个 |
| `bookshelf` | 6 块 `oak_planks`、3 本 `book` | 16 个 |
| `book` | 3 张 `paper`、1 张 `leather` | 48 本 |
| `paper` | 3 个 `sugar_cane` | 144 张 |

合计 96 块木板、48 张皮革、432 个甘蔗。皮革从牛、马、羊驼身上打，甘蔗在水边长。

15 个书架就到上限，少备一个书架的料也能有 30 级。

## 摆放

站在要放附魔台的那一格，先围书架，再让开一格放台子。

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
    await bot.place({ x: x + dx, y, z: z + dz, block: 'bookshelf' });
    placed += 1;
  } catch (e) { log(`书架 (${x + dx}, ${z + dz})：${e.message}`); }
}
// 站的那格要空出来给附魔台，先挪到中间 3×3 的另一格
await bot.goto({ x: x + 1, y, z: z + 1 });
try { await bot.place({ x, y, z, block: 'enchanting_table' }); }
catch (e) { log(`附魔台：${e.message}`); }
return `书架 ${placed}/${cells.length} 格就位`;
```

`place` 放不进自己站的那格，脚本先走到 `(x+1, z+1)` 再放附魔台。地面不平整时按实际落差分两三层铺，书架与附魔台的高度差不能超过 1 格。

## 附魔

`enchant` 三档的经验要求与消耗：

| 档位 | `choice` | 经验等级 | 青金石 |
|---|---|---|---|
| 第一档 | `0` | 1 到 10 | 1 |
| 第二档 | `1` | 1 到 21 | 2 |
| 第三档 | `2` | 1 到 30 | 3 |

消耗的经验等级等于该档显示的等级，等级不够无法选择对应档位。

等级随书架数量上升。一个书架都没有时三档都在 8 级以下，摆满 15 个书架后第一档到 10 级、第二档到 21 级、第三档稳定在 30 级。

不传 `choice` 时自动挑等级最高的一档，回执里带三个选项各自的等级与附魔名。三档都是 `-1` 表示经验或青金石不够，先去打怪或烧炼攒等级。

附魔台与书架的材料靠 `craft`，经验从夜间打怪来，见 `fight`；黑曜石与钻石的来源见 `mine`。