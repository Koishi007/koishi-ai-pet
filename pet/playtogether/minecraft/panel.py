"""Minecraft 面板：连接设置、运行参数、状态显示与开始结束。"""

import json
import logging
import threading
from pathlib import Path

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (QCheckBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from pet import theme
from pet.config import config
from pet.playtogether.activity import ACTIVITY_LIMIT, format_rows
from pet.playtogether.launcher import start_playtogether, stop_playtogether
from pet.playtogether.minecraft import login, style

logger = logging.getLogger(__name__)

# 右列活动记录的宽度；面板总宽 = 左列 + 该宽度 + 间距与外边距
ACTIVITY_WIDTH = 340

PLAYTOGETHER_ID = "minecraft"


def config_path() -> Path:
    return Path(__file__).resolve().parent / "config.json"


def example_path() -> Path:
    return Path(__file__).resolve().parent / "config.example.json"


def load_game_config() -> dict:
    for candidate in (config_path(), example_path()):
        if candidate.is_file():
            try:
                return json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
    return {}


def save_game_config(values: dict) -> None:
    path = config_path()
    path.write_text(json.dumps(values, ensure_ascii=False, indent=4) + "\n",
                    encoding="utf-8")


class MinecraftPanel(QWidget):
    """四区域面板。状态经 `refresh()` 从会话快照读，不参与推进。"""

    # 登录子线程回调转主线程：跨线程只认信号，QTimer.singleShot 会丢
    login_code = Signal(str, str)
    login_done = Signal(str, str)
    # 起停会话要拉桥、等握手，最长 40 秒，不能在界面线程里做
    session_started = Signal(dict)
    session_stopped = Signal(dict)

    playtogether_id = PLAYTOGETHER_ID
    TITLE = "Minecraft"
    WIDTH = 806
    REFRESH_MS = 1000

    def __init__(self, session, parent=None):
        """`session` 是运行中的会话单例：状态从这里读，流水往这里写。"""
        super().__init__(parent)
        self._session = session
        self._connection_inputs: dict = {}
        self._game_config = load_game_config()
        self._starting = False
        self._stopping = False
        self._drag_pos: QPoint | None = None
        self._pet_window = None
        self._login = None
        self._login_account = ""
        self.setObjectName("playtogetherPanel")
        self.setWindowTitle(self.TITLE)
        self.setFixedWidth(self.WIDTH)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        self.login_code.connect(self._on_login_code)
        self.login_done.connect(self._on_login_done)

        self._build()
        self.setStyleSheet(style.BASE_QSS + style.FIELD_QSS + style.CHIP_QSS)
        self._timer = QTimer(self)
        self._timer.setInterval(self.REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()

        # 登录超时看门狗：用户在浏览器里迟迟不确认时收掉子进程
        self._login_timer = QTimer(self)
        self._login_timer.setSingleShot(True)
        self._login_timer.setInterval(login.LOGIN_TIMEOUT_S * 1000)
        self._login_timer.timeout.connect(self._on_login_timeout)
        self.session_started.connect(self._on_session_started)
        self.session_stopped.connect(self._on_session_stopped)
        self._refresh_login_state()
        self.refresh()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        bg = QWidget()
        bg.setObjectName("playtogetherBg")
        bg.setStyleSheet(style.PANEL_QSS)
        outer = QVBoxLayout(bg)
        outer.setContentsMargins(14, 4, 14, 12)
        outer.setSpacing(8)
        root.addWidget(bg)

        outer.addWidget(self._build_title_bar())
        outer.addLayout(self._build_rule())

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        row.addLayout(self._build_settings_column(), 0)
        row.addWidget(self._build_activity_column(), 1)
        outer.addLayout(row, 1)

    def _build_settings_column(self) -> QVBoxLayout:
        """左列：连接、运行参数、状态与起止按钮。"""
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self._bg_layout = column

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(6)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._form = form
        column.addLayout(form)

        self._add_section("连接")
        self._build_connection(form)
        self._add_section("运行参数")
        self._build_runtime(form)

        column.addWidget(self._section("状态"))
        column.addWidget(self._build_status())
        column.addStretch(1)
        column.addLayout(self._build_actions())

        for field in self._settings_widgets():
            if isinstance(field, QCheckBox):
                field.toggled.connect(self._autosave)
            else:
                field.editingFinished.connect(self._autosave)
        self._connection_inputs["auth_account"].editingFinished.connect(
            self._refresh_login_state)
        return column

    def _build_activity_column(self) -> QWidget:
        """右列：给人看的活动流水，不是原始日志。"""
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(self._section("运行记录"))

        self._activity_view = QPlainTextEdit()
        self._activity_view.setObjectName("activityView")
        self._activity_view.setReadOnly(True)
        self._activity_view.setMaximumBlockCount(ACTIVITY_LIMIT)
        self._activity_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._activity_view.setStyleSheet(style.ACTIVITY_QSS)
        self._activity_view.setMinimumWidth(ACTIVITY_WIDTH)
        layout.addWidget(self._activity_view, 1)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        hint = QLabel("最近的事件、脚本与模型动作")
        hint.setObjectName("hint")
        clear_btn = QPushButton("清空")
        clear_btn.setStyleSheet(style.BUTTON_QSS)
        clear_btn.clicked.connect(self._clear_activity)
        row.addWidget(hint)
        row.addStretch()
        row.addWidget(clear_btn)
        layout.addLayout(row)

        self._activity_version = 0
        return box

    def _clear_activity(self) -> None:
        """清空显示并同步清缓冲，避免下一轮又刷回来。"""
        self._session.clear_activity()
        self._activity_view.clear()
        self._activity_version = self._session.activity.version

    def _refresh_activity(self) -> None:
        """缓冲版本号变了才重绘；整段重画比逐行追加简单，条数有上限。"""
        activity = self._session.activity
        if activity.version == self._activity_version:
            return
        self._activity_version = activity.version
        rows = activity.rows()
        bar = self._activity_view.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        self._activity_view.setPlainText("\n".join(format_rows(rows)))
        if at_bottom:
            bar.setValue(bar.maximum())

    def _build_title_bar(self) -> QWidget:
        bar = QWidget()
        bar.setFixedHeight(theme.TITLE_BAR_H)
        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        title = QLabel(self.TITLE)
        title.setStyleSheet(
            f"font-size: 14px; font-weight: 800; color: {theme.INK};")
        row.addWidget(title)
        row.addStretch()
        btn_close = QPushButton("✕")
        btn_close.setFixedSize(34, 34)
        btn_close.setStyleSheet(style.CLOSE_QSS)
        btn_close.setToolTip("关闭面板")
        btn_close.clicked.connect(self.hide)
        row.addWidget(btn_close)
        return bar

    def _build_rule(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        rule = QWidget()
        rule.setFixedHeight(theme.BORDER)
        rule.setStyleSheet(f"background:{theme.INK};")
        row.addWidget(rule)
        return row

    def _add_section(self, text: str) -> None:
        """分区标题跨两列，起分隔作用。"""
        self._form.addRow(self._section(text))

    def _section(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("sectionTitle")
        return label

    @staticmethod
    def _help_label(tip: str) -> QLabel:
        """方框问号，悬停显示说明。"""
        label = QLabel("?")
        label.setFixedSize(14, 14)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setCursor(Qt.CursorShape.WhatsThisCursor)
        label.setStyleSheet(style.HELP_QSS)
        label.setToolTip(tip)
        return label

    def _with_help(self, field: QWidget, tip: str) -> QWidget:
        """输入框右侧跟一个问号，说明写在 tooltip 里。"""
        container = QWidget()
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(field, 1)
        row.addWidget(self._help_label(tip))
        return container

    def _build_connection(self, form: QFormLayout) -> None:
        self._connection_inputs["host"] = QLineEdit(
            self._game_config.get("host", "127.0.0.1"))
        port = QLineEdit(str(self._game_config.get("port", 25565)))
        port.setValidator(QIntValidator(1, 65535, port))
        self._connection_inputs["port"] = port
        self._connection_inputs["username"] = QLineEdit(
            self._game_config.get("username", "Koishi"))
        version = QLineEdit(self._game_config.get("version", ""))
        version.setPlaceholderText("留空自动探测")
        self._connection_inputs["version"] = version
        account = QLineEdit(self._game_config.get("auth_account", ""))
        account.setPlaceholderText("留空为离线登录")
        self._connection_inputs["auth_account"] = account
        owners = QLineEdit("，".join(self._game_config.get("owner_names") or []))
        owners.setPlaceholderText("留空则回应所有人")
        self._connection_inputs["owner_names"] = owners

        form.addRow("服务器地址", self._with_help(
            self._connection_inputs["host"],
            "Minecraft 服务器的 IP 或域名；本机服务器填 127.0.0.1"))
        form.addRow("端口", self._with_help(
            port, "服务器监听端口，默认 25565；服务器用其他端口时按实际填"))
        form.addRow("游戏内名字", self._with_help(
            self._connection_inputs["username"],
            "离线登录时的玩家名。填写登录账号后以正版档案里的名字为准，此项不生效"))
        form.addRow("协议版本", self._with_help(
            version, "服务器版本；留空由桥自动探测，连不上时再手动填，如 1.20.4"))
        form.addRow("主人名单", self._with_help(
            owners,
            "只回应这些玩家，多个用逗号分隔；留空则回应所有人。"
            "名单外的发言只作旁听，不叫醒她。公共服建议填写，否则每句聊天都会叫醒她"))
        self._login_btn = QPushButton("登录")
        self._login_btn.setStyleSheet(style.BUTTON_QSS)
        self._login_btn.clicked.connect(self._on_login_btn)
        account_row = QWidget()
        account_layout = QHBoxLayout(account_row)
        account_layout.setContentsMargins(0, 0, 0, 0)
        account_layout.setSpacing(6)
        account_layout.addWidget(account, 1)
        account_layout.addWidget(self._login_btn)
        account_layout.addWidget(self._help_label(
            "填正版账号的登录邮箱后点「登录」，浏览器会打开授权页；"
            "留空则离线登录，只能进 online-mode=false 的服务器"))

        self._login_hint = QLabel("")
        self._login_hint.setObjectName("hint")
        self._login_hint.setVisible(False)

        account_box = QWidget()
        account_box_layout = QVBoxLayout(account_box)
        account_box_layout.setContentsMargins(0, 0, 0, 0)
        account_box_layout.setSpacing(2)
        account_box_layout.addWidget(account_row)
        account_box_layout.addWidget(self._login_hint)

        form.addRow("登录账号", account_box)

    def _build_runtime(self, form: QFormLayout) -> None:
        self._entries = self._int_field(10, 2000, "context_entries",
                                        config.PLAYTOGETHER_CONTEXT_ENTRIES)
        self._tokens = self._int_field(1024, 200000, "context_tokens",
                                       config.PLAYTOGETHER_CONTEXT_TOKENS)
        self._commands = QCheckBox("允许执行服务器指令")
        self._commands.setChecked(bool(self._game_config.get("allow_commands", False)))

        form.addRow("上下文条数", self._with_help(
            self._entries, "单次调用注入的上下文上限，超出后丢最旧的，10~2000"))
        form.addRow("token预算", self._with_help(
            self._tokens, "会话上下文占用的 token 上限，默认 32768；要求模型窗口至少 64K"))
        form.addRow("OP 指令", self._with_help(
            self._commands,
            "打开后模型可以用 command 执行白名单内的指令（give / tp / time / summon / "
            "locate / effect / enchant / setblock 等），带 @ 的选择器与 fill / kill 一律拒绝"))

    def _int_field(self, low: int, high: int, key: str, default: int) -> QLineEdit:
        """整数输入：与设置页一致，用 QLineEdit 加范围校验，不用 QSpinBox。"""
        field = QLineEdit(str(self._game_config.get(key, default)))
        field.setValidator(QIntValidator(low, high, field))
        return field

    def _build_status(self) -> QWidget:
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self._status_chip = QLabel("未开始")
        self._status_chip.setObjectName("statusChip")
        self._message = QLabel("")
        self._message.setObjectName("hint")
        self._message.setWordWrap(True)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self._status_chip)
        row.addStretch()
        layout.addLayout(row)
        layout.addWidget(self._message)
        return box

    def _build_actions(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(6)
        self._start_btn = QPushButton("开始")
        self._start_btn.setObjectName("primary")
        self._start_btn.setStyleSheet(style.PRIMARY_BUTTON_QSS)
        self._start_btn.clicked.connect(self.start_session)
        self._stop_btn = QPushButton("结束")
        self._stop_btn.setStyleSheet(style.BUTTON_QSS)
        self._stop_btn.clicked.connect(self.stop_session)
        row.addWidget(self._start_btn)
        row.addWidget(self._stop_btn)
        row.addStretch()
        return row

    def set_pet_window(self, window):
        """装配处注入桌宠窗口，供贴边定位。"""
        self._pet_window = window

    def showEvent(self, event):
        super().showEvent(event)
        self._place_near_pet()

    def _place_near_pet(self) -> None:
        """定位到桌宠右侧；屏幕放不下时放左侧，再不行居中。"""
        pet = self._pet_window
        if pet is not None and pet.isVisible():
            geo = pet.geometry()
            x = geo.right() + 10
            y = geo.top()
            screen = pet.screen()
            if screen:
                avail = screen.availableGeometry()
                if x + self.width() > avail.right():
                    x = max(avail.left(), geo.left() - self.width() - 10)
                y = min(max(avail.top(), y), avail.bottom() - self.height())
            self.move(x, y)
            return
        from PySide6.QtWidgets import QApplication

        screen = QApplication.primaryScreen()
        if screen:
            available = screen.availableGeometry()
            self.move(available.center() - self.rect().center())

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None:
            delta = event.globalPosition().toPoint() - self._drag_pos
            self.move(self.pos() + delta)
            self._drag_pos = event.globalPosition().toPoint()
            event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_pos = None
        event.accept()

    def start_login(self) -> None:
        """正版登录：拉起设备码授权并打开浏览器，进度与结果回到按钮下方。"""
        account = self._connection_inputs["auth_account"].text().strip()
        if not account:
            self._show_login_hint("先填登录账号再点登录")
            return
        if self._login is not None:
            self._show_login_hint("正在等待授权，先完成浏览器里的确认")
            return
        if not login.node_available():
            self._show_login_hint("未找到 node，先安装 Node.js 18 以上版本")
            return

        self._login = login.LoginProcess(
            account, login.auth_directory(), node=config.PLAY_BRIDGE_NODE)
        self._login_account = account
        self._login_btn.setEnabled(False)
        self._show_login_hint("正在申请设备码…")
        try:
            self._login.start(
                on_code=lambda url, code: self.login_code.emit(url, code),
                on_done=lambda profile, error: self.login_done.emit(profile, error))
        except Exception as e:
            self._login = None
            self._login_account = ""
            self._login_btn.setEnabled(True)
            self._show_login_hint(f"拉起登录进程失败：{e}")
            return
        self._login_timer.start()

    def _logged_in(self) -> bool:
        """已登录 = 填了账号、存在缓存，且缓存就是该账号的。"""
        account = self._connection_inputs["auth_account"].text().strip()
        if not account or not login.has_cache(login.auth_directory()):
            return False
        cached = login.cached_account(login.auth_directory())
        return not cached or cached == account

    def _on_login_btn(self) -> None:
        """登录态下按钮是「退出登录」，否则是「登录」。"""
        if self._logged_in():
            self.logout()
        else:
            self.start_login()

    def logout(self) -> None:
        """退出登录：清缓存，按钮与提示回到未登录态。"""
        if self._login is not None:
            self._login.stop()
            self._login = None
        login.clear_cache(login.auth_directory())
        self._refresh_login_state()
        self._show_login_hint("已退出登录")
        QTimer.singleShot(1500, self._clear_logout_hint)

    def _clear_logout_hint(self) -> None:
        if self._login_hint.text() == "已退出登录":
            self._login_hint.setText("")
            self._login_hint.setVisible(False)

    def _refresh_login_state(self) -> None:
        """按账号与缓存切换按钮文案，并常驻登录态提示。"""
        if self._logged_in():
            self._login_btn.setText("退出登录")
            self._login_hint.setText("已登录")
            self._login_hint.setToolTip("正版账号已登录，token 缓存在应用数据目录")
            self._login_hint.setVisible(True)
        else:
            self._login_btn.setText("登录")
            self._login_hint.setText("")
            self._login_hint.setVisible(False)

    def closeEvent(self, event):
        """面板销毁前收掉登录子进程，避免子线程往已删除的控件发信号。"""
        if self._login is not None:
            self._login.stop()
            self._login = None
        super().closeEvent(event)

    def _show_login_hint(self, text: str) -> None:
        """登录相关提示写在按钮下方；单行显示，完整内容挂 tooltip。"""
        self._login_hint.setText(text)
        self._login_hint.setToolTip(text)
        self._login_hint.setVisible(True)

    def _on_login_code(self, url: str, code: str) -> None:
        if self._copy_to_clipboard(code):
            self._show_login_hint(f"已自动复制设备码 {code}，请去浏览器授权")
        else:
            self._show_login_hint(f"设备码 {code}，复制到浏览器里授权")
        self._message.setText(f"没打开浏览器就手动访问 {url}")
        login.open_browser(url)

    @staticmethod
    def _copy_to_clipboard(text: str) -> bool:
        """复制到剪贴板；无剪贴板的环境下返回 False。"""
        from PySide6.QtWidgets import QApplication

        clipboard = QApplication.clipboard()
        if clipboard is None:
            return False
        clipboard.setText(text)
        return clipboard.text() == text

    def _on_login_done(self, profile: str, error: str) -> None:
        self._login_timer.stop()
        self._login = None
        self._login_btn.setEnabled(True)
        if error:
            self._show_login_hint(f"登录失败：{error}")
            return
        if self._login_account:
            login.remember_account(login.auth_directory(), self._login_account)
        self._login_account = ""
        self._refresh_login_state()
        self._message.setText("")

    def _on_login_timeout(self) -> None:
        if self._login is None:
            return
        self._login.stop()
        self._login = None
        self._login_btn.setEnabled(True)
        self._show_login_hint("登录超时，需要时重新点登录")

    def save_settings(self) -> None:
        """写回游戏私有配置；改动要重连才生效。"""
        values = dict(self._game_config)
        values["host"] = self._connection_inputs["host"].text().strip()
        values["port"] = self._read_int(self._connection_inputs["port"], 25565)
        values["username"] = self._connection_inputs["username"].text().strip()
        values["version"] = self._connection_inputs["version"].text().strip()
        account = self._connection_inputs["auth_account"].text().strip()
        values["auth_account"] = account
        values["auth"] = "microsoft" if account else "offline"
        raw = self._connection_inputs["owner_names"].text()
        values["owner_names"] = [
            part.strip() for part in raw.replace(",", "，").split("，") if part.strip()]
        values["context_entries"] = self._read_int(
            self._entries, config.PLAYTOGETHER_CONTEXT_ENTRIES)
        values["context_tokens"] = self._read_int(
            self._tokens, config.PLAYTOGETHER_CONTEXT_TOKENS)
        values["allow_commands"] = self._commands.isChecked()
        try:
            save_game_config(values)
            self._game_config = values
        except OSError as e:
            self._message.setText(f"保存失败：{e}")
            return

    def _autosave(self) -> None:
        """字段失焦即写入，短暂提示后清除；与 bilibili 面板同一套做法。"""
        self.save_settings()
        self._message.setText("已保存，重连后生效")
        QTimer.singleShot(1500, self._clear_message)

    def _clear_message(self) -> None:
        if self._message.text().startswith("已保存"):
            self._message.setText("")

    @staticmethod
    def _read_int(field: QLineEdit, default: int) -> int:
        """读整数输入框；留空或超范围时回退默认值。"""
        if not field.hasAcceptableInput():
            return default
        return int(field.text())

    def start_session(self) -> None:
        """起会话：拉桥与握手要几十秒，放后台线程，结果经信号回主线程。"""
        if self._starting or self._stopping:
            return
        self._starting = True
        self._set_busy("正在连接游戏…")
        threading.Thread(target=self._start_worker, daemon=True).start()

    def _start_worker(self) -> None:
        try:
            result = start_playtogether(PLAYTOGETHER_ID)
        except Exception as e:
            logger.warning(f"[minecraft] start failed: {e}")
            result = {"headline": f"开始失败：{e}"}
        self.session_started.emit(result)

    def _on_session_started(self, result: dict) -> None:
        self._starting = False
        self._message.setText(result.get("headline", ""))
        self.refresh()

    def stop_session(self) -> None:
        """结束会话：同样放后台，避免关桥阻塞界面。"""
        if self._starting or self._stopping:
            return
        self._stopping = True
        self._set_busy("正在结束…")
        threading.Thread(target=self._stop_worker, daemon=True).start()

    def _stop_worker(self) -> None:
        try:
            result = stop_playtogether(PLAYTOGETHER_ID)
        except Exception as e:
            logger.warning(f"[minecraft] stop failed: {e}")
            result = {"headline": f"结束失败：{e}"}
        self.session_stopped.emit(result)

    def _on_session_stopped(self, result: dict) -> None:
        self._stopping = False
        self._message.setText(result.get("headline", ""))
        self.refresh()

    def _set_busy(self, text: str) -> None:
        """进入忙碌态：按钮状态由 `refresh()` 按起停标志统一给出。"""
        self._message.setText(text)
        self.refresh()
        if text:
            self._message.setText(text)

    def _settings_widgets(self) -> list:
        """设置区控件：会话期间禁用，改动要重连才生效。"""
        return [*self._connection_inputs.values(), self._entries, self._tokens, self._commands]

    def refresh(self) -> None:
        """刷新状态区、活动记录，并切换设置区的可用性。"""
        self._refresh_activity()
        snapshot = self._session.snapshot()
        running = bool(snapshot.get("active"))
        for widget in self._settings_widgets():
            widget.setEnabled(not running)
        busy = self._starting or self._stopping
        self._start_btn.setEnabled(not running and not busy)
        self._stop_btn.setEnabled(running and not busy)

        if not running:
            self._status_chip.setText("连接中" if busy else "未开始")
            return
        hold = snapshot.get("hold") or ""
        self._status_chip.setText(f"进行中{'·' + hold if hold else ''}")
