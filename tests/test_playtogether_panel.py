"""Minecraft 面板：配置读写。"""

import json

import pytest

import pet.playtogether.minecraft.panel as panel_module
from pet.playtogether import get_playtogether_session, reset_playtogether_session


@pytest.fixture
def panel(tmp_path, monkeypatch):
    """把配置路径重定向到临时目录，避免污染仓库内的 config.json。"""
    target = tmp_path / "config.json"
    example = tmp_path / "config.example.json"
    example.write_text(json.dumps({"host": "127.0.0.1",
                                   "port": 25565, "username": "Koishi",
                                   "version": "", "auth": "offline",
                                   "context_entries": 200,
                                   "context_tokens": 32768}),
                       encoding="utf-8")
    monkeypatch.setattr(panel_module, "config_path", lambda: target)
    monkeypatch.setattr(panel_module, "example_path", lambda: example)

    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    reset_playtogether_session()
    widget = panel_module.MinecraftPanel(get_playtogether_session())
    yield widget, target
    widget.deleteLater()
    reset_playtogether_session()


class TestSaveSettings:
    def test_writes_game_config(self, panel):
        widget, target = panel
        widget._connection_inputs["host"].setText("192.168.1.9")
        widget._connection_inputs["port"].setText("25570")
        widget.save_settings()
        saved = json.loads(target.read_text(encoding="utf-8"))
        assert saved["host"] == "192.168.1.9"
        assert saved["port"] == 25570
        assert saved["auth"] == "offline"

    def test_writes_runtime_keys(self, panel):
        widget, target = panel
        widget._entries.setText("120")
        widget.save_settings()
        saved = json.loads(target.read_text(encoding="utf-8"))
        assert saved["context_entries"] == 120

    def test_account_switches_auth_mode(self, panel):
        widget, target = panel
        widget._connection_inputs["auth_account"].setText("a@b.com")
        widget.save_settings()
        saved = json.loads(target.read_text(encoding="utf-8"))
        assert saved["auth"] == "microsoft"

    def test_invalid_int_falls_back_to_default(self, panel):
        widget, target = panel
        widget._connection_inputs["port"].setText("")
        widget.save_settings()
        saved = json.loads(target.read_text(encoding="utf-8"))
        assert saved["port"] == 25565
