"""游戏登记与配置：有哪些游戏、显示名与面板工厂、适配器工厂、各自的私有配置。"""

import importlib
import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)


class PlaytogetherEntry:
    """一款可一起玩的游戏：标识、显示名、面板与适配器工厂、运行依赖。"""

    def __init__(self, playtogether_id: str, label: str, panel_factory=None, adapter_factory=None,
                 node_packages: tuple[str, ...] = (), python_modules: tuple[str, ...] = ()):
        self.playtogether_id = playtogether_id
        self.label = label
        self.panel_factory = panel_factory
        self.adapter_factory = adapter_factory
        self.node_packages = node_packages
        self.python_modules = python_modules


_PLAYTOGETHERS: dict[str, PlaytogetherEntry] = {}


def register_playtogether(playtogether_id: str, label: str, panel_factory=None,
                          adapter_factory=None,
                          node_packages: tuple[str, ...] = (),
                          python_modules: tuple[str, ...] = ()) -> None:
    """登记一款游戏；托盘菜单据此列出子项，依赖校验据此出清单。重复登记覆盖。"""
    _PLAYTOGETHERS[playtogether_id] = PlaytogetherEntry(playtogether_id, label, panel_factory,
                                                adapter_factory, node_packages,
                                                python_modules)


def registered_playtogethers() -> list[PlaytogetherEntry]:
    """已登记的游戏，按标识排序。"""
    return [_PLAYTOGETHERS[key] for key in sorted(_PLAYTOGETHERS)]


def find_playtogether(playtogether_id: str) -> PlaytogetherEntry | None:
    return _PLAYTOGETHERS.get(playtogether_id)


def load_playtogethers() -> list[str]:
    """导入并登记本目录下的游戏子包，返回 playtogether_id 清单；重复调用无副作用。

    子包在自己的 `register()` 里完成登记，与工具目录的发现方式同形。
    """
    package_dir = Path(__file__).resolve().parent
    loaded = []
    for sub_dir in sorted(package_dir.iterdir()):
        if not sub_dir.is_dir() or sub_dir.name.startswith(("_", ".")):
            continue
        if not (sub_dir / "__init__.py").is_file():
            continue
        module = importlib.import_module(f"pet.playtogether.{sub_dir.name}")
        register = getattr(module, "register", None)
        if callable(register):
            register()
        playtogether_id = getattr(module, "PLAYTOGETHER_ID", "")
        if playtogether_id:
            loaded.append(playtogether_id)
    return loaded


def load_playtogether_settings(playtogether_id: str) -> dict:
    """读子包的私有配置；没有 config.json 时用 example 的默认值。"""
    directory = Path(__file__).resolve().parent / playtogether_id
    example = directory / "config.example.json"
    for candidate in (directory / "config.json", example):
        if candidate.is_file():
            try:
                return json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as e:
                logger.warning(f"[playtogether] {candidate.name} 读取失败: {e}")
    return {}