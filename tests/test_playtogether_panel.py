"""Minecraft 面板：四区域、运行期禁用设置区、配置读写。"""

import json

import pytest

import pet.playtogether.minecraft.panel as panel_module
from pet.playtogether import get_game_session, reset_game_session


@pytest.fixture
def panel(tmp_path, monkeypatch):
    """把配置路径重定向到临时目录，避免污染仓库内的 config.json。

    运行参数写回全局配置，用例结束后复原，避免污染其他用例。
    """
    from pet.config import config

    saved = {key: getattr(config, key) for key in
             ("PLAY_INITIATIVE", "PLAY_CONTEXT_ENTRIES", "PLAY_CONTEXT_TOKENS")}

    target = tmp_path / "config.json"
    example = tmp_path / "config.example.json"
    example.write_text(json.dumps({"enabled": False, "host": "127.0.0.1",
                                   "port": 25565, "username": "Koishi",
                                   "version": "", "auth": "offline"}),
                       encoding="utf-8")
    monkeypatch.setattr(panel_module, "config_path", lambda: target)
    monkeypatch.setattr(panel_module, "example_path", lambda: example)

    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    reset_game_session()
    widget = panel_module.MinecraftPanel()
    yield widget, target
    widget.deleteLater()
    reset_game_session()
    for key, value in saved.items():
        setattr(config, key, value)


class TestLayout:
    def test_has_connection_fields(self, panel):
        widget, _target = panel
        assert set(widget._connection_inputs) == {"host", "port", "username", "version"}

    def test_has_runtime_fields(self, panel):
        widget, _target = panel
        assert widget._initiative.value() >= 1
        assert widget._entries.value() > 0
        assert widget._tokens.value() > 0

    def test_has_start_and_stop_buttons(self, panel):
        widget, _target = panel
        assert widget._start_btn.text()
        assert widget._stop_btn.text()

    def test_status_starts_idle(self, panel):
        widget, _target = panel
        assert widget._status_label.text()
        assert widget._stop_btn.isEnabled() is False


class TestSaveSettings:
    def test_writes_game_config(self, panel):
        widget, target = panel
        widget._connection_inputs["host"].setText("192.168.1.9")
        widget._connection_inputs["port"].setValue(25570)
        widget._enabled_box.setChecked(True)
        widget.save_settings()
        saved = json.loads(target.read_text(encoding="utf-8"))
        assert saved["host"] == "192.168.1.9"
        assert saved["port"] == 25570
        assert saved["enabled"] is True
        assert saved["auth"] == "offline"

    def test_writes_runtime_keys(self, panel):
        from pet.config import config

        widget, _target = panel
        widget._initiative.setValue(5)
        widget.save_settings()
        assert config.PLAY_INITIATIVE == 5


class TestRuntimeLock:
    def test_settings_disabled_while_running(self, panel):
        widget, _target = panel
        get_game_session().start()
        widget.refresh()
        for field in widget._connection_inputs.values():
            assert field.isEnabled() is False
        assert widget._enabled_box.isEnabled() is False

    def test_start_disabled_while_running(self, panel):
        widget, _target = panel
        get_game_session().start()
        widget.refresh()
        assert widget._start_btn.isEnabled() is False
        assert widget._stop_btn.isEnabled() is True

    def test_settings_enabled_when_idle(self, panel):
        widget, _target = panel
        widget.refresh()
        assert widget._connection_inputs["host"].isEnabled() is True
        assert widget._start_btn.isEnabled() is True
        assert widget._stop_btn.isEnabled() is False

    def test_status_reports_queue_size(self, panel):
        widget, _target = panel
        session = get_game_session()
        session.start()
        session.push("tick", "到点了")
        widget.refresh()
        assert "1" in widget._queue_label.text()
