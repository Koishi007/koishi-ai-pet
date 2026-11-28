"""Minecraft 面板：连接设置、运行参数、状态显示与开始结束。

面板自己承担发起与操作：自己建控件、自己读写配置、自己发开始与结束请求，
不向适配器要任何表单描述。适配器只管观察与节奏。

`ARCH005` 按路径形状放行本文件：四段且末段为 `panel.py`。
"""

import json
import logging
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSpinBox, QVBoxLayout, QWidget)

from pet.config import config
from pet.playtogether import get_game_session
from pet.playtogether.games import start_game, stop_game

logger = logging.getLogger(__name__)

GAME_ID = "minecraft"
GAME_TITLE = "Minecraft 陪玩"

# 会话运行期间禁用的设置项：改了要重连才生效
_CONNECTION_KEYS = ("host", "port", "username", "version", "auth")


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

    REFRESH_MS = 1000

    def __init__(self, parent=None):
        super().__init__(parent)
        self._connection_inputs: dict = {}
        self._game_config = load_game_config()
        self._build()
        self._timer = QTimer(self)
        self._timer.setInterval(self.REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)
        layout.addWidget(self._build_connection())
        layout.addWidget(self._build_runtime())
        layout.addWidget(self._build_status())
        layout.addLayout(self._build_actions())

    def _build_connection(self) -> QWidget:
        box = QWidget()
        form = QFormLayout(box)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self._connection_inputs["host"] = QLineEdit(self._game_config.get("host", "127.0.0.1"))
        self._connection_inputs["port"] = QSpinBox()
        self._connection_inputs["port"].setRange(1, 65535)
        self._connection_inputs["port"].setValue(int(self._game_config.get("port", 25565)))
        self._connection_inputs["username"] = QLineEdit(
            self._game_config.get("username", "Koishi"))
        self._connection_inputs["version"] = QLineEdit(self._game_config.get("version", ""))
        self._connection_inputs["version"].setPlaceholderText("留空自动探测")

        form.addRow("服务器地址", self._connection_inputs["host"])
        form.addRow("端口", self._connection_inputs["port"])
        form.addRow("用户名", self._connection_inputs["username"])
        form.addRow("协议版本", self._connection_inputs["version"])

        self._enabled_box = QCheckBox("启用 Minecraft 接入")
        self._enabled_box.setChecked(bool(self._game_config.get("enabled")))
        form.addRow("", self._enabled_box)
        return box

    def _build_runtime(self) -> QWidget:
        box = QWidget()
        form = QFormLayout(box)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self._initiative = QSpinBox()
        self._initiative.setRange(1, 10)
        self._initiative.setValue(int(config.PLAY_INITIATIVE))
        self._entries = QSpinBox()
        self._entries.setRange(10, 2000)
        self._entries.setValue(int(config.PLAY_CONTEXT_ENTRIES))
        self._tokens = QSpinBox()
        self._tokens.setRange(1024, 200000)
        self._tokens.setSingleStep(1024)
        self._tokens.setValue(int(config.PLAY_CONTEXT_TOKENS))

        form.addRow("主动性档位", self._initiative)
        form.addRow("上下文条目", self._entries)
        form.addRow("上下文 token", self._tokens)
        return box

    def _build_status(self) -> QWidget:
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        self._status_label = QLabel("未开始")
        self._status_label.setWordWrap(True)
        self._status_label.setStyleSheet("color: #555;")
        self._queue_label = QLabel("")
        self._queue_label.setStyleSheet("color: #777; font-size: 11px;")
        layout.addWidget(self._status_label)
        layout.addWidget(self._queue_label)
        return box

    def _build_actions(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self._start_btn = QPushButton("开始陪玩")
        self._start_btn.clicked.connect(self.start_session)
        self._stop_btn = QPushButton("结束")
        self._stop_btn.clicked.connect(self.stop_session)
        self._save_btn = QPushButton("保存设置")
        self._save_btn.clicked.connect(self.save_settings)
        row.addWidget(self._start_btn)
        row.addWidget(self._stop_btn)
        row.addWidget(self._save_btn)
        return row

    def save_settings(self) -> None:
        """写回游戏私有配置与全局运行参数。

        运行期改动要重连才生效，因此会话中禁用设置区。
        """
        values = dict(self._game_config)
        values["enabled"] = self._enabled_box.isChecked()
        values["host"] = self._connection_inputs["host"].text().strip()
        values["port"] = self._connection_inputs["port"].value()
        values["username"] = self._connection_inputs["username"].text().strip()
        values["version"] = self._connection_inputs["version"].text().strip()
        values.setdefault("auth", "offline")
        try:
            save_game_config(values)
            self._game_config = values
        except OSError as e:
            self._status_label.setText(f"保存失败：{e}")
            return
        config.save("PLAY_INITIATIVE", self._initiative.value())
        config.save("PLAY_CONTEXT_ENTRIES", self._entries.value())
        config.save("PLAY_CONTEXT_TOKENS", self._tokens.value())
        self._status_label.setText("设置已保存，重连后生效")

    def start_session(self) -> None:
        result = start_game(GAME_ID)
        self._status_label.setText(result.get("headline", ""))
        self.refresh()

    def stop_session(self) -> None:
        result = stop_game(GAME_ID)
        self._status_label.setText(result.get("headline", ""))
        self.refresh()

    def refresh(self) -> None:
        """刷新状态区并切换设置区的可用性。"""
        session = get_game_session()
        snapshot = session.snapshot()
        running = bool(snapshot.get("active"))
        for widget in self._connection_inputs.values():
            widget.setEnabled(not running)
        self._enabled_box.setEnabled(not running)
        self._start_btn.setEnabled(not running)
        self._stop_btn.setEnabled(running)

        if not running:
            self._status_label.setText("未开始")
            self._queue_label.setText("")
            return
        hold = snapshot.get("hold") or ""
        phase = snapshot.get("phase") or "空闲"
        inbox = snapshot.get("inbox") or {}
        self._status_label.setText(
            f"陪玩中　状态 {phase}" + (f"　停牌 {hold}" if hold else ""))
        self._queue_label.setText(
            f"队列 {inbox.get('size', 0)} 条，其中待唤醒 {inbox.get('waking', 0)} 条")
