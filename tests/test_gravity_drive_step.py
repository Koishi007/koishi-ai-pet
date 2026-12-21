"""drive 垂直步进的 characterization 测试：搬运前后断言保持一致。"""

import pytest
from PySide6.QtWidgets import QApplication, QWidget

from pet.action.action import PetActions


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])


class _FakeAnimator:
    is_playing = True

    def __init__(self):
        self.calls = []

    def play(self, name, duration=None):
        self.calls.append(name)

    def stop(self):
        pass


def _make_actions(qt_app, monkeypatch, *, x=100, y=200, sign=1):
    window = QWidget()
    window.setFixedSize(90, 90)
    window.move(x, y)
    animator = _FakeAnimator()
    actions = PetActions(window, animator)
    actions.gravity.enable(False)
    actions._walking = True
    actions._walk_timer.timeout.connect(actions._driving_tick)
    actions._walk_sign = sign
    actions._walk_target_x = x + sign * 10000
    events = []
    actions.walk_finished.connect(lambda: events.append("walk_finished"))
    actions.gravity.standing_lost.connect(
        lambda title: events.append(f"standing_lost:{title}"))
    actions.gravity.falling_started.connect(
        lambda: events.append("falling_started"))
    return window, animator, actions, events


def _patch_detector(monkeypatch, *, rect=None, occluded=False, windows=()):
    monkeypatch.setattr(
        "pet.action.gravity.get_window_rect", lambda hwnd: rect)
    monkeypatch.setattr(
        "pet.action.gravity.is_window_occluded",
        lambda hwnd, skip_hwnd=0: occluded)
    monkeypatch.setattr(
        "pet.action.gravity.get_visible_windows", lambda: list(windows))


def _stand(actions, *, bottom=200, hwnd=123, title="目标窗口"):
    actions.gravity._cached_effective_bottom = bottom
    actions.gravity._standing_hwnd = hwnd
    actions.gravity._standing_title = title
    actions.gravity._standing_rect = (0, bottom + 90, 400, bottom + 200)


class TestDriveStandingLost:
    def test_window_gone_stops_drive_then_emits_signals(self, qt_app, monkeypatch):
        window, animator, actions, events = _make_actions(qt_app, monkeypatch)
        _stand(actions)
        _patch_detector(monkeypatch, rect=None)
        actions._driving_tick()
        assert events == [
            "walk_finished", "standing_lost:目标窗口", "falling_started"]
        assert animator.calls == ["falling"]
        assert not actions._walking
        assert actions.gravity.falling
        assert (window.x(), window.y()) == (100, 200)
        window.deleteLater()

    def test_no_screen_still_checks_standing_window(self, qt_app, monkeypatch):
        window, _animator, actions, _events = _make_actions(qt_app, monkeypatch)
        _stand(actions)
        _patch_detector(monkeypatch, rect=None)
        monkeypatch.setattr(actions.gravity, "_screen", lambda: None)
        step = actions.gravity.drive_step(103, 1)
        assert step.y == 200
        assert step.lost_standing_title == "目标窗口"
        window.deleteLater()

    def test_window_occluded_stops_drive(self, qt_app, monkeypatch):
        window, _animator, actions, events = _make_actions(qt_app, monkeypatch)
        _stand(actions)
        _patch_detector(monkeypatch, rect=(0, 290, 400, 400), occluded=True)
        actions._driving_tick()
        assert events == [
            "walk_finished", "standing_lost:目标窗口", "falling_started"]
        window.deleteLater()

    def test_off_right_edge_clamps_before_signals(self, qt_app, monkeypatch):
        window, _animator, actions, events = _make_actions(
            qt_app, monkeypatch, x=120)
        _stand(actions)
        _patch_detector(monkeypatch, rect=(0, 290, 150, 400))
        actions._driving_tick()
        assert (window.x(), window.y()) == (120, 200)
        assert events == [
            "walk_finished", "standing_lost:目标窗口", "falling_started"]
        window.deleteLater()

    def test_off_left_edge_clamps_before_signals(self, qt_app, monkeypatch):
        window, _animator, actions, events = _make_actions(
            qt_app, monkeypatch, x=50, sign=-1)
        _stand(actions)
        _patch_detector(monkeypatch, rect=(150, 290, 400, 400))
        actions._driving_tick()
        assert (window.x(), window.y()) == (90, 200)
        assert events == [
            "walk_finished", "standing_lost:目标窗口", "falling_started"]
        window.deleteLater()

    def test_window_moved_vertically_stops_drive(self, qt_app, monkeypatch):
        window, _animator, actions, events = _make_actions(qt_app, monkeypatch)
        _stand(actions)
        _patch_detector(monkeypatch, rect=(0, 300, 400, 410))
        actions._driving_tick()
        assert events == [
            "walk_finished", "standing_lost:目标窗口", "falling_started"]
        window.deleteLater()


class TestDriveVertical:
    def test_standing_stable_keeps_bottom(self, qt_app, monkeypatch):
        window, _animator, actions, events = _make_actions(qt_app, monkeypatch)
        _stand(actions)
        _patch_detector(monkeypatch, rect=(0, 290, 400, 400))
        actions._driving_tick()
        assert (window.x(), window.y()) == (103, 200)
        assert events == []
        assert actions._walking
        window.deleteLater()

    def test_scan_lands_on_window_top(self, qt_app, monkeypatch):
        window, _animator, actions, events = _make_actions(
            qt_app, monkeypatch, y=180)
        rect = (0, 270, 400, 400)
        _patch_detector(
            monkeypatch, rect=rect,
            windows=[{"hwnd": 123, "title": "目标窗口", "rect": rect}])
        actions._driving_tick()
        assert (window.x(), window.y()) == (103, 180)
        assert events == []
        assert actions._walking
        window.deleteLater()

    def test_scan_exception_falls_back_to_gravity_step(self, qt_app, monkeypatch):
        window, _animator, actions, events = _make_actions(
            qt_app, monkeypatch, y=100)

        def boom():
            raise RuntimeError("scan failed")

        monkeypatch.setattr(
            "pet.action.gravity.get_visible_windows", boom)
        actions._driving_tick()
        assert (window.x(), window.y()) == (103, 101)
        assert events == []
        assert actions._walking
        window.deleteLater()


class TestBeginFalling:
    def test_signal_order_and_no_repeat(self, qt_app, monkeypatch):
        window, animator, actions, events = _make_actions(qt_app, monkeypatch)
        actions.gravity.begin_falling("目标窗口")
        actions.gravity.begin_falling("目标窗口")
        assert events == [
            "standing_lost:目标窗口", "falling_started",
            "standing_lost:目标窗口"]
        assert animator.calls == ["falling"]
        window.deleteLater()
