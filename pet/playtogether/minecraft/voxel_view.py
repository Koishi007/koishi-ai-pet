"""第一人称体素视图：DDA 射线遍历把桥端的方块快照渲染成 RGB 图。"""

import base64
import functools
import io
import json
import math
import zlib
from pathlib import Path

import numpy as np
from PIL import Image

WIDTH = 320
HEIGHT = 180
FOV_DEG = 90.0
MAX_DIST = 32.0

AIR = 0
UNKNOWN = 65535

_SKY = (150, 190, 235)
_FOG = (168, 196, 222)
_UNKNOWN_COLOR = (110, 110, 115)

_FULL_BOX = ((0.0, 0.0, 0.0, 1.0, 1.0, 1.0),)

# 方块平均色取自客户端纹理；表外方块由后缀规则与 crc32 兜底


@functools.lru_cache(maxsize=1)
def _load_colors() -> dict:
    """读取取色表；文件缺失或损坏时返回空表，由后缀规则与 crc32 兜底。"""
    try:
        data = json.loads(Path(__file__).with_name("block_colors.json")
                          .read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    colors = data.get("colors")
    if not isinstance(colors, dict):
        return {}
    return {name: tuple(int(channel) for channel in rgb[:3])
            for name, rgb in colors.items()
            if isinstance(rgb, list) and len(rgb) >= 3}


_SUFFIX_COLORS = (
    ("_leaves", (55, 115, 40)), ("_log", (95, 75, 45)),
    ("_wood", (95, 75, 45)), ("_planks", (160, 130, 80)),
    ("_ore", (120, 120, 120)), ("_wool", (200, 200, 200)),
    ("_concrete", (150, 150, 150)), ("_terracotta", (150, 95, 70)),
    ("_glass", (200, 220, 235)), ("_door", (140, 110, 65)),
    ("_sapling", (70, 120, 50)),
)


def _color_of(name: str) -> tuple:
    """方块名取平均色；表外按后缀归类，再不行用名字的 crc32 定一个稳定色。"""
    colors = _load_colors()
    if name in colors:
        return colors[name]
    for suffix, color in _SUFFIX_COLORS:
        if name.endswith(suffix):
            return color
    h = zlib.crc32(name.encode("utf-8"))
    return (60 + h % 160, 60 + (h >> 8) % 160, 60 + (h >> 16) % 160)


def color_legend(palette: list) -> str:
    """调色板的名字与颜色对照，供图例说明；air 不列。"""
    parts = []
    for name in palette[1:]:
        r, g, b = _color_of(name)
        parts.append(f"{name}=#{r:02x}{g:02x}{b:02x}")
    return ", ".join(parts)


def _decode(data: dict):
    """快照解码成网格与相机；形状对不上直接抛 ValueError。"""
    size = data["size"]
    sx, sy, sz = int(size["x"]), int(size["y"]), int(size["z"])
    raw = base64.b64decode(data["voxels"])
    arr = np.frombuffer(raw, dtype="<u2")
    if arr.size != sx * sy * sz:
        raise ValueError(f"voxels 长度 {arr.size} 与 size {sx}×{sy}×{sz} 不符")
    grid = arr.reshape(sy, sz, sx)
    origin = np.array([data["origin"][k] for k in ("x", "y", "z")], dtype=np.float64)
    camera = data["camera"]
    eye = np.array([camera["position"][k] for k in ("x", "y", "z")], dtype=np.float64)
    view = np.array([camera["view"][k] for k in ("x", "y", "z")], dtype=np.float64)
    return grid, origin, eye, view


def _decode_shapes(data: dict):
    """调色板下标到形状盒表的映射；快照不带形状时每个方块都按整格算。"""
    palette = data.get("palette") or []
    sets = data.get("shapeSets") or []
    lookup = data.get("shapeOf") or []
    boxes = [np.array(_FULL_BOX, dtype=np.float64)]
    per_palette = []
    for index in range(len(palette)):
        shape_id = lookup[index] if index < len(lookup) else 0
        shapes = sets[shape_id] if 0 <= shape_id < len(sets) else None
        if shapes is None:
            per_palette.append(0)
            continue
        boxes_for_shape = np.array(shapes, dtype=np.float64).reshape(-1, 6)
        per_palette.append(len(boxes))
        boxes.append(boxes_for_shape)
    return boxes, np.array(per_palette, dtype=np.int32)


def _camera_rays(view: np.ndarray, width: int, height: int) -> np.ndarray:
    """每个像素一条单位方向射线，返回 (height*width, 3)。"""
    fwd = view / np.linalg.norm(view)
    up = np.array([0.0, 1.0, 0.0]) if abs(fwd[1]) < 0.99 else np.array([1.0, 0.0, 0.0])
    right = np.cross(fwd, up)
    right /= np.linalg.norm(right)
    true_up = np.cross(right, fwd)
    half = math.tan(math.radians(FOV_DEG) / 2)
    aspect = height / width
    px = ((np.arange(width) + 0.5) / width * 2 - 1) * half
    py = (1 - (np.arange(height) + 0.5) / height * 2) * half * aspect
    dirs = (fwd[None, None, :]
            + px[None, :, None] * right
            + py[:, None, None] * true_up)
    dirs /= np.linalg.norm(dirs, axis=-1, keepdims=True)
    return dirs.reshape(-1, 3)


def _box_hit(p: np.ndarray, d: np.ndarray, boxes: np.ndarray):
    """射线与一格的形状盒求交，返回最近进入距离、入射轴与是否命中。

    `p`、`d` 是 (m, 3) 的射线起点与方向，`boxes` 是 (b, 6) 的形状盒。
    返回 (m,) 的距离与轴、以及 (m,) 的命中掩码；不进任何盒子时掩码为假。
    """
    m = p.shape[0]
    if boxes.shape[0] == 0 or m == 0:
        return (np.full(m, np.inf), np.full(m, -1, dtype=np.int8),
                np.zeros(m, dtype=bool))
    safe = np.abs(d) > 1e-12
    inv = np.where(safe, 1.0 / np.where(safe, d, 1.0), np.inf)
    low = boxes[:, :3][None, :, :]
    high = boxes[:, 3:][None, :, :]
    near = (low - p[:, None, :]) * inv[:, None, :]
    far = (high - p[:, None, :]) * inv[:, None, :]
    enter = np.minimum(near, far)
    leave = np.maximum(near, far)
    t_in = enter.max(axis=2)
    t_out = leave.min(axis=2)
    # 起点在盒内时 t_in 为负，取 0 让贴脸的方块算命中
    hit = (t_out >= t_in) & (t_out >= 0)
    t_in = np.maximum(t_in, 0.0)
    best_t = np.where(hit, t_in, np.inf).min(axis=1)
    found = np.isfinite(best_t)
    if not found.any():
        return best_t, np.full(m, -1, dtype=np.int8), found
    best = np.where(hit, t_in, np.inf).argmin(axis=1)
    rows = np.arange(m)
    axis = enter[rows, best, :].argmax(axis=1).astype(np.int8)
    return best_t, axis, found


def _cast(grid: np.ndarray, origin: np.ndarray, eye: np.ndarray,
          dirs: np.ndarray, max_dist: float, boxes=None, box_of=None):
    """跨射线向量化 DDA：存活射线紧凑成一批同步推进，返回命中 id、距离、入射面。

    `boxes` 是形状集列表，`box_of` 把调色板下标映射到形状集；不给形状时每格按整格算。
    """
    sy, sz, sx = grid.shape
    p = eye - origin
    vox0 = np.floor(p).astype(np.int32)
    step0 = np.sign(dirs).astype(np.int8)
    absd = np.abs(dirs)
    with np.errstate(divide="ignore", invalid="ignore"):
        t_delta = np.where(absd > 0, 1.0 / absd, np.inf)
        t_max = np.where(absd > 0, (vox0 + (step0 > 0) - p) / dirs, np.inf)

    n = dirs.shape[0]
    # 射线在采样盒内的行程上限，出盒即止，朝天的射线不再逐格走满 max_dist
    with np.errstate(divide="ignore", invalid="ignore"):
        t_exit = np.where(dirs > 0, (np.array([sx, sy, sz]) - p) / dirs,
                          np.where(dirs < 0, -p / dirs, np.inf))
    limit = np.minimum(t_exit.min(axis=1), max_dist).astype(np.float32)
    vox = np.broadcast_to(vox0, dirs.shape).copy()
    step = np.broadcast_to(step0, dirs.shape).copy()
    t_delta = np.broadcast_to(t_delta, dirs.shape).astype(np.float32).copy()
    t_max = np.broadcast_to(t_max, dirs.shape).astype(np.float32).copy()
    hit_id = np.full(n, -1, dtype=np.int32)
    hit_dist = np.full(n, max_dist, dtype=np.float64)
    hit_axis = np.full(n, -1, dtype=np.int8)
    hit_sign = np.zeros(n, dtype=np.int8)
    dist = np.zeros(n, dtype=np.float32)
    rows = np.arange(n)
    shaped = boxes is not None and box_of is not None

    # 单位方向每格最多跨 |dx|+|dy|+|dz| ≤ √3 个面
    max_steps = int(max_dist * 1.75) + 3
    for _ in range(max_steps):
        if rows.size == 0:
            break
        vx, vy, vz = vox[rows, 0], vox[rows, 1], vox[rows, 2]
        inb = ((vx >= 0) & (vx < sx) & (vy >= 0) & (vy < sy)
               & (vz >= 0) & (vz < sz))
        if not inb.all():
            hit_dist[rows[~inb]] = dist[rows[~inb]]
            rows, vx, vy, vz = rows[inb], vx[inb], vy[inb], vz[inb]
            if rows.size == 0:
                break
        ids = grid[vy, vz, vx]
        solid = ids != AIR
        if shaped and solid.any():
            # 未加载区域没有形状，按不透明整格处理，先摘出去
            unknown = ids == UNKNOWN
            if unknown.any():
                hr = rows[unknown]
                hit_id[hr] = UNKNOWN
                hit_dist[hr] = dist[hr]
                keep = ~unknown
                rows, vx, vy, vz, ids = (rows[keep], vx[keep], vy[keep], vz[keep],
                                         ids[keep])
                solid = solid[keep]
                if rows.size == 0:
                    break
            if solid.any():
                # 空形状的方块（空气型）直接穿过去；有空形状的方块要看格内命中距离
                cand_rows = rows[solid]
                cand_ids = ids[solid]
                cell = np.stack([vx[solid], vy[solid], vz[solid]], axis=1).astype(np.float64)
                local = p - cell
                near = np.full(cand_rows.size, np.inf)
                near_axis = np.full(cand_rows.size, -1, dtype=np.int8)
                for palette_id in np.unique(cand_ids):
                    pick = cand_ids == palette_id
                    shape_boxes = boxes[box_of[palette_id]]
                    if shape_boxes.shape[0] == 0:
                        continue
                    t_hit, axis_hit, ok = _box_hit(local[pick], dirs[cand_rows[pick]],
                                                   shape_boxes)
                    if not ok.any():
                        continue
                    idx = np.flatnonzero(pick)[ok]
                    closer = t_hit[ok] < near[idx]
                    idx = idx[closer]
                    near[idx] = t_hit[ok][closer]
                    near_axis[idx] = axis_hit[ok][closer]
                entered = np.isfinite(near)
                if entered.any():
                    hr_rows = cand_rows[entered]
                    hit_id[hr_rows] = cand_ids[entered]
                    hit_dist[hr_rows] = dist[hr_rows] + near[entered]
                    hit_axis[hr_rows] = near_axis[entered]
                    keep = ~np.isin(rows, hr_rows)
                    rows, vx, vy, vz = rows[keep], vx[keep], vy[keep], vz[keep]
                    if rows.size == 0:
                        break
        elif solid.any():
            hr = rows[solid]
            hit_id[hr] = ids[solid]
            hit_dist[hr] = dist[hr]
            rows = rows[~solid]
            if rows.size == 0:
                break
        tm = t_max[rows]
        axis = np.argmin(tm, axis=1)
        t = tm[np.arange(rows.size), axis]
        far = t > limit[rows]
        if far.any():
            rows, axis, t = rows[~far], axis[~far], t[~far]
            if rows.size == 0:
                break
        vox[rows, axis] += step[rows, axis]
        t_max[rows, axis] += t_delta[rows, axis]
        dist[rows] = t
        hit_axis[rows] = axis
        hit_sign[rows] = -step[rows, axis]
    return hit_id, hit_dist, hit_axis, hit_sign


def _shade(hit_id, hit_dist, hit_axis, hit_sign, lut, max_dist, shape):
    """命中结果上色：面朝向定明暗，距离混雾；未命中画天空。"""
    n = hit_id.shape[0]
    sky = np.array(_SKY, dtype=np.float64)
    fog_color = np.array(_FOG, dtype=np.float64)
    unknown_color = np.array(_UNKNOWN_COLOR, dtype=np.float64)
    colors = np.empty((n, 3), dtype=np.float64)
    miss = hit_id < 0
    unknown = hit_id == UNKNOWN
    solid = ~miss & ~unknown
    colors[miss] = sky

    face = np.ones(n, dtype=np.float64)
    face[(hit_axis == 1) & (hit_sign < 0)] = 0.5
    face[hit_axis == 0] = 0.82
    face[hit_axis == 2] = 0.66
    fog = np.clip(hit_dist / max_dist, 0, 1) * 0.65
    base = lut[hit_id[solid]] * face[solid, None]
    colors[solid] = base * (1 - fog[solid, None]) + fog_color * fog[solid, None]
    colors[unknown] = (unknown_color * (1 - fog[unknown, None])
                       + fog_color * fog[unknown, None])
    return np.clip(colors, 0, 255).astype(np.uint8).reshape(shape[0], shape[1], 3)


def render_view(data: dict, width: int = WIDTH, height: int = HEIGHT) -> Image.Image:
    """快照渲染成第一人称 RGB 图；快照带形状时按实际形状求交，否则整格。"""
    grid, origin, eye, view = _decode(data)
    lut = np.array([_color_of(name) for name in data["palette"]], dtype=np.float64)
    dirs = _camera_rays(view, width, height)
    boxes, box_of = _decode_shapes(data)
    hit_id, hit_dist, hit_axis, hit_sign = _cast(
        grid, origin, eye, dirs, MAX_DIST, boxes, box_of)
    pixels = _shade(hit_id, hit_dist, hit_axis, hit_sign, lut, MAX_DIST, (height, width))
    return Image.fromarray(pixels, "RGB")


def render_png_base64(data: dict, width: int = WIDTH, height: int = HEIGHT) -> str:
    """快照渲染成 PNG 的 base64。"""
    buf = io.BytesIO()
    render_view(data, width, height).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")
