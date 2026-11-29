"""一起玩的坐标记忆：家、矿洞入口、村庄；存应用数据目录，跨会话保留，同名覆盖。"""

import json
import logging
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from pet.playtogether import get_game_session
from pet.settings import app_dir

logger = logging.getLogger(__name__)

MAX_PLACES = 40
MAX_NAME = 24
MAX_NOTE = 80


@dataclass
class Place:
    name: str
    x: float
    y: float
    z: float
    note: str = ""
    created: float = 0.0

    def coords(self) -> str:
        return f"{self.x:.0f}, {self.y:.0f}, {self.z:.0f}"


def store_path() -> Path:
    return Path(app_dir()) / "playtogether" / "places.json"


def load(path: Path | None = None) -> list[Place]:
    """读回地点表；文件缺失或损坏都当空表，不让坏数据拖住会话。"""
    file = Path(path) if path else store_path()
    try:
        raw = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    places = []
    for item in raw if isinstance(raw, list) else []:
        try:
            places.append(Place(
                name=str(item["name"])[:MAX_NAME],
                x=float(item["x"]),
                y=float(item["y"]),
                z=float(item["z"]),
                note=str(item.get("note") or "")[:MAX_NOTE],
                created=float(item.get("created") or 0.0),
            ))
        except (KeyError, TypeError, ValueError):
            continue
    return places


def save(places: list[Place], path: Path | None = None) -> None:
    file = Path(path) if path else store_path()
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps([asdict(place) for place in places],
                               ensure_ascii=False, indent=2), encoding="utf-8")


def remember(places: list[Place], name: str, x: float, y: float, z: float,
             note: str = "", now: float | None = None) -> list[Place]:
    """记一个地点：同名覆盖，超出上限丢最旧的。"""
    clean = str(name or "").strip()[:MAX_NAME]
    if not clean:
        raise ValueError("地点要有名字")
    entry = Place(clean, float(x), float(y), float(z), str(note or "")[:MAX_NOTE],
                  float(now if now is not None else time.time()))
    kept = [place for place in places if place.name != clean]
    kept.append(entry)
    kept.sort(key=lambda place: place.created)
    return kept[-MAX_PLACES:]


def forget(places: list[Place], name: str) -> list[Place]:
    clean = str(name or "").strip()
    return [place for place in places if place.name != clean]


def find(places: list[Place], name: str) -> Place | None:
    clean = str(name or "").strip()
    for place in places:
        if place.name == clean:
            return place
    return None


def render(places: list[Place]) -> str:
    if not places:
        return "还没记过地点"
    listed = []
    for place in places:
        suffix = f"（{place.note}）" if place.note else ""
        listed.append(f"{place.name}：{place.coords()}{suffix}")
    return "；".join(listed)


def current_position() -> dict | None:
    """当前坐标；桥没连上或读不到时返回 None。"""
    try:
        return get_game_session().current_position()
    except Exception as e:
        logger.debug(f"[places] 取当前坐标失败：{e}")
        return None


def remember_place(name: str = "", note: str = "", x: float | None = None,
                   y: float | None = None, z: float | None = None) -> dict:
    """记一个地点；坐标缺失时取当前所站位置。"""
    clean = str(name or "").strip()
    if not clean:
        raise ValueError("给这个地点起个名字，比如「家」或「矿洞入口」")
    if x is None or y is None or z is None:
        position = current_position()
        if not position:
            raise ValueError("读不到当前坐标，把 x y z 一起传进来")
        x, y, z = position.get("x"), position.get("y"), position.get("z")
    places = remember(load(), clean, x, y, z, note)
    save(places)
    entry = find(places, clean)
    return {"headline": f"记住了 {entry.name}：{entry.coords()}",
            "data": {"place": asdict(entry)}}


def list_places(name: str = "") -> dict:
    """列出地点；给了名字就只查这一个。"""
    places = load()
    wanted = str(name or "").strip()
    if wanted:
        entry = find(places, wanted)
        if entry is None:
            return {"headline": f"没有记过 {wanted}", "data": {"found": False}}
        return {"headline": f"{entry.name}：{entry.coords()}",
                "data": {"found": True, "place": asdict(entry)}}
    return {"headline": render(places),
            "data": {"places": [asdict(place) for place in places]}}


def forget_place(name: str = "") -> dict:
    """忘掉一个地点。"""
    clean = str(name or "").strip()
    if not clean:
        raise ValueError("要忘掉哪个地点，用 name 指定")
    places = load()
    if find(places, clean) is None:
        return {"headline": f"没有记过 {clean}", "data": {"removed": False}}
    save(forget(places, clean))
    return {"headline": f"忘掉了 {clean}", "data": {"removed": True}}