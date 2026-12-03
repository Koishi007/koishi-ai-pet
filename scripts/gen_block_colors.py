#!/usr/bin/env python3
"""按客户端 jar 的方块纹理生成渲染用取色表。

用法：
    python scripts/gen_block_colors.py --jar "<版本目录>/<版本>.jar"

输出 pet/playtogether/minecraft/block_colors.json：方块名 -> 纹理平均色。
方块名清单取自 game-bridge 的 minecraft-data，纹理取自 jar 的 textures/。
"""

import argparse
import io
import json
import sys
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "pet" / "playtogether" / "minecraft" / "block_colors.json"
DEFAULT_BLOCKS = (ROOT / "game-bridge" / "node_modules" / "minecraft-data"
                  / "minecraft-data" / "data" / "pc" / "26.1" / "blocks.json")
TEXTURE_ROOT = "assets/minecraft/textures/"

# 生物群系着色的方块，纹理本身是灰度，颜色由 tint 决定；取平原群系的定值
GRASS_TINT = (145, 189, 89)
FOLIAGE_TINT = (119, 171, 47)
SPRUCE_TINT = (97, 153, 97)
BIRCH_TINT = (128, 167, 85)
WATER_TINT = (63, 118, 228)
REDSTONE_TINT = (255, 60, 60)
TINT = {
    "grass_block": GRASS_TINT, "short_grass": GRASS_TINT, "tall_grass": GRASS_TINT,
    "fern": GRASS_TINT, "large_fern": GRASS_TINT, "sugar_cane": GRASS_TINT,
    "bush": GRASS_TINT, "vine": FOLIAGE_TINT, "lily_pad": FOLIAGE_TINT,
    "water": WATER_TINT, "water_cauldron": WATER_TINT, "bubble_column": WATER_TINT,
    "redstone_wire": REDSTONE_TINT,
}
TINT_LEAVES = {"spruce_leaves": SPRUCE_TINT, "birch_leaves": BIRCH_TINT}
# 灰度判定阈值：只有接近无彩的纹理才当作着色遮罩
TINT_GRAY_SPAN = 12

# 纹理名与方块名不同名的后缀候选，按优先级取第一个存在的
SUFFIXES = ("", "_top", "_side", "_front", "_still", "_0", "_bottom", "_end")
SHAPES = ("_wall_hanging_sign", "_hanging_sign", "_pressure_plate", "_fence_gate",
          "_wall_sign", "_trapdoor", "_stairs", "_slab", "_wall", "_fence", "_door",
          "_button", "_carpet", "_pane", "_bars", "_sign")
CROPS = ("wheat", "carrots", "potatoes", "beetroots", "torchflower_crop")
# 不可见或只以实体形式渲染的方块，不写入取色表
SKIP = {"barrier", "light", "structure_void", "moving_piston", "piston_head",
        "end_gateway", "end_portal", "test_block", "test_instance_block",
        "skeleton_skull", "wither_skeleton_skull", "zombie_head", "creeper_head",
        "player_head", "dragon_head", "piglin_head",
        "skeleton_wall_skull", "wither_skeleton_wall_skull", "zombie_wall_head",
        "creeper_wall_head", "player_wall_head", "dragon_wall_head", "piglin_wall_head"}
# 名字对不上的固定映射，值为 textures/ 下的相对路径
FIXED = {
    "chest": "entity/chest/normal",
    "trapped_chest": "entity/chest/trapped",
    "ender_chest": "entity/chest/ender",
    "smooth_quartz": "block/quartz_block_top",
    "smooth_sandstone": "block/sandstone_top",
    "smooth_red_sandstone": "block/red_sandstone_top",
    "petrified_oak": "block/oak_planks",
    "magma_block": "block/magma",
    "snow_block": "block/snow",
    "cocoa": "block/cocoa_stage2",
    "nether_wart": "block/nether_wart_stage2",
    "sweet_berry_bush": "block/sweet_berry_bush_stage3",
    "pointed_dripstone": "block/pointed_dripstone_up_tip",
    "decorated_pot": "block/terracotta",
    "sniffer_egg": "block/sniffer_egg_not_cracked_top",
    "heavy_weighted_pressure_plate": "block/iron_block",
    "light_weighted_pressure_plate": "block/gold_block",
    "sticky_piston": "block/piston_top_sticky",
    "bamboo": "block/bamboo_stalk",
    "bamboo_sapling": "block/bamboo_stalk",
    "lava_cauldron": "block/lava_still",
    "water_cauldron": "block/water_still",
    "powder_snow_cauldron": "block/powder_snow",
    "candle_cake": "block/cake_top",
    "campfire": "block/campfire_log",
    "soul_campfire": "block/soul_campfire_log_lit",
    "bubble_column": "block/water_still",
    "dried_kelp_block": "block/dried_kelp_top",
    "pitcher_plant": "block/pitcher_crop_top",
    "redstone_wire": "block/redstone_dust_dot",
    "wall_torch": "block/torch",
    "dried_ghast": "block/dried_ghast_hydration_0_north",
}


def load_names(path: Path) -> list[str]:
    blocks = json.loads(path.read_text(encoding="utf-8"))
    return sorted({b["name"] for b in blocks
                   if b.get("name") and b["name"] not in ("air", "cave_air", "void_air")})


