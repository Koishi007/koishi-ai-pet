import ctypes
import logging
import os
import sys
import tempfile
import time

from PySide6.QtWidgets import QLabel, QVBoxLayout, QMenu, QApplication
from PySide6.QtCore import (Qt, QPoint, QPointF, QDateTime, QTimer, QSize, Property,
                            QPropertyAnimation, QEasingCurve, Signal)
from PySide6.QtGui import (QMouseEvent, QAction, QPainter, QPainterPath, QColor, QPen,
                           QDragEnterEvent, QDragMoveEvent, QDragLeaveEvent, QDropEvent, QRegion,
                           QKeySequence, QShortcut)
from pet.agent.state import PetState
from pet.ui.base_window import TransparentWindow
from pet.ui.pet_animations import PetAnimator
from pet.ui.particle import ParticleWidget
from pet.ui.swing import SwingController
from pet import theme
from pet.ui.styles import MENU_QSS, MENU_SOLID_QSS
from pet.ui.settings_window import SettingsWindow
from pet.ui.file_drop_handler import FileDropHandler, paths_from_mime
from pet.ui.edge_dock import dock_x, pick_dock_side, edge_mask_rect
from pet.action import PetActions, ActionQueue, outcome
from pet.action.registry import EDGE_ACTION_NAMES
from pet.brain.prompts import (INTERACT_GRABBED, INTERACT_RELEASED,
                               INTERACT_WINDOW_DISAPPEARED, interact_file_reject_prompt)
from pet.tools.registry import TOOL_REGISTRY
from pet.playtogether import get_playtogether_session
from pet.playtogether.playtogether_catalog import find_playtogether, registered_playtogethers
from pet.playtogether.launcher import can_auto_install, check_dependencies, missing_report
from pet.playtogether.bridge_install import InstallProcess
from pet.config import config

logger = logging.getLogger(__name__)

_R = 14  # 菜单圆角半径


class _FlatMenuBase(QMenu):
    """扁平圆角菜单基类 — Windows 下自绘圆角背景，macOS 走原生。"""

    def __init__(self, title="", parent=None):
        super().__init__(title, parent)
        self._is_win = sys.platform == "win32"
        self.setStyleSheet(MENU_QSS if self._is_win else MENU_SOLID_QSS)
        if self._is_win:
            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.Popup
                | Qt.WindowType.NoDropShadowWindowHint
            )
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def paintEvent(self, event):
        if not self._is_win:
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # 四边各留 1px，描边不会被窗口边界裁掉一半
        path = QPainterPath()
        path.addRoundedRect(self.rect().adjusted(1, 1, -2, -2), _R, _R)
        painter.fillPath(path, QColor(theme.SURFACE))
        painter.setPen(QPen(QColor(theme.INK), theme.BORDER))
        painter.drawPath(path)
        painter.setClipPath(path)
        super().paintEvent(event)

    def sizeHint(self):
        s = super().sizeHint()
        return QSize(s.width() + 4, s.height() + 4) if self._is_win else s


class StickyMenu(_FlatMenuBase):
    """点击 checkable 项时不关闭菜单。"""

    def mouseReleaseEvent(self, event: QMouseEvent):
        action = self.actionAt(event.pos())
        if action is not None and action.isCheckable():
            action.toggle()
        else:
            super().mouseReleaseEvent(event)


class _SpriteLabel(QLabel):
    """宠物贴图：按呼吸姿态绘制（上抬 + 缩放），不动窗口以免干扰重力判定。"""

    # 摆动旋转锚点在贴图内的纵向比例（头部抓取点），PetWindow 的抓取偏移共用
    GRAB_ANCHOR_Y = 0.16

    dpr_outdated = Signal(float)  # 窗口 DPR 与帧贴图生成时不一致时发出

    # 点击 Q 弹的形变幅度
    _TAP_SQUASH = 0.9
    _TAP_OVERSHOOT = 1.03
    _TAP_DURATION_MS = 450
    # 1:1 绘制时 Qt 走整数 blit，QPointF 的小数位移会被取整；DPR>1 或镜像时
    # 矩阵本就非单位、会走采样路径。乘极小缩放补齐 1:1 这一档。
    _SUBPIXEL_NUDGE = 1.0 + 1e-6

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pose: tuple[float, float, float] = (0, 1.0, 1.0)
        self._swing: float = 0.0
        self._tap_scale: float = 1.0
        self._tap_anim: QPropertyAnimation | None = None
        self._flip: bool = False

    def set_pose(self, dy: float, scale_x: float, scale_y: float):
        pose = (dy, scale_x, scale_y)
        if pose != self._pose:
            self._pose = pose
            self.update()

    def set_swing(self, angle_deg: float):
        if angle_deg != self._swing:
            self._swing = angle_deg
            self.update()

    def set_flip(self, flip: bool):
        """贴左边时水平镜像；贴右边保持原图。"""
        if flip != self._flip:
            self._flip = flip
            self.update()

    def play_tap_bounce(self):
        """单击（摸头）的 Q 弹：瞬时压扁后衰减回弹，与呼吸姿态相乘。"""
        anim = QPropertyAnimation(self, b"tap_scale", self)
        anim.setDuration(self._TAP_DURATION_MS)
        anim.setKeyValueAt(0.0, self._TAP_SQUASH)
        anim.setKeyValueAt(0.30, self._TAP_OVERSHOOT)
        anim.setKeyValueAt(0.60, 0.97)
        anim.setKeyValueAt(0.80, 1.02)
        anim.setKeyValueAt(1.0, 1.0)
        self._tap_scale = self._TAP_SQUASH  # 起手立即压扁，不等动画首帧
        self.update()
        anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)
        self._tap_anim = anim

    def _get_tap_scale(self) -> float:
        return self._tap_scale

    def _set_tap_scale(self, value: float):
        if value != self._tap_scale:
            self._tap_scale = value
            self.update()

    tap_scale = Property(float, _get_tap_scale, _set_tap_scale)

    def paintEvent(self, event):
        pixmap = self.pixmap()
        # 帧 DPR 与窗口不符时上报，由上层重建；本帧照常绘制，不等新帧
        if pixmap is not None and not pixmap.isNull():
            if abs(pixmap.devicePixelRatio() - self.devicePixelRatioF()) > 0.01:
                self.dpr_outdated.emit(self.devicePixelRatioF())
        if pixmap is None or (self._pose == (0, 1.0, 1.0) and self._tap_scale == 1.0
                              and self._swing == 0.0 and not self._flip):
            super().paintEvent(event)
            return

        dy, scale_x, scale_y = self._pose
        scale_x *= self._tap_scale
        scale_y *= self._tap_scale
        # Qt6 的 QPixmap.width()/height() 返回设备像素，帧贴图带 DPR（高DPI适配），
        # 需除回逻辑像素再计算，否则 dpr>1 时贴图会画偏
        dpr = pixmap.devicePixelRatio() or 1.0
        pm_w = pixmap.width() / dpr
        pm_h = pixmap.height() / dpr
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        left = round((self.width() - pm_w) / 2)
        top = dy
        # 以脚底中点为锚点缩放：横向居中、纵向站在原处，不会沉下去
        anchor_x = left + pm_w / 2
        anchor_y = top + pm_h
        painter.translate(anchor_x, anchor_y)
        painter.scale(scale_x * self._SUBPIXEL_NUDGE, scale_y * self._SUBPIXEL_NUDGE)
        painter.translate(-anchor_x, -anchor_y)
        # 摆动绕头部抓取点旋转：θ 右偏为正；Qt 正角在屏幕上为顺时针，会把
        # 锚点下方的身体转向左侧，因此绘制取负角
        if self._swing != 0.0:
            grab_y = top + pm_h * self.GRAB_ANCHOR_Y
            painter.translate(anchor_x, grab_y)
            painter.rotate(-self._swing)
            painter.translate(-anchor_x, -grab_y)
        if self._flip:
            painter.translate(self.width(), 0)
            painter.scale(-1, 1)
        # QPointF 重载支持亚像素定位：浮点呼吸位移平滑渲染，不取整成方波
        painter.drawPixmap(QPointF(left, top), pixmap)
        painter.end()


