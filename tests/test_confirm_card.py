"""确认卡片：位置分支、标题序号、快捷键、拖动与危险态。"""

import time

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QGuiApplication, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication

from pet.terminal.terminal_confirm import ALLOW_DANGER_TEXT, ConfirmRequest
from pet.ui import confirm_card
from pet.ui.confirm_card import ConfirmCard, card_position


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])


def _request(**kwargs) -> ConfirmRequest:
    data = {
        "command": "dir",
        "argv": ["dir"],
        "routed": ["cmd", "/d", "/s", "/c", "dir"],
        "cwd": "C:/work",
        "timeout_s": 60,
        "sequence": 2,
        "total": 3,
    }
    data.update(kwargs)
    return ConfirmRequest(**data)


def _key(key) -> QKeyEvent:
    return QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)


def _settled(card: ConfirmCard) -> None:
    """把展示时刻推到回车守卫之外，模拟用户已经看过这条命令。"""
    card._shown_at = time.monotonic() - 1.0


class TestPosition:

    screen = QRect(0, 0, 1920, 1080)
    card = QSize(420, 180)

    def test_side_of_pet(self):
        pet = QRect(800, 500, 200, 200)
        point = card_position(pet, self.screen, self.card)
        assert point == QPoint(pet.right() + 1 + 8, pet.center().y() - 90)

    def test_wider_side_wins(self):
        pet = QRect(1500, 500, 200, 200)
        point = card_position(pet, self.screen, self.card)
        assert point == QPoint(pet.left() - 8 - 420, pet.center().y() - 90)

    def test_below_when_no_room_on_side(self):
        pet = QRect(360, 100, 1200, 200)
        point = card_position(pet, self.screen, self.card)
        assert point.y() == pet.bottom() + 1 + 8

    def test_above_when_no_room_below(self):
        pet = QRect(360, 900, 1200, 180)
        point = card_position(pet, self.screen, self.card)
        assert point.y() == pet.top() - 8 - 180

    def test_offscreen_pet_falls_to_corner(self):
        point = card_position(QRect(3000, 3000, 200, 200), self.screen, self.card)
        assert point.x() == 1920 - 1 - 24 - 420
        assert point.y() == 1080 - 1 - 24 - 180

    def test_docked_left_pet_puts_card_on_right(self):
        pet = QRect(0, 500, 10, 10)
        point = card_position(pet, self.screen, self.card)
        assert point.x() == pet.right() + 1 + 8
        assert point.y() == pet.center().y() - 90

    def test_docked_right_pet_puts_card_on_left(self):
        pet = QRect(1910, 500, 10, 10)
        point = card_position(pet, self.screen, self.card)
        assert point.x() == pet.left() - 8 - 420

    def test_card_stays_inside_screen(self):
        pet = QRect(0, 0, 10, 10)
        point = card_position(pet, self.screen, self.card)
        assert self.screen.contains(QRect(point, self.card))


