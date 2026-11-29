"""托盘陪玩子菜单：按已登记游戏扫描，与工具子菜单同形。"""

import pytest

from pet.playtogether import reset_game_session
from pet.playtogether.games import register_game, registered_games


@pytest.fixture
def window():
    from PySide6.QtWidgets import QApplication, QMenu

    app = QApplication.instance() or QApplication([])
    reset_game_session()
    from pet.ui.pet_window import PetWindow

    widget = PetWindow()
    parent = QMenu()
    yield widget, parent
    widget.deleteLater()
    reset_game_session()


def make_qt_panel():
    """真实 QWidget 面板：菜单入口要求可显示控件。"""
    from PySide6.QtWidgets import QWidget

    class _Panel(QWidget):
        GAME_ID = "probe"

        def __init__(self):
            super().__init__()
            self.opened = False

        def show(self):
            self.opened = True
            super().show()

    return _Panel()


class TestGameRegistration:
    def test_register_and_scan(self):
        register_game("probe", "Probe Game")
        entries = [e for e in registered_games() if e.game_id == "probe"]
        assert len(entries) == 1
        assert entries[0].label == "Probe Game"

    def test_reregister_overwrites(self):
        register_game("probe", "First")
        register_game("probe", "Second")
        entries = [e for e in registered_games() if e.game_id == "probe"]
        assert len(entries) == 1
        assert entries[0].label == "Second"

    def test_minecraft_registers_itself(self):
        from pet.playtogether.minecraft import register

        register()
        assert any(e.game_id == "minecraft" for e in registered_games())


class TestMenu:
    def test_menu_lists_registered_games(self, window):
        widget, parent = window
        register_game("probe", "Probe Game", panel_factory=make_qt_panel)
        menu = widget._build_playtogether_menu(parent)
        assert menu is not None
        labels = [action.text() for action in menu.actions()]
        assert "Probe Game" in labels

    def test_menu_absent_without_games(self, window):
        """没有登记任何游戏时不显示陪玩菜单。"""
        widget, parent = window
        import pet.playtogether.games as games_module

        saved = dict(games_module._GAMES)
        games_module._GAMES.clear()
        try:
            assert widget._build_playtogether_menu(parent) is None
        finally:
            games_module._GAMES.update(saved)

    def test_click_opens_panel_and_caches(self, window):
        widget, parent = window
        register_game("probe", "Probe Game", panel_factory=make_qt_panel)
        menu = widget._build_playtogether_menu(parent)
        action = next(a for a in menu.actions() if a.text() == "Probe Game")
        action.trigger()

        panel = widget._playtogether_panels.get("probe")
        assert panel is not None
        assert panel.GAME_ID == "probe"

        # 再次点击复用同一实例
        action.trigger()
        assert widget._playtogether_panels.get("probe") is panel