class PetWindow(TransparentWindow):
    # 拖拽抓取点在窗口内的相对位置：水平居中、纵向与摆动锚点同高（头部）
    _GRAB_RATIO_X = 0.5
    _GRAB_RATIO_Y = _SpriteLabel.GRAB_ANCHOR_Y
    _GRAB_GUARD_MS = 100  # 抓取守卫轮询间隔

    dock_changed = Signal(object)  # "left" / "right" / None
    dep_install_done = Signal(str)  # 依赖安装结束，参数是错误消息（空串表示成功）

    def __init__(self):
        super().__init__()
        self._setup_ui()
        self._grab_local: QPoint | None = None
        self._chat_bubble = None
        self._feed_bubble = None
        self._music_bubble = None
        self._file_bubble = None
        self._speech_bubble = None
        self._emotion_bubble = None
        self._agent = None
        self._debug_window = None
        self._log_window = None
        self._terminal_window = None
        self._confirm_card = None
        self._chat_history_window = None
        self._memory_window = None
        self._playtogether_panels: dict = {}
        self._dep_install = None
        self._dep_entry = None
        self._install_dialog = None
        self._log_relay = None
        self._app = None
        self._event_reaction = False
        self._mouse_penetration = False  # 鼠标穿透开关，默认关
        self._dock_side: str = ""        # "" / "left" / "right"
        self._dock_anim: QPropertyAnimation | None = None
        self._outcomes_done: set[str] = set()  # 本轮已结算过产出的动作（每轮每个动作最多一条事件）
        self._fall_started_at: float | None = None  # 本次下落起点（monotonic），落地时结算
        self.dep_install_done.connect(self._on_dep_install_done)
        self._await_fall_down = False               # 落地跌倒播放中，等它播完再恢复队列
        self._drag_history: list = []  # [(坐标点, 时间戳毫秒), ...]
        self._press_pos: QPoint | None = None  # 按下时的全局坐标
        self._frame_dpr_rebuild: float = 0.0  # 上一次按 DPR 重建帧时的窗口 DPR
        self._click_timer = QTimer(self)       # 单击检测定时器
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(200)      # 200ms 内无移动 → 判定为单击
        self._click_timer.timeout.connect(self._on_click_confirmed)
        self._grab_guard = QTimer(self)         # 左键释放事件丢失时补结算抓取
        self._grab_guard.setInterval(self._GRAB_GUARD_MS)
        self._grab_guard.timeout.connect(self._check_grab_button)
        self._PROMPT_GRABBED = INTERACT_GRABBED
        self._PROMPT_RELEASED = INTERACT_RELEASED
        self._PROMPT_WINDOW_DISAPPEARED = INTERACT_WINDOW_DISAPPEARED
        self._file_drop = FileDropHandler(
            hover_state=self._file_drop_state,
            is_busy=self._file_drop_busy,
            on_show_bubble=self._show_file_bubble,
            on_reject=self._reject_file_drop,
            on_busy_event=self._note_file_drop_busy,
            on_show_busy=self._show_busy_bubble,
        )
        self.setAcceptDrops(True)
        # 截图通常在剪贴板里，按 Ctrl+V 与拖入等价
        self._paste_path = ""
        self._paste_shortcut = QShortcut(QKeySequence.StandardKey.Paste, self)
        self._paste_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._paste_shortcut.activated.connect(self._paste_files)

    def set_chat_bubble(self, chat_bubble):
        """注入 ChatBubble 引用。"""
        self._chat_bubble = chat_bubble

    def set_feed_bubble(self, feed_bubble):
        """注入 FeedBubble 引用。"""
        self._feed_bubble = feed_bubble

    def set_music_bubble(self, music_bubble):
        """注入 MusicBubble 引用。"""
        self._music_bubble = music_bubble

    def set_file_bubble(self, file_bubble):
        """注入 FileBubble 引用。"""
        self._file_bubble = file_bubble

    def set_speech_bubble(self, speech_bubble):
        """注入 SpeechBubble 引用。"""
        self._speech_bubble = speech_bubble

    def set_emotion_bubble(self, emotion_bubble):
        """注入 EmotionBubble 引用。"""
        self._emotion_bubble = emotion_bubble

    def set_agent(self, agent):
        """注入 PetAgent 引用，供右键菜单与确认卡片使用。"""
        self._agent = agent
        agent.confirm_requested.connect(self._show_confirm_card)

    @property
    def agent(self):
        """只读访问当前 agent。"""
        return self._agent

    def set_app(self, app):
        """注入 QApplication 引用，供退出按钮使用。"""
        self._app = app

    @property
    def dock_side(self) -> str:
        """贴边侧别："" / "left" / "right"。"""
        return self._dock_side

    @property
    def is_docked(self) -> bool:
        return bool(self._dock_side)

    def dock_to(self, side: str, center_y: bool = False):
        """贴到屏幕左/右边缘；center_y 为真时把 y 移到可用区垂直中点（仅右键菜单用）"""
        if side not in ("left", "right") or self._dock_side == side:
            return
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()

        if self._dock_anim is not None:
            self._dock_anim.stop()
            self._dock_anim = None
        if self._dock_side:
            self.clearMask()
        self._dock_side = side
        self.pet_actions.set_dock_side(side)
        self.pet_label.set_flip(side == "left")
        self.action_queue.clear()
        self.swing_ctrl.land()
        self.pet_actions.gravity.enable(False)
        self.pet_actions.gravity.reset_motion()
        self.pet_actions.idle()
        self.dock_changed.emit(side)

        target_x = dock_x(side, geo.left(), geo.right(), self.width())
        target_y = self.y()
        if center_y:
            bottom_lim = geo.bottom() - self.height()
            target_y = max(geo.top(),
                           min(geo.center().y() - self.height() // 2, bottom_lim))
        if abs(self.x() - target_x) <= 1 and abs(self.y() - target_y) <= 1:
            self._finish_dock(side)
            return
        anim = QPropertyAnimation(self, b"pos", self)
        anim.setDuration(180)
        anim.setStartValue(self.pos())
        anim.setEndValue(QPoint(target_x, target_y))
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.finished.connect(lambda s=side: self._finish_dock(s))
        self._dock_anim = anim
        anim.start()

    def _finish_dock(self, side: str):
        if self._dock_side != side:
            return
        self._dock_anim = None
        x, y, w, h = edge_mask_rect(side, self.width(), self.height())
        self.setMask(QRegion(x, y, w, h))

    def undock(self, resume_gravity: bool = True):
        """解除贴边；拖拽入口传 resume_gravity=False，由拖拽逻辑接管重力。"""
        if not self._dock_side:
            return
        if self._dock_anim is not None:
            self._dock_anim.stop()
            self._dock_anim = None
            # 淡入可能挂在移动动画的 finished 上，动画被停就不会再触发
            if self.windowOpacity() < 1.0:
                self.pet_actions.fade_in()
        self.clearMask()
        self.pet_label.set_flip(False)
        self.pet_actions.set_dock_side("")
        self._dock_side = ""
        self.dock_changed.emit(None)
        self.action_queue.clear()
        if resume_gravity:
            self.pet_actions.gravity.enable(True)
        self.pet_actions.idle()

    def apply_scale(self):
        """按当前挡位刷新窗口与当前动作，淡出淡入过渡。"""
        size = config.PET_WIDTH
        if self.width() == size and self.height() == size:
            return
        if not self.isVisible():
            self._resize_window(size)
            return
        self.pet_actions.fade_out(150, callback=lambda: self._finish_scale(size))

    def _finish_scale(self, size: int):
        self._resize_window(size)
        self.pet_actions.fade_in()

    def _resize_window(self, size: int):
        center = self.geometry().center()
        if self._dock_anim is not None:
            self._dock_anim.stop()
            self._dock_anim = None
        self.setFixedSize(size, size)
        self.pet_anim.rebuild_frames()

        screen = self.screen() or QApplication.primaryScreen()
        geo = screen.availableGeometry() if screen is not None else None
        if self._dock_side and geo is not None:
            x = dock_x(self._dock_side, geo.left(), geo.right(), size)
            y = self.y()
        else:
            x, y = center.x() - size // 2, center.y() - size // 2
        if geo is not None:
            x = min(max(x, geo.left()), geo.right() - size + 1)
            y = min(max(y, geo.top()), geo.bottom() - size + 1)
        self.move(x, y)
        if self._dock_side:
            self._finish_dock(self._dock_side)

    def _on_edge_hit(self, side: str):
        """甩飞撞到屏幕边缘：吸附。"""
        self.dock_to(side)

    def _dock_nearest(self):
        """右键菜单贴边：只比水平方向，中心落在中线时取右侧"""
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        center_x = self.x() + self.width() // 2
        side = "left" if center_x < geo.center().x() else "right"
        self.pet_actions.fade_out(callback=lambda: self._dock_after_fade(side))

    def _dock_after_fade(self, side: str):
        """淡出结束后贴上边缘，移动动画播完再淡入；淡出期间被抓取则放弃贴边。"""
        if self._grab_local is not None:
            self.pet_actions.fade_in()
            return
        self.dock_to(side, center_y=True)
        anim = self._dock_anim
        if anim is None:
            self.pet_actions.fade_in()
        else:
            anim.finished.connect(lambda: self.pet_actions.fade_in())

    def enterEvent(self, event):
        """鼠标进入桌宠区域时显示聊天、喂食和音乐按钮。

        文件气泡显示期间让位：两者位置相邻，共存会互相遮挡并争抢鼠标。
        """
        if self._grab_local is None and not self._file_bubble_visible():
            if self._chat_bubble:
                self._chat_bubble.show_bubble()
            if self._feed_bubble:
                self._feed_bubble.show_bubble()
            if self._music_bubble:
                self._music_bubble.show_bubble()
        super().enterEvent(event)

    def _file_bubble_visible(self) -> bool:
        return bool(self._file_bubble and self._file_bubble.isVisible())

    def leaveEvent(self, event):
        """鼠标离开桌宠区域时延迟隐藏。"""
        if self._chat_bubble:
            self._chat_bubble.schedule_hide()
        if self._feed_bubble:
            self._feed_bubble.schedule_hide()
        if self._music_bubble:
            self._music_bubble.schedule_hide()
        super().leaveEvent(event)

    def _setup_ui(self):
        self.setFixedSize(config.PET_WIDTH, config.PET_HEIGHT)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.pet_label = _SpriteLabel()
        self.pet_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.pet_label)

        self.pet_anim = PetAnimator(parent=self)
        self.pet_anim.frame_changed.connect(self.pet_label.setPixmap)
        self.pet_anim.pose_changed.connect(self.pet_label.set_pose)
        self.pet_label.dpr_outdated.connect(self._on_frame_dpr_outdated)
        self.swing_ctrl = SwingController(self.x, parent=self)
        self.swing_ctrl.swing_changed.connect(self.pet_label.set_swing)
        self.particles = ParticleWidget(self)
        self.pet_actions = PetActions(self, self.pet_anim, parent=self)
        self.action_queue = ActionQueue(self.pet_actions, parent=self)

        self.pet_actions.gravity.falling_started.connect(self._on_falling_started)
        self.pet_actions.gravity.landed.connect(self._on_landed)
        self.pet_anim.animation_finished.connect(self._on_anim_finished)
        self.action_queue.action_started.connect(self._on_action_started)
        self.action_queue.action_finished.connect(self._on_action_finished)
        self.pet_actions.gravity.standing_lost.connect(self._on_standing_lost)
        self.pet_actions.gravity.edge_hit.connect(self._on_edge_hit)

        # 初始位置：屏幕中央
        screen = QApplication.primaryScreen()
        if screen:
            geo = screen.availableGeometry()
            x = (geo.width() - config.PET_WIDTH) // 2
            y = (geo.height() - config.PET_HEIGHT) // 2
            self.move(x, y)

        if not self.pet_anim.play("idle"):
            self._use_emoji_fallback()

    def _use_emoji_fallback(self):
        self.pet_label.setText("\U0001f436")
        font = self.pet_label.font()
        font.setPointSize(48)
        self.pet_label.setFont(font)

    def _on_frame_dpr_outdated(self, dpr: float):
        """帧贴图 DPR 与窗口不符时按新 DPR 重建。"""
        if dpr == self._frame_dpr_rebuild:
            return
        self._frame_dpr_rebuild = dpr
        self.pet_anim.rebuild_frames()

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.globalPosition().toPoint()
            self._drag_history.clear()
            if self._chat_bubble:
                self._chat_bubble.hide_bubble()
            if self._feed_bubble:
                self._feed_bubble.hide_bubble()
            if self._music_bubble:
                self._music_bubble.hide_bubble()
            if self._file_bubble:
                self._file_bubble.hide_bubble()
            # 先启动单击检测定时器，等待判断是单击还是拖拽
            self._click_timer.start()
        elif event.button() == Qt.MouseButton.RightButton:
            self._show_context_menu(event.globalPosition().toPoint())

    def _start_drag(self):
        """确认为拖拽：激活抓取状态。"""
        self._grab_local = QPoint(
            round(config.PET_WIDTH * self._GRAB_RATIO_X),
            round(config.PET_HEIGHT * self._GRAB_RATIO_Y),
        )
        self.undock(resume_gravity=False)
        self.pet_actions.gravity.enable(False)
        # 先清空再暂停：clear 会复位暂停态，按住期间的新动作靠 pause 只入队不执行
        self.action_queue.clear()
        self.action_queue.pause()
        self.swing_ctrl.begin()
        self.pet_actions.grabbed()
        self._grab_guard.start()
        logger.info("[PetWindow] grabbed")
        if self._agent:
            self._agent.note_event("grabbed")  # 事件记录独立于 LLM 反应开关
            if self._event_reaction:
                self._agent.trigger("interact", hint=self._PROMPT_GRABBED, is_play_loading=False, thinking=False, enable_tools=False)

    def _on_click_confirmed(self):
        """200ms 内无移动，判定为单击（摸头），并提升心理状态。"""
        self._press_pos = None
        self.pet_label.play_tap_bounce()
        self.particles.spawn("hearts")
        if self._agent is not None:
            self._agent.note_head_pat()
            self._agent.mood.modify_sanity(1.0)
            self._agent.mood.modify_joy(1.0)

    def mouseMoveEvent(self, event: QMouseEvent):
        # 若单击定时器还在跑，检查是否已移动足够距离以判定为拖拽
        if self._click_timer.isActive() and self._press_pos is not None:
            delta = event.globalPosition().toPoint() - self._press_pos
            if delta.manhattanLength() >= 5:
                self._click_timer.stop()
                self._start_drag()
        if self._grab_local is not None:
            new_pos = event.globalPosition().toPoint() - self._grab_local
            self.move(new_pos)
            now = QDateTime.currentMSecsSinceEpoch()
            self._drag_history.append((new_pos, now))
            if len(self._drag_history) > 10:
                self._drag_history.pop(0)

    def mouseReleaseEvent(self, event: QMouseEvent):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        # 若单击定时器还在跑（松开很快，未触发移动），也当单击处理
        if self._click_timer.isActive():
            self._click_timer.stop()
            self._on_click_confirmed()
            return
        if self._grab_local is None:
            return
        self._end_grab(*self._release_velocity())

    def _check_grab_button(self):
        """抓取守卫：左键已松开但释放事件没到，补结算。"""
        if self._grab_local is None:
            self._grab_guard.stop()
            return
        if QApplication.mouseButtons() & Qt.MouseButton.LeftButton:
            return
        logger.info("[PetWindow] 左键释放事件丢失，按当前状态结束抓取")
        self._end_grab(*self._release_velocity())

    def _release_velocity(self) -> tuple[float, float]:
        """最近 150ms 的拖拽速度（px/s）；采样不足或停顿时为 0。"""
        now = QDateTime.currentMSecsSinceEpoch()
        recent = [(p, t) for p, t in self._drag_history if now - t <= 150]
        if len(recent) < 2:
            return 0.0, 0.0
        p1, t1 = recent[0]
        p2, t2 = recent[-1]
        dt = (t2 - t1) / 1000.0
        if dt <= 0.005:
            return 0.0, 0.0
        return (p2.x() - p1.x()) / dt, (p2.y() - p1.y()) / dt

    def _end_grab(self, vx: float = 0.0, vy: float = 0.0):
        """结束抓取：恢复队列与重力，按速度决定贴边或抛出。"""
        self._grab_guard.stop()
        self._grab_local = None
        self.action_queue.resume()
        self.swing_ctrl.release()
        self._drag_history.clear()
        speed = (vx ** 2 + vy ** 2) ** 0.5
        side = None
        screen = self.screen() or QApplication.primaryScreen()
        if config.EDGE_DOCK_ENABLED and speed <= 80 and screen is not None:
            geo = screen.availableGeometry()
            side = pick_dock_side(self.x(), self.width(), geo.left(), geo.right(),
                                  config.EDGE_DOCK_SNAP_PX)
        if side:
            self.dock_to(side)
        else:
            self.pet_actions.gravity.enable(True)
            if speed > 80:
                self.pet_actions.gravity.apply_impulse(vx, vy)
        logger.info(f"[PetWindow] released speed={speed:.0f}px/s flick={speed > 80} dock={side or ''}")
        if self._agent:
            self._agent.note_event("released")
            if self._event_reaction and not side:
                self._agent.trigger("interact", hint=self._PROMPT_RELEASED, is_play_loading=False, thinking=False)

    # 拖入文件

    @staticmethod
    def _accept_copy(event) -> None:
        """统一以复制语义接受拖放"""
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def dragEnterEvent(self, event: QDragEnterEvent):
        if not self._file_drop.accept_hover(bool(paths_from_mime(event.mimeData()))):
            event.ignore()
            return
        self._accept_copy(event)

    def dragMoveEvent(self, event: QDragMoveEvent):
        # 不接受则收不到 dropEvent（设计文档 §0.1）
        self._accept_copy(event)

    def dragLeaveEvent(self, event: QDragLeaveEvent):
        event.accept()

    def dropEvent(self, event: QDropEvent):
        self._accept_copy(event)
        self._file_drop.handle_drop(paths_from_mime(event.mimeData()))

    def _file_drop_state(self) -> tuple[bool, bool]:
        """（功能开关, 鼠标穿透）：两项任一为真都走忽略分支。"""
        return bool(config.FILE_DROP_ENABLED), bool(self._mouse_penetration)

    def _paste_files(self) -> None:
        """剪贴板按拖入处理：有本地文件就用路径，只有位图就落成临时 PNG。"""
        enabled, penetration = self._file_drop_state()
        if not enabled or penetration:
            return
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return
        paths = paths_from_mime(clipboard.mimeData())
        if not paths:
            image = clipboard.image()
            if image is None or image.isNull():
                return
            path = self._save_pasted_image(image)
            if not path:
                return
            paths = [path]
        self._file_drop.handle_drop(paths)

    def _save_pasted_image(self, image) -> str:
        """剪贴板位图落到临时文件；上一次那张没人用了，先删掉。"""
        previous, self._paste_path = self._paste_path, ""
        if previous:
            try:
                os.remove(previous)
            except OSError:
                logger.debug(f"[PetWindow] 清理粘贴临时文件失败：{previous}")
        path = os.path.join(tempfile.gettempdir(),
                            f"koishi-paste-{int(time.time() * 1000)}.png")
        if not image.save(path, "PNG"):
            logger.info("[PetWindow] 剪贴板图片保存失败")
            return ""
        self._paste_path = path
        return path

    def _file_drop_busy(self) -> bool:
        """忙态：脑线程占用中，即 INTERACTING（请求已发出未返回）或 AUTONOMOUS（自主决策进行中）。"""
        agent = self._agent
        if agent is None:
            return False
        return agent.state_machine.state in (PetState.INTERACTING, PetState.AUTONOMOUS)

    def _hide_hover_bubbles(self) -> None:
        """收起 chat / feed / music 三个悬空气泡，给文件气泡让位。"""
        for bubble in (self._chat_bubble, self._feed_bubble, self._music_bubble):
            if bubble:
                bubble.hide_bubble()

    def _show_file_bubble(self, refs) -> None:
        """放下通过：先收起三个悬空气泡，再显示文件气泡"""
        self._hide_hover_bubbles()
        if self._file_bubble:
            self._file_bubble.show_files(refs)

    def _show_busy_bubble(self, paths) -> None:
        """忙态放下：复用文件气泡提示收不下，不打断脑线程。"""
        self._hide_hover_bubbles()
        if self._file_bubble:
            self._file_bubble.show_busy(paths)

    def _reject_file_drop(self, reason: str, names=()) -> None:
        """三类硬边界拒收：发一次快速交互请求，姿态与数值交给模型决定。"""
        if self._agent is None:
            return
        # 文件动作不做冷却：同一个文件重复拖入各触发一次
        self._agent.trigger("interact", hint=interact_file_reject_prompt(reason, names),
                            delay_ms=150, cooldown_ms=0, is_play_loading=False,
                            thinking=False, enable_tools=False)

    def _note_file_drop_busy(self, text: str) -> None:
        """忙态不请求即时反应（通道在 INTERACTING 状态自我丢弃），改写一次性事件。"""
        if self._agent is not None:
            self._agent.note_once_event("file_drop_busy", text)

    def _show_context_menu(self, pos):
        """右键菜单。"""
        if self._grab_local is not None:
            # 菜单会接管鼠标，抓取无法继续跟随；先结束抓取，避免桌宠停在半空
            self._end_grab()
        menu = _FlatMenuBase()

        if self._agent:
            # 自主决策开关（mid 已暂停 → 显示"开启"，运行中 → 显示"关闭"）
            mid_paused = self._agent.scheduler.is_mid_paused()
            toggle_sched = QAction("开启自主行动" if mid_paused else "关闭自主行动")
            toggle_sched.triggered.connect(self._toggle_scheduler)
            menu.addAction(toggle_sched)

            # 中断当前调用（没有可中断的调用时禁用）
            interrupt_action = QAction("中断当前调用")
            interrupt_action.setEnabled(self._agent.can_interrupt())
            interrupt_action.triggered.connect(self._interrupt_current_call)
            menu.addAction(interrupt_action)

            # 调试窗口
            debug_action = QAction("调试面板")
            debug_action.triggered.connect(self._show_debug_window)
            menu.addAction(debug_action)

            # 日志窗口
            log_action = QAction("日志")
            log_action.triggered.connect(self._show_log_window)
            menu.addAction(log_action)

            # 终端窗口
            terminal_action = QAction("终端")
            terminal_action.triggered.connect(self._show_terminal_window)
            menu.addAction(terminal_action)

            # 对话历史窗口
            history_action = QAction("对话历史")
            history_action.triggered.connect(self._show_chat_history)
            menu.addAction(history_action)

            # 记忆管理窗口
            memory_action = QAction("记忆管理")
            memory_action.triggered.connect(self._show_memory_window)
            menu.addAction(memory_action)

            # 设置窗口
            settings_action = QAction("设置")
            settings_action.triggered.connect(lambda: self._open_settings())
            menu.addAction(settings_action)

            # 一起玩子菜单：每款已登记的游戏一项，点开该游戏面板
            play_menu = self._build_playtogether_menu(menu)
            if play_menu is not None:
                menu.addMenu(play_menu)

            # 工具子菜单（每工具支持独立子菜单）
            tool_menu = StickyMenu("工具", menu)
            for name in TOOL_REGISTRY.tool_names:
                tool = TOOL_REGISTRY.get_tool(name)
                if not tool:
                    continue
                if tool.meta:
                    continue  # 元工具（如 tool_search、food），始终启用不可禁用

                # 工具开关（可勾选）
                tool_action = tool_menu.addAction(name)
                tool_action.setCheckable(True)
                tool_action.setChecked(TOOL_REGISTRY.is_enabled(name))
                tool_action.toggled.connect(
                    lambda checked, n=name: TOOL_REGISTRY.set_enabled(n, checked))

                # 如果有子菜单项，附加到动作上
                if tool.menu_items:
                    sub_menu = _FlatMenuBase(name)
                    for item in tool.menu_items:
                        sub_action = sub_menu.addAction(item["label"])
                        sub_action.triggered.connect(item["handler"])
                    tool_action.setMenu(sub_menu)

            menu.addMenu(tool_menu)

            # 互动反应开关
            on = self._event_reaction
            toggle_mouse = QAction("关闭互动反应" if on else "开启互动反应")
            toggle_mouse.triggered.connect(self._toggle_event_reaction)
            menu.addAction(toggle_mouse)

            if self._dock_side:
                dock_action = QAction("离开边缘")
                dock_action.triggered.connect(lambda: self.undock())
                menu.addAction(dock_action)
            elif config.EDGE_DOCK_ENABLED and self._grab_local is None:
                # 拖拽中抓取点仍活跃，贴边位置会被后续 move 覆盖
                dock_action = QAction("贴到屏幕边缘")
                dock_action.triggered.connect(lambda: self._dock_nearest())
                menu.addAction(dock_action)

            # 与 Ctrl+V、拖入共用 _paste_files
            paste_action = QAction("粘贴剪切板")
            paste_action.triggered.connect(self._paste_files)
            menu.addAction(paste_action)

            menu.addSeparator()

        # 隐藏 / 退出
        hide_action = QAction("隐藏桌宠")
        hide_action.triggered.connect(self.hide)
        menu.addAction(hide_action)

        if hasattr(self, "quit_fn"):
            quit_action = QAction("退出")
            quit_action.triggered.connect(self.quit_fn)
            menu.addAction(quit_action)

        menu.exec(pos)

    def _interrupt_current_call(self):
        if self._agent:
            self._agent.interrupt_current_call()

    def _toggle_scheduler(self):
        scheduler = self._agent.scheduler
        if scheduler.is_mid_paused():
            scheduler.resume_mid()
            self._agent.trigger_once(2000)
        else:
            scheduler.pause_mid()

    def _open_settings(self):
        SettingsWindow.show_instance(self._agent, self)

    def _toggle_event_reaction(self):
        self._event_reaction = not self._event_reaction
        logger.info(f"Event reaction {'enabled' if self._event_reaction else 'disabled'}")

    def _show_debug_window(self):
        if self._debug_window is None:
            from pet.ui.debug_window import DebugWindow
            self._debug_window = DebugWindow(self, agent=self._agent)
        self._debug_window.show()
        self._debug_window.activateWindow()
        self._debug_window.raise_()

    def set_log_relay(self, relay):
        self._log_relay = relay

    def _notify_missing_deps(self, entry, missing):
        """依赖缺失：能自动装就给「自动安装」，否则只说明手工怎么做。"""
        from pet.ui.ink_dialog import Answer, ask, notify

        report = missing_report(missing)
        if not can_auto_install(missing):
            notify(self, title=f"{entry.label} 缺少依赖",
                   text=f"{report}\n\n装好后重新点开这个菜单项。",
                   warning=True, center_on_screen=True)
            return
        answer = ask(self, title=f"{entry.label} 缺少依赖",
                     text=f"{report}\n\n点「自动安装」由桌宠装好，之后就能开始游戏。",
                     accept="自动安装", reject="稍后", default=Answer.ACCEPT,
                     warning=True, center_on_screen=True,
                     close_returns=Answer.REJECT)
        if answer != Answer.ACCEPT:
            return
        self._install_deps(entry)

    def _install_deps(self, entry):
        """安装期间再来一次直接忽略；`_dep_install` 非空即表示还在装。"""
        if self._dep_install is not None:
            return
        proc = InstallProcess()
        self._dep_install = proc
        self._dep_entry = entry
        proc.start(on_done=lambda error: self.dep_install_done.emit(error))
        self._show_install_wait(entry)

    def _show_install_wait(self, entry):
        """安装中另开一个模态提示，装完由结果提示替换。"""
        from pet.ui.ink_dialog import Answer, InkDialog
        from pet.ui.qss import BUTTON_QSS

        dialog = InkDialog(
            self, title=f"正在安装 {entry.label} 依赖",
            text="首次安装要下载依赖包，可能要几分钟，完成后会自动提示。",
            buttons=[(Answer.REJECT, "后台继续", BUTTON_QSS)],
            default=Answer.REJECT, center_on_screen=True)
        self._install_dialog = dialog
        dialog.exec()
        self._install_dialog = None

    def _on_dep_install_done(self, error: str):
        from pet.ui.ink_dialog import notify

        entry, self._dep_entry = self._dep_entry, None
        self._dep_install = None
        if self._install_dialog is not None:
            self._install_dialog.reject()
            self._install_dialog = None
        if entry is None:
            return
        if error:
            notify(self, title="依赖安装失败",
                   text=f"{error}\n\n检查网络后重新点开菜单项再试一次。",
                   warning=True, center_on_screen=True)
            return
        notify(self, title="依赖安装完成", text=f"{entry.label} 的依赖已装好。",
               center_on_screen=True)
        self._show_playtogether_panel(entry.playtogether_id)

    def _build_playtogether_menu(self, parent):
        """一起玩子菜单：遍历已登记的游戏，菜单项与工具子菜单同形。"""
        entries = registered_playtogethers()
        if not entries:
            return None
        play_menu = StickyMenu("一起玩", parent)
        for entry in entries:
            action = play_menu.addAction(entry.label)
            action.triggered.connect(
                lambda checked=False, e=entry: self._show_playtogether_panel(e.playtogether_id))
        return play_menu

    def _show_playtogether_panel(self, playtogether_id: str):
        """展示该游戏的面板；首次打开时才创建。依赖不全则弹提示不打开。"""
        entry = find_playtogether(playtogether_id)
        if entry is None:
            return
        missing = check_dependencies(entry)
        if missing:
            self._notify_missing_deps(entry, missing)
            return

        panel = self._playtogether_panels.get(playtogether_id)
        if panel is None:
            if entry.panel_factory is None:
                return
            panel = entry.panel_factory(get_playtogether_session())
            self._playtogether_panels[playtogether_id] = panel
        panel.show()
        panel.activateWindow()
        panel.raise_()

    def _show_log_window(self):
        if self._log_window is None:
            from pet.ui.log_window import LogWindow
            self._log_window = LogWindow(self._log_relay)
        self._log_window.show()
        self._log_window.activateWindow()
        self._log_window.raise_()

    def _show_terminal_window(self):
        if self._terminal_window is None:
            from pet.ui.terminal_window import TerminalWindow
            self._terminal_window = TerminalWindow(
                quit_fn=getattr(self, "quit_fn", None),
                restart_fn=getattr(self, "restart_fn", None))
        self._terminal_window.show()
        self._terminal_window.activateWindow()
        self._terminal_window.raise_()

    def _show_confirm_card(self, request):
        """展示一条命令确认请求；卡片是单例，队列推进时只更新内容。"""
        if self._confirm_card is None:
            from pet.ui.confirm_card import ConfirmCard
            card = ConfirmCard()
            card.set_pet_rect_provider(self.frameGeometry)
            if self._agent is not None:
                card.set_advance(self._agent.next_confirm)
                card.set_reject_all(
                    lambda: self._agent.reject_pending_confirms("deny all"))
                # 队列被整体清空或请求被撤销时，卡片不能停在一条已经作废的命令上
                self._agent.confirm_cleared.connect(card.dismiss)
            self._confirm_card = card
        self._confirm_card.show_request(request)

    def _show_chat_history(self):
        if self._chat_history_window is None:
            from pet.ui.chat_history import ChatHistoryWindow
            store = self._agent.conversation_store if self._agent else None
            if store is None:
                return
            self._chat_history_window = ChatHistoryWindow(store)
        self._chat_history_window.show()
        self._chat_history_window.activateWindow()
        self._chat_history_window.raise_()

    def _show_memory_window(self):
        if self._memory_window is None:
            from pet.ui.memory_window import MemoryWindow
            self._memory_window = MemoryWindow(self._agent)
        self._memory_window.show()
        self._memory_window.activateWindow()
        self._memory_window.raise_()

    def _on_falling_started(self):
        self._fall_started_at = time.monotonic()
        self._await_fall_down = False  # 上一次的等待随新一次下落作废
        self.action_queue.pause()

    def _on_landed(self):
        self.particles.spawn("dust")
        self.swing_ctrl.land()  # 落地即归正，残余摆角不拖到落地之后
        fall_seconds = time.monotonic() - self._fall_started_at if self._fall_started_at else 0.0
        self._fall_started_at = None
        self._await_fall_down = False
        # 长时间下落先播跌倒动作，播完再恢复队列
        if fall_seconds >= config.FALL_DOWN_SECONDS and self.pet_actions.fall_down():
            if self._agent:
                self._agent.note_once_event("fall_down")
            self._await_fall_down = True
            return
        self.action_queue.resume()

    def _on_anim_finished(self, action: str):
        if action == "fall_down" and self._await_fall_down:
            self._await_fall_down = False
            logger.info("[PetWindow] fall_down 播放完成，恢复动作队列")
            self.action_queue.resume()

    def on_action_batch_started(self):
        """agent 一轮动作即将入队：清空产出标记。

        标记在入队时重置、在动作结束时使用，中间隔着一个队列周期，所以上一轮
        还没跑完的动作可能占掉新一轮的名额。不为此引入轮次编号，接受该偏差。
        """
        self._outcomes_done.clear()

    def _on_action_started(self, name: str):
        """动作开始时结算声明了 timing=start 的产出（玩法见 pet.action.outcome）。"""
        self._settle_outcome(name, outcome.TIMING_START)

    def _on_action_finished(self, name: str):
        """动作正常结束时结算它的产出（默认时机，玩法见 pet.action.outcome）。

        每轮每个动作最多结算一次，注入方式由玩法声明（一次性 / 窗口期）。
        """
        self._settle_outcome(name, outcome.TIMING_END)

    def _settle_outcome(self, name: str, timing: str):
        """按玩法声明的时机结算产出：时机对不上就留给另一个入口。

        去重按「有事件文本产出」计数：只做副作用、不注入事件的玩法（如 calling 的通知）
        每次触发都结算。
        """
        if not self._agent or name in self._outcomes_done:
            return
        spec = outcome.outcome_for(name)
        if spec is None or spec.timing != timing:
            return
        try:
            text = spec.handler()
        except Exception:
            # 槽里抛异常会顺信号冒泡进 Qt 事件循环，产出失败不该牵连调用方
            logger.exception(f"[PetWindow] 动作 '{name}' 的产出结算失败，已跳过")
            return
        if not text:
            return
        self._outcomes_done.add(name)
        if spec.once:
            self._agent.note_once_event(name, text)
        else:
            self._agent.note_event(name, text)
        if spec.effect is not None:
            try:
                effect_name = spec.effect()
            except Exception:
                logger.exception(f"[PetWindow] 动作 '{name}' 的特效结算失败，已跳过")
                return
            if effect_name:
                self.particles.spawn(effect_name)

    def _on_standing_lost(self, window_title: str):
        """站立窗口消失/被遮挡时，触发 LLM 交互反应。"""
        hint = self._PROMPT_WINDOW_DISAPPEARED
        if window_title:
            hint += f"\n消失的窗口标题：「{window_title}」"
        logger.info(f"[PetWindow] standing_lost: \"{window_title}\"")
        if self._agent:
            self._agent.note_event("window_lost")
            self._agent.note_event("fall", "你从窗口上掉了下来")
            if self._event_reaction:
                self._agent.trigger("interact", hint=hint, is_play_loading=False, thinking=False, enable_tools=False)


    def queue_enqueue(self, method: str, *args, **kwargs):
        self.action_queue.enqueue(method, *args, **kwargs)

    def queue_enqueue_action(self, name: str, args: tuple, kwargs: dict):
        if self._dock_side and name not in EDGE_ACTION_NAMES:
            logger.info(f"[PetWindow] docked, drop action '{name}'")
            return
        self.action_queue.enqueue(name, *args, **kwargs)

    def queue_start(self):
        self.action_queue.start()

    def queue_stop(self):
        self.action_queue.stop()

    def queue_clear(self):
        self.action_queue.clear()

    def shutdown(self):
        # 先断队列再停动画：stop 会发 animation_finished，避免队列在退出途中又推进一个动作
        self._grab_guard.stop()
        if self._dock_anim is not None:
            self._dock_anim.stop()
            self._dock_anim = None
        self.action_queue.clear()
        self.pet_anim.stop()
        self.pet_actions.gravity.enable(False)

    def hide(self):
        self.particles.hide()
        if self._chat_bubble:
            self._chat_bubble.hide()
        if self._feed_bubble:
            self._feed_bubble.hide()
        if self._music_bubble:
            self._music_bubble.hide()
        if self._file_bubble:
            self._file_bubble.hide_bubble()
        if self._speech_bubble:
            self._speech_bubble.hide()
        if self._emotion_bubble:
            self._emotion_bubble.hide()
        super().hide()

    @property
    def mouse_penetration(self) -> bool:
        """鼠标穿透当前状态。"""
        return self._mouse_penetration

    def set_mouse_penetration(self, enabled: bool):
        """开启/关闭鼠标穿透：开启后窗口不接收任何鼠标事件，点击穿透到下层。"""
        self._mouse_penetration = enabled
        if sys.platform == "win32":
            try:
                hwnd = int(self.winId())
                if not hwnd:
                    return
                GWL_EXSTYLE = -20
                WS_EX_TRANSPARENT = 0x00000020
                user32 = ctypes.windll.user32
                style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                if enabled:
                    style |= WS_EX_TRANSPARENT
                else:
                    style &= ~WS_EX_TRANSPARENT
                user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
            except Exception as e:
                logger.warning(f"[PetWindow] set_mouse_penetration({enabled}) failed: {e}")
        else:
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, enabled)
        logger.info(f"[PetWindow] mouse_penetration={enabled}")

    def show(self):
        super().show()
        if self._mouse_penetration:
            self.set_mouse_penetration(True)
