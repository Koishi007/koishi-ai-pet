"""坐标记忆：同名覆盖、上限、存盘往返、坐标回退与忘掉。"""

import pytest

from pet.playtogether.minecraft import places


def test_remember_overwrites_same_name():
    table = places.remember([], "家", 1, 64, 2)
    table = places.remember(table, "家", 10, 70, 20, note="二楼")
    assert len(table) == 1
    entry = places.find(table, "家")
    assert entry.x == 10.0
    assert entry.note == "二楼"


def test_remember_keeps_newest_up_to_limit():
    table = []
    for index in range(places.MAX_PLACES + 5):
        table = places.remember(table, f"点{index}", index, 64, 0, now=1000 + index)
    assert len(table) == places.MAX_PLACES
    assert places.find(table, "点0") is None
    assert places.find(table, f"点{places.MAX_PLACES + 4}") is not None


def test_blank_name_rejected():
    with pytest.raises(ValueError):
        places.remember([], "   ", 0, 0, 0)


def test_forget_removes_entry():
    table = places.remember([], "家", 1, 64, 2)
    assert places.forget(table, "家") == []


def test_store_roundtrip(tmp_path):
    path = tmp_path / "places.json"
    places.save(places.remember([], "矿洞", 5, 30, -8, note="有铁"), path)
    loaded = places.load(path)
    assert len(loaded) == 1
    assert (loaded[0].x, loaded[0].y, loaded[0].z) == (5.0, 30.0, -8.0)
    assert loaded[0].note == "有铁"


def test_load_tolerates_missing_and_broken_file(tmp_path):
    assert places.load(tmp_path / "none.json") == []
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert places.load(broken) == []


def test_render_lists_entries():
    table = places.remember([], "家", 1, 64, 2, note="有床")
    text = places.render(table)
    assert isinstance(text, str) and "家" in text
    assert isinstance(places.render([]), str)


def test_remember_place_falls_back_to_current_position(monkeypatch, tmp_path):
    path = tmp_path / "places.json"
    monkeypatch.setattr(places, "store_path", lambda: path)
    monkeypatch.setattr(places, "current_position", lambda: {"x": 12, "y": 64, "z": -3})
    result = places.remember_place(name="家")
    assert result["data"]["place"]["z"] == -3.0
    assert places.load(path)[0].name == "家"


def test_remember_place_without_position_fails(monkeypatch):
    monkeypatch.setattr(places, "current_position", lambda: None)
    with pytest.raises(ValueError):
        places.remember_place(name="家")


def test_registered_handler_takes_keyword_args(monkeypatch, tmp_path):
    """执行器按 handler(**args) 调用，签名必须是关键字参数。"""
    from pet.playtogether.minecraft import register as register_minecraft
    from pet.tools.registry import TOOL_REGISTRY

    path = tmp_path / "places.json"
    monkeypatch.setattr(places, "store_path", lambda: path)
    register_minecraft()
    method = TOOL_REGISTRY.get_tool("minecraft").methods["remember_place"]
    result = method.handler(name="家", x=3, y=64, z=4)
    assert result["data"]["place"]["name"] == "家"
    assert places.load(path)[0].x == 3.0


def test_list_and_forget_place(monkeypatch, tmp_path):
    path = tmp_path / "places.json"
    monkeypatch.setattr(places, "store_path", lambda: path)
    places.save(places.remember([], "家", 1, 64, 2), path)

    listed = places.list_places()
    assert [item["name"] for item in listed["data"]["places"]] == ["家"]
    assert places.list_places(name="没有")["data"]["found"] is False
    assert places.forget_place(name="家")["data"]["removed"] is True
    assert places.forget_place(name="家")["data"]["removed"] is False
