"""日志窗口"""

import logging
from collections import deque

from PySide6.QtCore import Qt, Signal, QObject, QPoint
from PySide6.QtGui import QFont, QTextCursor, QIcon
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QTextEdit, QPushButton, QLabel,
)
from pet import theme
from pet.log_utils import Base64TruncatingFormatter
from pet.ui.frame import paint_ink_frame
from pet.ui.ink_button import InkButton
from pet.ui.qss import TITLE_LABEL_QSS, app_stylesheet
from pet.ui.styles import (
    ICON_PATH, LOG_ICON_PATH, TEXTEDIT_QSS, BUTTON_PRIMARY_QSS, COMBOBOX_QSS,
    SCROLLBAR_QSS,
    make_minimize_button, make_close_button, ensure_taskbar_icon,
)
from pet.ui.widgets import NoWheelComboBox, make_icon_badge



class LogRelay(QObject):
    """跨线程日志桥接器"""

    log_received = Signal(str)

    _LEVELS = {
        "DEBUG": logging.DEBUG,
        "INFO": logging.INFO,
        "WARNING": logging.WARNING,
        "ERROR": logging.ERROR,
    }

    def __init__(self, buffer_size: int = 2000, parent=None):
        super().__init__(parent)
        self._widget: QWidget | None = None
        self._handler: LogWindowHandler | None = None
        self._buffer: deque[str] = deque(maxlen=buffer_size)
        self.log_received.connect(self._on_log_received)

    def set_widget(self, widget: QWidget):
        self._widget = widget
        while self._buffer:
            widget.append_log(self._buffer.popleft())

    def set_handler(self, handler: "LogWindowHandler"):
        self._handler = handler

    def set_level(self, level_name: str):
        """热切换日志级别 (DEBUG/INFO/WARNING/ERROR)。"""
        level = self._LEVELS.get(level_name)
        if level is not None and self._handler:
            self._handler.setLevel(level)

    def current_level_name(self) -> str:
        if self._handler:
            for name, val in self._LEVELS.items():
                if val == self._handler.level:
                    return name
        return "INFO"

    def _on_log_received(self, formatted: str):
        if self._widget:
            self._widget.append_log(formatted)
        else:
            self._buffer.append(formatted)



class LogWindowHandler(logging.Handler):
    """自定义 logging.Handler — 仅 INFO 及以上，格式化后经由 LogRelay 进入 GUI。"""

    def __init__(self, relay: LogRelay, level=logging.INFO):
        super().__init__(level=level)
        self._relay = relay
        self.setFormatter(Base64TruncatingFormatter(
            "[%(asctime)s] [%(levelname)-5s] [%(name)s] %(message)s",
            datefmt="%H:%M:%S",
        ))

    def emit(self, record: logging.LogRecord):
        try:
            self._relay.log_received.emit(self.format(record))
        except Exception:
            self.handleError(record)



_MAX_BLOCK_COUNT = 5000



class LogWindow(QWidget):
    """INFO 日志查看窗口"""

    def __init__(self, relay: LogRelay, parent=None):
        super().__init__(parent)
        self.setWindowTitle("日志")
        self.setObjectName("LogWindowRoot")
        self.setMinimumSize(520, 350)
        self.resize(620, 440)

        # 无边框 + 透明背景（用于 paintEvent 画圆角）
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Window
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self.setStyleSheet(app_stylesheet())

        # 窗口图标 (与托盘一致)
        try:
            self.setWindowIcon(QIcon(ICON_PATH))
        except Exception:
            pass

        header = QWidget()
        header.setObjectName("LogHeader")
        header.setFixedHeight(theme.TITLE_BAR_H)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(3, 0, 0, 0)
        header_layout.setSpacing(8)

        header_layout.addWidget(make_icon_badge(LOG_ICON_PATH))

        title_label = QLabel("日志")
        title_label.setStyleSheet(TITLE_LABEL_QSS)
        header_layout.addWidget(title_label)

        header_layout.addStretch()

        header_layout.addWidget(make_minimize_button(self))

        header_layout.addWidget(make_close_button(self, on_close=self.hide))

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)

        self._level_combo = NoWheelComboBox()
        self._level_combo.addItems(["DEBUG", "INFO", "WARNING", "ERROR"])
        self._level_combo.setCurrentText(relay.current_level_name())
        self._level_combo.setStyleSheet(COMBOBOX_QSS)
        self._level_combo.currentTextChanged.connect(relay.set_level)
        toolbar.addWidget(self._level_combo)

        toolbar.addStretch()

        clear_btn = InkButton("清空")
        clear_btn.setStyleSheet(BUTTON_PRIMARY_QSS)
        clear_btn.clicked.connect(self._clear)
        toolbar.addWidget(clear_btn)

        self._log_view = QTextEdit()
        self._log_view.setReadOnly(True)
        self._log_view.setUndoRedoEnabled(False)  # 防止 undo stack 随 trim 无限增长
        self._log_view.setFont(QFont("Consolas", 10))
        self._log_view.setStyleSheet(TEXTEDIT_QSS + SCROLLBAR_QSS + f"""
            QTextEdit {{
                background: {theme.SURFACE_WARM};
            }}
        """)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 4, 8 + theme.SHADOW_WINDOW,
                                8 + theme.SHADOW_WINDOW)
        root.setSpacing(6)
        root.addWidget(header)
        root.addLayout(toolbar)
        root.addWidget(self._log_view)

        header.mousePressEvent = self._header_press
        header.mouseMoveEvent = self._header_move
        self._drag_pos: QPoint | None = None

        # 绑定 relay
        relay.set_widget(self)

    def showEvent(self, event):
        super().showEvent(event)
        ensure_taskbar_icon(self)


    def paintEvent(self, event):
        paint_ink_frame(self)


    def _header_press(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint()

    def _header_move(self, event):
        if self._drag_pos is not None:
            delta = event.globalPosition().toPoint() - self._drag_pos
            self.move(self.pos() + delta)
            self._drag_pos = event.globalPosition().toPoint()


    def append_log(self, formatted: str):
        """由 LogRelay 调用（主线程安全）。"""
        self._log_view.append(formatted)
        self._trim_if_needed()

    def _clear(self):
        self._log_view.clear()


    def _trim_if_needed(self):
        doc = self._log_view.document()
        total = doc.blockCount()
        if total <= _MAX_BLOCK_COUNT:
            return
        excess = total - _MAX_BLOCK_COUNT
        # 一次性选中所有超标块并删除（比逐行删快 100 倍）
        cursor = QTextCursor(doc.firstBlock())
        cursor.movePosition(
            QTextCursor.MoveOperation.NextBlock,
            QTextCursor.MoveMode.KeepAnchor, excess - 1
        )
        cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
        cursor.removeSelectedText()
        cursor.deleteChar()

    def closeEvent(self, event):
        if event.spontaneous():
            self.hide()
            event.ignore()
        else:
            event.accept()