def texture_index(jar: zipfile.ZipFile) -> dict[str, str]:
    """textures/ 下所有 png 的相对路径集合，键为去掉前缀与扩展名的路径。"""
    return {entry[len(TEXTURE_ROOT):-len(".png")]: entry
            for entry in jar.namelist()
            if entry.startswith(TEXTURE_ROOT) and entry.endswith(".png")}


def pick(index: dict[str, str], *candidates: str) -> str | None:
    for candidate in candidates:
        if not candidate:
            continue
        for suffix in SUFFIXES:
            key = f"block/{candidate}{suffix}"
            if key in index:
                return key
    return None


def resolve(name: str, index: dict[str, str]) -> str | None:
    if name in SKIP:
        return None
    if name in FIXED:
        return FIXED[name]
    if name.endswith(("_banner", "_wall_banner")):
        color = name[: -len("_wall_banner" if name.endswith("_wall_banner") else "_banner")]
        return pick(index, f"{color}_wool")
    if name.endswith("_bed"):
        key = f"entity/bed/{name[: -len('_bed')]}"
        return key if key in index else None
    if name.endswith("copper_chest"):
        return "entity/chest/copper" if "entity/chest/copper" in index else None
    if name.endswith("copper_golem_statue"):
        return ("entity/copper_golem/copper_golem"
                if "entity/copper_golem/copper_golem" in index else None)
    hit = pick(index, name)
    if hit:
        return hit
    if name.startswith("waxed_"):
        return resolve(name[len("waxed_"):], index)
    if name.startswith("infested_"):
        return resolve(name[len("infested_"):], index)
    if name.endswith("_wall_torch"):
        return pick(index, name[: -len("_wall_torch")] + "_torch")
    if name.endswith("_wall_fan"):
        return pick(index, name[: -len("_wall_fan")] + "_fan")
    if name.startswith("potted_"):
        return pick(index, name[len("potted_"):], "flower_pot")
    if name in CROPS:
        return pick(index, f"{name}_stage0")
    if name.endswith("_candle_cake"):
        return pick(index, name[: -len("_cake")], "candle")
    if name.endswith("_wood"):
        return pick(index, name[: -len("_wood")] + "_log")
    if name.endswith("_hyphae"):
        return pick(index, name[: -len("_hyphae")] + "_stem")
    base = name
    for suffix in SHAPES:
        if base.endswith(suffix):
            base = base[: -len(suffix)]
            break
    if base != name:
        fixed = FIXED.get(base)
        if fixed and fixed in index:
            return fixed
        return pick(index, base, f"{base}_planks", f"{base}_wool",
                    f"{base}_block", f"{base}_log", f"{base}s")
    return None


def average_color(jar: zipfile.ZipFile, entry: str) -> list[int] | None:
    """纹理平均色；动画图的竖向多帧只取第一帧，全透明像素不计入。"""
    with jar.open(entry) as handle:
        image = Image.open(io.BytesIO(handle.read())).convert("RGBA")
    side = min(image.width, image.height)
    pixels = np.asarray(image.crop((0, 0, side, side)), dtype=np.float64)
    mask = pixels[..., 3] > 128
    if not mask.any():
        return None
    rgb = pixels[..., :3][mask].mean(axis=0)
    return [int(round(value)) for value in rgb]


def tint_for(name: str) -> tuple | None:
    if name in TINT:
        return TINT[name]
    if name.endswith("_leaves"):
        return TINT_LEAVES.get(name, FOLIAGE_TINT)
    return None


def apply_tint(color: list[int], tint: tuple) -> list[int]:
    return [min(255, round(value * scale / 255)) for value, scale in zip(color, tint)]


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="按客户端 jar 纹理生成方块取色表")
    parser.add_argument("--jar", required=True, help="客户端版本 jar 路径")
    parser.add_argument("--blocks", default=str(DEFAULT_BLOCKS),
                        help="minecraft-data 的 blocks.json")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="输出 json 路径")
    args = parser.parse_args(argv)

    jar_path, blocks_path = Path(args.jar), Path(args.blocks)
    if not jar_path.is_file():
        print(f"找不到 jar：{jar_path}", file=sys.stderr)
        return 1
    if not blocks_path.is_file():
        print(f"找不到方块清单：{blocks_path}，用 --blocks 指定", file=sys.stderr)
        return 1

    names = load_names(blocks_path)
    colors, missed = {}, []
    with zipfile.ZipFile(jar_path) as jar:
        index = texture_index(jar)
        for name in names:
            key = resolve(name, index)
            color = average_color(jar, index[key]) if key in index else None
            tint = tint_for(name)
            if color is not None and tint and max(color) - min(color) < TINT_GRAY_SPAN:
                color = apply_tint(color, tint)
            if color is None:
                if name not in SKIP:
                    missed.append(name)
            else:
                colors[name] = color

    payload = {"jar": jar_path.name, "blocks": blocks_path.parent.name, "colors": colors}
    Path(args.out).write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        encoding="utf-8")
    print(f"写入 {args.out}：{len(colors)}/{len(names)} 个方块")
    if missed:
        print(f"未匹配 {len(missed)}：{'、'.join(missed[:20])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
