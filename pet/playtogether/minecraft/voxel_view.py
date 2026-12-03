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


def _cast(grid: np.ndarray, origin: np.ndarray, eye: np.ndarray,
          dirs: np.ndarray, max_dist: float):
    """跨射线向量化 DDA：存活射线紧凑成一批同步推进，返回命中 id、距离、入射面。"""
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
        if solid.any():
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
    """快照渲染成第一人称 RGB 图。"""
    grid, origin, eye, view = _decode(data)
    lut = np.array([_color_of(name) for name in data["palette"]], dtype=np.float64)
    dirs = _camera_rays(view, width, height)
    hit_id, hit_dist, hit_axis, hit_sign = _cast(grid, origin, eye, dirs, MAX_DIST)
    pixels = _shade(hit_id, hit_dist, hit_axis, hit_sign, lut, MAX_DIST, (height, width))
    return Image.fromarray(pixels, "RGB")


def render_png_base64(data: dict, width: int = WIDTH, height: int = HEIGHT) -> str:
    """快照渲染成 PNG 的 base64。"""
    buf = io.BytesIO()
    render_view(data, width, height).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")
