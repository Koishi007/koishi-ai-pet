"""通知开关测试：总开关关闭后所有通知都不再发送。"""

from pet.config import config
from pet.ui import system_tray as tray
from pet.ui.ink_dialog import Answer
from pet.ui.system_tray import SystemTrayManager


class _FakeTrayIcon:
    """只记录 showMessage 调用的替身。"""

    def __init__(self):
        self.messages = []

    def showMessage(self, title, message, icon=0, duration=0):
        self.messages.append((title, message, duration))


def _manager(monkeypatch, enabled: bool) -> SystemTrayManager:
    """绕过 __init__ 造一个带假托盘图标的管理器，避免真的建 QSystemTrayIcon。"""
    mgr = SystemTrayManager.__new__(SystemTrayManager)
    mgr.tray_icon = _FakeTrayIcon()
    monkeypatch.setattr(config, "NOTIFY_ENABLED", enabled)
    return mgr


def test_notify_shows_when_enabled(monkeypatch):
    mgr = _manager(monkeypatch, True)

    mgr.notify("标题", "正文", 8000)

    assert mgr.tray_icon.messages == [("标题", "正文", 8000)]


def test_notify_dropped_when_disabled(monkeypatch):
    mgr = _manager(monkeypatch, False)

    mgr.notify("标题", "正文", 8000)

    assert mgr.tray_icon.messages == []


def test_notify_dropped_without_tray_icon(monkeypatch):
    mgr = _manager(monkeypatch, True)
    mgr.tray_icon = None

    mgr.notify("标题", "正文")

    assert mgr.tray_icon is None


def test_restart_failure_ignores_notify_switch(monkeypatch):
    """重启失败属于退出期故障，通知总开关关闭也要提示。"""
    mgr = _manager(monkeypatch, False)

    mgr.report_restart_failure()

    assert mgr.tray_icon.messages[0][0] == "重启失败"


class _FakeBehavior:
    def __init__(self):
        self.cleared = 0

    def clear_context(self):
        self.cleared += 1


class _FakeAgent:
    def __init__(self):
        self.behavior = _FakeBehavior()


class _FakePet:
    def isVisible(self):
        return False


def _new_session_manager() -> SystemTrayManager:
    mgr = SystemTrayManager.__new__(SystemTrayManager)
    mgr._agent = _FakeAgent()
    mgr.pet = _FakePet()
    return mgr


def test_new_session_cancelled(monkeypatch):
    mgr = _new_session_manager()
    monkeypatch.setattr(mgr, "_ask_new_session",
                        lambda: Answer.REJECT)

    mgr._confirm_new_session()

    assert mgr._agent.behavior.cleared == 0


def test_new_session_confirmed(monkeypatch):
    mgr = _new_session_manager()
    monkeypatch.setattr(mgr, "_ask_new_session",
                        lambda: Answer.ACCEPT)

    mgr._confirm_new_session()

    assert mgr._agent.behavior.cleared == 1


class _FakeSession:
    def __init__(self, active: bool):
        self._active = active

    def has_active_session(self):
        return self._active


def test_new_session_unavailable_without_agent():
    assert tray._new_session_available(None) is False


def test_new_session_unavailable_while_playing(monkeypatch):
    monkeypatch.setattr(tray, "current_playtogether_session",
                        lambda: _FakeSession(True))

    assert tray._new_session_available(_FakeAgent()) is False


def test_new_session_available_after_session_ends(monkeypatch):
    monkeypatch.setattr(tray, "current_playtogether_session",
                        lambda: _FakeSession(False))

    assert tray._new_session_available(_FakeAgent()) is True


def test_new_session_available_without_session(monkeypatch):
    monkeypatch.setattr(tray, "current_playtogether_session", lambda: None)

    assert tray._new_session_available(_FakeAgent()) is True