class TestCard:

    def test_counter_uses_sequence(self, qt_app):
        card = ConfirmCard()
        card.show_request(_request())
        assert card._counter.text() == "2/3"
        card.hide()

    def test_escape_rejects_and_advances(self, qt_app):
        card = ConfirmCard()
        advanced = []
        card.set_advance(lambda request: advanced.append(request))
        request = _request()
        card.show_request(request)
        card.keyPressEvent(_key(Qt.Key.Key_Escape))
        assert request.result is False
        assert request.event.is_set()
        assert advanced == [request]

    def test_danger_enter_does_not_allow(self, qt_app):
        card = ConfirmCard()
        request = _request(matched_patterns=["删除"])
        card.show_request(request)
        assert card._allow_btn.text() == ALLOW_DANGER_TEXT
        assert card._allow_btn.text() != confirm_card.ALLOW_TEXT
        _settled(card)
        card.keyPressEvent(_key(Qt.Key.Key_Return))
        assert request.event.is_set() is False
        card.hide()

    def test_untrusted_enter_does_not_allow(self, qt_app):
        card = ConfirmCard()
        request = _request(untrusted=True)
        card.show_request(request)
        _settled(card)
        card.keyPressEvent(_key(Qt.Key.Key_Return))
        assert request.event.is_set() is False
        card.hide()

    def test_shell_mode_enter_does_not_allow(self, qt_app):
        card = ConfirmCard()
        request = _request(shell_mode="cmd")
        card.show_request(request)
        _settled(card)
        card.keyPressEvent(_key(Qt.Key.Key_Return))
        assert request.event.is_set() is False
        card.hide()

    def test_cmd_meta_enter_does_not_allow(self, qt_app):
        """经 cmd 拼出第二条命令的请求只认鼠标批准。"""
        card = ConfirmCard()
        request = _request(reason="cmd_meta")
        card.show_request(request)
        _settled(card)
        card.keyPressEvent(_key(Qt.Key.Key_Return))
        assert request.event.is_set() is False
        assert "元字符" in card._hint.text()
        card.hide()

    def test_allow_button_takes_no_keyboard_focus(self, qt_app):
        """允许按钮拿到焦点时空格会直接点击，绕过卡片的回车限制。"""
        card = ConfirmCard()
        assert card._allow_btn.focusPolicy() == Qt.FocusPolicy.NoFocus

    def test_enter_inside_guard_does_not_allow(self, qt_app):
        """卡片刚弹出时焦点可能还在别处，这时的回车不能放行任何命令。"""
        card = ConfirmCard()
        request = _request()
        card.show_request(request)
        card._shown_at = time.monotonic()
        card.keyPressEvent(_key(Qt.Key.Key_Return))
        assert request.event.is_set() is False
        card.hide()

    def test_next_request_rearms_enter_guard(self, qt_app):
        """换下一条请求后守卫重新计时，不能继承上一条的展示时长。"""
        card = ConfirmCard()
        card.show_request(_request())
        _settled(card)
        second = _request()
        card.show_request(second)
        card.keyPressEvent(_key(Qt.Key.Key_Return))
        assert second.event.is_set() is False
        card.hide()

    def test_enter_allows_regular_command(self, qt_app):
        card = ConfirmCard()
        request = _request()
        card.show_request(request)
        _settled(card)
        card.keyPressEvent(_key(Qt.Key.Key_Return))
        assert request.result is True
        assert request.event.is_set()

    def test_show_does_not_activate(self, qt_app):
        calls = []
        card = ConfirmCard()
        card.activateWindow = lambda: calls.append(True)
        assert card.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        card.show_request(_request())
        assert calls == []
        card.hide()

    def test_resolved_request_is_not_shown(self, qt_app):
        """排队期间已被拒绝的请求不能再弹出来，卡片会落在一条点不动的命令上。"""
        card = ConfirmCard()
        request = _request()
        request.result = False
        request.event.set()

        card.show_request(request)

        assert card._request is None
        assert card.isVisible() is False

    def test_dismiss_leaves_request_unanswered(self, qt_app):
        """队列清空或请求被撤销：卡片收起，不写结果也不推进队列。"""
        card = ConfirmCard()
        advanced = []
        card.set_advance(lambda request: advanced.append(request))
        request = _request()
        card.show_request(request)

        card.dismiss()

        assert request.event.is_set() is False
        assert card._request is None
        assert card.isVisible() is False
        assert advanced == []

    def test_dismiss_ignores_other_request(self, qt_app):
        """迟到的清空信号不能把刚展示的新请求收掉。"""
        card = ConfirmCard()
        shown, stale = _request(), _request()
        card.show_request(shown)

        card.dismiss(stale)

        assert card._request is shown
        assert card.isVisible()
        card.hide()

    def test_close_equals_reject(self, qt_app):
        card = ConfirmCard()
        request = _request()
        card.show_request(request)
        card.close()
        assert request.result is False

    def test_countdown_zero_rejects(self, qt_app):
        card = ConfirmCard()
        request = _request(timeout_s=1)
        card.show_request(request)
        card._tick()
        assert request.result is False
        assert request.event.is_set()

    def test_reject_all_clears_queue(self, qt_app):
        card = ConfirmCard()
        calls = []
        card.set_reject_all(lambda: calls.append(True))
        request = _request()
        card.show_request(request)
        card._deny_all()
        assert request.result is False
        assert calls == [True]


class TestDrag:
    """卡片可拖动；每条请求重新定位到恋恋侧面。"""

    @staticmethod
    def _press(point: QPoint) -> QMouseEvent:
        return QMouseEvent(
            QEvent.Type.MouseButtonPress, QPointF(10, 10), QPointF(point),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier)

    @staticmethod
    def _move(point: QPoint) -> QMouseEvent:
        return QMouseEvent(
            QEvent.Type.MouseMove, QPointF(10, 10), QPointF(point),
            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier)

    @staticmethod
    def _release(point: QPoint) -> QMouseEvent:
        return QMouseEvent(
            QEvent.Type.MouseButtonRelease, QPointF(10, 10), QPointF(point),
            Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier)

    def _drag_to(self, card: ConfirmCard, target: QPoint) -> None:
        origin = card.frameGeometry().topLeft() + QPoint(10, 10)
        card.mousePressEvent(self._press(origin))
        card.mouseMoveEvent(self._move(origin + target - card.pos()))
        card.mouseReleaseEvent(self._release(origin + target - card.pos()))

    def test_drag_moves_card(self, qt_app):
        card = ConfirmCard()
        card.set_pet_rect_provider(lambda: QRect(100, 100, 200, 200))
        card.show_request(_request())
        area = QGuiApplication.primaryScreen().availableGeometry()
        target = QPoint(area.left() + 10, area.top() + 10)
        self._drag_to(card, target)
        assert card.pos() == target
        card.hide()

    def test_next_request_ignores_previous_position(self, qt_app):
        card = ConfirmCard()
        card.set_pet_rect_provider(lambda: QRect(100, 100, 200, 200))
        card.show_request(_request())
        expected = card.pos()
        area = QGuiApplication.primaryScreen().availableGeometry()
        self._drag_to(card, QPoint(area.left() + 10, area.top() + 10))
        card.show_request(_request())
        assert card.pos() == expected
        card.hide()

    def test_card_width_is_bounded(self, qt_app):
        card = ConfirmCard()
        long_argv = ["echo", "x" * 400]
        card.show_request(_request(command=" ".join(long_argv),
                                   argv=long_argv, routed=long_argv))
        assert card.width() <= confirm_card.CARD_MAX_WIDTH
        card.hide()
