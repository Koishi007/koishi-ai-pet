"""体素视图：DDA 命中判定、快照解码、渲染与 view 工具入口。"""

import base64
import io

import numpy as np
import pytest
from PIL import Image

from pet.playtogether.minecraft.voxel_view import (
    UNKNOWN, _camera_rays, _cast, _decode, color_legend, render_view,
)


def make_snapshot(grid, origin=(0, 0, 0), eye=(2.5, 0.5, 4.5), view=(0, 0, -1),
                  palette=("air", "stone")):
    sy, sz, sx = grid.shape
    return {
        "size": {"x": sx, "y": sy, "z": sz},
        "origin": dict(zip(("x", "y", "z"), origin)),
        "palette": list(palette),
        "voxels": base64.b64encode(grid.astype("<u2").tobytes()).decode("ascii"),
        "camera": {
            "position": dict(zip(("x", "y", "z"), eye)),
            "view": dict(zip(("x", "y", "z"), view)),
        },
    }


def cast_one(grid, eye, direction, origin=(0, 0, 0)):
    dirs = np.array([direction], dtype=np.float64)
    return _cast(grid, np.array(origin, dtype=np.float64),
                 np.array(eye, dtype=np.float64), dirs, 32.0)


class TestCast:
    def test_hits_solid_ahead_with_entry_face(self):
        grid = np.zeros((1, 5, 5), dtype=np.uint16)
        grid[0, 1, 2] = 1
        hit_id, dist, axis, sign = cast_one(grid, (2.5, 0.5, 4.5), (0, 0, -1))
        assert hit_id[0] == 1
        assert dist[0] == pytest.approx(2.5)
        assert axis[0] == 2
        assert sign[0] == 1

    def test_air_all_the_way_is_a_miss(self):
        grid = np.zeros((1, 5, 5), dtype=np.uint16)
        hit_id, _, _, _ = cast_one(grid, (2.5, 0.5, 4.5), (0, 0, -1))
        assert hit_id[0] == -1

    def test_unknown_voxel_stops_the_ray(self):
        grid = np.zeros((1, 5, 5), dtype=np.uint16)
        grid[0, 1, 2] = UNKNOWN
        hit_id, _, _, _ = cast_one(grid, (2.5, 0.5, 4.5), (0, 0, -1))
        assert hit_id[0] == UNKNOWN

    def test_leaving_the_region_is_a_miss_not_unknown(self):
        grid = np.zeros((1, 5, 5), dtype=np.uint16)
        hit_id, dist, _, _ = cast_one(grid, (2.5, 0.5, 0.5), (0, 0, -1))
        assert hit_id[0] == -1
        assert dist[0] == pytest.approx(0.5)

    def test_eye_inside_solid_hits_at_zero(self):
        grid = np.zeros((1, 5, 5), dtype=np.uint16)
        grid[0, 4, 2] = 1
        hit_id, dist, axis, _ = cast_one(grid, (2.5, 0.5, 4.5), (0, 0, -1))
        assert hit_id[0] == 1
        assert dist[0] == 0.0
        assert axis[0] == -1


class TestDecode:
    def test_length_mismatch_raises(self):
        data = make_snapshot(np.zeros((1, 5, 5), dtype=np.uint16))
        data["voxels"] = base64.b64encode(b"\x00\x00").decode("ascii")
        with pytest.raises(ValueError):
            _decode(data)

    def test_roundtrip_keeps_grid_order(self):
        grid = np.zeros((1, 5, 5), dtype=np.uint16)
        grid[0, 1, 2] = 7
        decoded, origin, eye, view = _decode(make_snapshot(grid))
        assert decoded[0, 1, 2] == 7
        assert origin.tolist() == [0, 0, 0]
        assert eye.tolist() == [2.5, 0.5, 4.5]
        assert view.tolist() == [0, 0, -1]


class TestCameraRays:
    def test_center_ray_follows_view(self):
        dirs = _camera_rays(np.array([0.0, 0.0, -1.0]), 8, 8)
        assert dirs.shape == (64, 3)
        center = dirs.reshape(8, 8, 3)[4, 4]
        assert np.allclose(center, [0, 0, -1], atol=0.2)
        assert np.allclose(np.linalg.norm(dirs, axis=1), 1.0)

    def test_straight_down_has_no_nan(self):
        dirs = _camera_rays(np.array([0.0, -1.0, 0.0]), 8, 8)
        assert np.isfinite(dirs).all()


class TestRender:
    def test_wall_ahead_differs_from_sky(self):
        grid = np.zeros((1, 5, 5), dtype=np.uint16)
        grid[0, 1, 2] = 1
        image = render_view(make_snapshot(grid), 8, 8)
        assert image.size == (8, 8)
        assert image.mode == "RGB"
        pixels = np.asarray(image)
        center = tuple(int(v) for v in pixels[4, 4])
        assert center != (150, 190, 235)
        assert sum(center) < 150 + 190 + 235

    def test_unknown_region_renders_gray(self):
        grid = np.full((1, 5, 5), UNKNOWN, dtype=np.uint16)
        pixels = np.asarray(render_view(make_snapshot(grid), 8, 8))
        center = pixels[4, 4].astype(int)
        assert abs(int(center[0]) - int(center[2])) < 30


class TestLegend:
    def test_lists_names_with_hex_colors_and_skips_air(self):
        legend = color_legend(["air", "stone"])
        assert legend.startswith("stone=#")
        assert len(legend) == len("stone=#") + 6
        assert "air" not in legend


class TestViewTool:
    class FakeClient:
        def __init__(self, data):
            self.data = data
            self.calls = []

        def call(self, op, args=None, timeout_s=None, tool_call_id=""):
            self.calls.append(op)
            return self.data

    @staticmethod
    def tool():
        from pet.playtogether.minecraft import TOOL_NAME, register
        from pet.tools.registry import TOOL_REGISTRY

        register()
        return TOOL_REGISTRY.get_tool(TOOL_NAME)

    def test_view_returns_png_and_calls_voxel_snapshot(self):
        from pet.playtogether.minecraft.tools import attach_tools, detach_tools
        from pet.tools.output import validate

        tool = self.tool()
        grid = np.zeros((1, 5, 5), dtype=np.uint16)
        grid[0, 1, 2] = 1
        client = self.FakeClient(make_snapshot(grid))
        attach_tools(client)
        try:
            method = tool.methods["view"]
            out = method.handler()
            assert client.calls == ["voxel_snapshot"]
            assert validate(method.output, out) == []
            image = out["images"][0]
            assert image["mime"] == "image/png"
            png = Image.open(io.BytesIO(base64.b64decode(image["base64"])))
            assert png.size == (320, 180)
            assert "stone" in out["body"]
        finally:
            detach_tools()

    def test_detach_removes_view(self):
        from pet.playtogether.minecraft.tools import attach_tools, detach_tools

        tool = self.tool()
        attach_tools(self.FakeClient({}))
        detach_tools()
        assert "view" not in tool.methods
