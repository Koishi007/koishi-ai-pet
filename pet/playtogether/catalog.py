"""游戏登记与配置：有哪些游戏、显示名与面板工厂、各自的私有配置。"""

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)


class PlaytogetherEntry:
    """一款可一起玩的游戏：标识、显示名、面板工厂与运行依赖。"""

    def __init__(self, game_id: str, label: str, panel_factory=None,
                 node_packages: tuple[str, ...] = (), python_modules: tuple[str, ...] = ()):
        self.game_id = game_id
        self.label = label
        self.panel_factory = panel_factory
        self.node_packages = node_packages
        self.python_modules = python_modules


_PLAYTOGETHERS: dict[str, PlaytogetherEntry] = {}


def register_playtogether(game_id: str, label: str, panel_factory=None,
                          node_packages: tuple[str, ...] = (),
                          python_modules: tuple[str, ...] = ()) -> None:
    """登记一款游戏；托盘菜单据此列出子项，依赖校验据此出清单。重复登记覆盖。"""
    _PLAYTOGETHERS[game_id] = PlaytogetherEntry(game_id, label, panel_factory,
                                                node_packages, python_modules)


def registered_playtogethers() -> list[PlaytogetherEntry]:
    """已登记的游戏，按标识排序。"""
    return [_PLAYTOGETHERS[key] for key in sorted(_PLAYTOGETHERS)]


def find_playtogether(game_id: str) -> PlaytogetherEntry | None:
    return _PLAYTOGETHERS.get(game_id)


def load_game_settings(game_id: str) -> dict:
    """读子包的私有配置；没有 config.json 时用 example 的默认值。"""
    directory = Path(__file__).resolve().parent / game_id
    example = directory / "config.example.json"
    for candidate in (directory / "config.json", example):
        if candidate.is_file():
            try:
                return json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as e:
                logger.warning(f"[playtogether] {candidate.name} 读取失败: {e}")
    return {}
