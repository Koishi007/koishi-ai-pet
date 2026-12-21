"""模拟桌宠受重力下落，可站立在其他窗口上。"""

import logging
from dataclasses import dataclass

from PySide6.QtCore import QTimer, QObject, Signal, QPropertyAnimation, QPoint
from PySide6.QtWidgets import QWidget, QApplication

from pet.brain.window_detector import get_visible_windows, get_window_rect, is_window_occluded
from pet.config import config

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DriveStep:
    """drive 垂直单步结果；站立丢失时由调用方停 drive 后再发信号。"""

    y: int
    lost_standing_title: str | None = None
    clamp_x: int | None = None


class GravitySystem(QObject):
    """定时检测桌宠是否悬空并模拟下落，甩出投掷物理。"""

    falling_started = Signal()  # 进入下落状态时发出
    landed = Signal()           # 落地时发出
    standing_lost = Signal(str) # 站立的窗口消失/被遮挡，附带窗口标题
    edge_hit = Signal(str)      # 甩飞撞到左/右边缘，参数为 "left" / "right"

    _GRAVITY_ACCEL  = 1.5   # px/tick²
    _FRICTION       = 0.99
    _MAX_SPEED      = 25.0  # px/tick
    _FALL_TERMINAL  = 8.0   # px/tick
    _EDGE_BOUNCE    = -0.4
    _IMPULSE_SCALE  = 0.05  # px/s → px/tick (30ms)

    def __init__(self, window: QWidget, animator, win_anims: list, parent=None):
        super().__init__(parent)
        self._window = window
        self._anim = animator
        self._win_anims = win_anims

        self._interval = 30
        self._enabled = True
        self._falling = False

        self._vx: float = 0.0
        self._vy: float = 0.0
        self._in_flick: bool = False

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.tick)
        self._timer.start(self._interval)

        self._scan_tick = 0
        self._cached_effective_bottom: int | None = None
        self._standing_hwnd: int = 0
        self._standing_title: str = ""
        self._standing_rect: tuple | None = None
        self._force_standing_check: bool = False
        self._ALIVE_CHECK_INTERVAL = 15
        self._suppress_idle: bool = False
        self._last_anim_played: str | None = None

    def apply_impulse(self, vx: float, vy: float):
        """注入初速度 (px/s)，开始甩出物理模式。"""
        if not self._enabled:
            return

        self._vx = max(-self._MAX_SPEED, min(vx * self._IMPULSE_SCALE, self._MAX_SPEED))
        # 纯水平/向下甩出时给一个最小向上速度，确保离面
        scaled_vy = vy * self._IMPULSE_SCALE
        if scaled_vy >= 0:
            scaled_vy = min(scaled_vy, -2.0)
        self._vy = max(-self._MAX_SPEED, min(scaled_vy, self._MAX_SPEED))
        self._in_flick = True
        self._cached_effective_bottom = None
        self.begin_falling()
        logger.info(f"[Gravity] apply_impulse vx={self._vx:.1f} vy={self._vy:.1f} px/tick")

    @property
    def falling(self) -> bool:
        return self._falling

    @property
    def suppress_idle(self) -> bool:
        return self._suppress_idle

    @suppress_idle.setter
    def suppress_idle(self, value: bool):
        self._suppress_idle = value

    def enable(self, enabled: bool = True):
        self._enabled = enabled
        if enabled:
            self._cached_effective_bottom = None
            self._falling = False
            self._in_flick = False
            self._vx = 0.0
            self._vy = 0.0
            self._standing_hwnd = 0
            self._standing_title = ""
            self._standing_rect = None
            self._last_anim_played = None
            if not self._timer.isActive():
                self._timer.start(self._interval)
        else:
            self._timer.stop()

    def reset_motion(self):
        """清空下落/甩飞状态，不改定时器；"""
        self._falling = False
        self._in_flick = False
        self._vx = 0.0
        self._vy = 0.0
        self._cached_effective_bottom = None
        self._standing_hwnd = 0
        self._standing_title = ""
        self._standing_rect = None
        self._last_anim_played = None

    def invalidate_bottom_cache(self):
        """位置已变化，旧落点缓存失效。"""
        self._cached_effective_bottom = None

    def begin_falling(self, lost_standing_title: str | None = None):
        """进入下落状态；站立丢失时先发 standing_lost，再发 falling_started。"""
        if lost_standing_title is not None:
            self.standing_lost.emit(lost_standing_title)
        if not self._falling:
            self._falling = True
            self.falling_started.emit()
            self._play_once("falling")

    def _clear_standing(self) -> str:
        """清空站立状态与落点缓存，返回原站立窗口标题。"""
        title = self._standing_title
        self._standing_hwnd = 0
        self._standing_title = ""
        self._standing_rect = None
        self._cached_effective_bottom = None
        return title

    def _play_once(self, name: str):
        if name != self._last_anim_played:
            self._last_anim_played = name
            self._anim.play(name)

    def _screen(self):
        """桌宠所在屏幕，未挂到屏幕时退回主屏。"""
        screen = self._window.screen()
        return screen if screen is not None else QApplication.primaryScreen()

    def _dpr(self) -> float:
        """桌宠所在屏幕的 DPR。"""
        screen = self._screen()
        return screen.devicePixelRatio() if screen is not None else 1.0

    def clamp_pos(self, pos):
        screen = self._screen()
        if not screen:
            return pos
        geo = screen.availableGeometry()
        x = max(geo.left(), min(pos.x(), geo.right() - self._window.width()))
        y = max(geo.top(), min(pos.y(), geo.bottom() - self._window.height()))
        return QPoint(x, y)

    def _to_logical(self, physical_val: float) -> float:
        """将 Win32 物理坐标转换为 Qt 逻辑坐标。"""
        return physical_val / self._dpr()

    def _to_logical_rect(self, rect: tuple) -> tuple:
        """将 Win32 物理矩形转换为 Qt 逻辑矩形。"""
        return tuple(v / self._dpr() for v in rect)

    def tick(self):
        """立即执行一次重力步进。

        垂直扫描与 drive_step 相似但检查间隔与信号不同，两处需同步演进。
        """
        if not self._enabled:
            return
        if any(a.state() == QPropertyAnimation.State.Running for a in self._win_anims):
            return

        if self._in_flick:
            self._tick_flick()
            return

        self._scan_tick += 1
        old_y = self._window.y()
        self._vy = min(self._vy + self._GRAVITY_ACCEL, self._FALL_TERMINAL)
        new_y = old_y + self._vy

        try:
            screen = self._screen()
            if screen is None:
                return

            w = self._window.width()
            h = self._window.height()
            screen_bottom = screen.availableGeometry().bottom() - h

            was_at_bottom = self._cached_effective_bottom is not None and old_y >= self._cached_effective_bottom
            if was_at_bottom:
                if self._standing_hwnd and (
                    self._scan_tick % self._ALIVE_CHECK_INTERVAL == 0
                    or self._force_standing_check
                ):
                    self._force_standing_check = False
                    rect = get_window_rect(self._standing_hwnd)
                    if rect is None:
                        logger.debug(f"[Gravity] standing window gone (hwnd={self._standing_hwnd})")
                        lost_title = self._standing_title
                        self._standing_hwnd = 0
                        self._standing_title = ""
                        self._cached_effective_bottom = None
                        self.standing_lost.emit(lost_title)
                    elif is_window_occluded(self._standing_hwnd, skip_hwnd=int(self._window.winId())):
                        logger.debug(f"[Gravity] standing window occluded (hwnd={self._standing_hwnd})")
                        lost_title = self._standing_title
                        self._standing_hwnd = 0
                        self._standing_title = ""
                        self._cached_effective_bottom = None
                        self.standing_lost.emit(lost_title)
                    else:
                        l_rect = self._to_logical_rect(rect)
                        new_top = int(round(l_rect[1]))
                        pet_x = self._window.x()
                        pet_w = self._window.width()
                        feet_l = pet_x + pet_w // 3
                        feet_r = pet_x + (2 * pet_w) // 3
                        if (feet_l >= l_rect[2] or feet_r <= l_rect[0]
                                or new_top != self._cached_effective_bottom + h):
                            logger.debug(f"[Gravity] standing window moved (hwnd={self._standing_hwnd})")
                            lost_title = self._standing_title
                            self._standing_hwnd = 0
                            self._standing_title = ""
                            self._cached_effective_bottom = None
                            self.standing_lost.emit(lost_title)
                else:
                    self._force_standing_check = False
                if self._cached_effective_bottom is not None:
                    effective_bottom = self._cached_effective_bottom
                    new_y = effective_bottom
                    self._vy = 0.0
                    self._window.move(self._window.x(), new_y)
                    return

            old_pet_bottom = old_y + h
            new_pet_bottom = new_y + h
            pet_x = self._window.x()
            pet_self = (pet_x, old_y, pet_x + w, old_y + h)
            found_hwnd = 0
            found_title = ""

            effective_bottom = screen_bottom
            pet_hwnd = int(self._window.winId())
            feet_l = pet_x + w // 3
            feet_r = pet_x + (2 * w) // 3
            for win in get_visible_windows():
                left, top, right, bottom = (int(round(v)) for v in self._to_logical_rect(win["rect"]))
                if (left == pet_self[0] and top == pet_self[1]
                        and right == pet_self[2] and bottom == pet_self[3]):
                    continue
                if feet_l >= right or feet_r <= left:
                    continue
                if old_pet_bottom <= top <= new_pet_bottom:
                    landing = top - h
                    if landing < effective_bottom:
                        if is_window_occluded(win["hwnd"], skip_hwnd=pet_hwnd):
                            continue
                        effective_bottom = int(round(landing))
                        found_hwnd = win["hwnd"]
                        found_title = win["title"][:30]
                        logger.debug(f"[Gravity] land on: \"{found_title}\" top={top}")
            self._cached_effective_bottom = int(round(effective_bottom))
            if found_hwnd:
                self._standing_hwnd = found_hwnd
                self._standing_title = found_title
                self._standing_rect = self._to_logical_rect(get_window_rect(found_hwnd))
            elif effective_bottom == screen_bottom:
                self._standing_hwnd = 0
                self._standing_title = ""
                self._standing_rect = None
        except Exception:
            logger.exception("[Gravity] tick scan failed")
            if self._cached_effective_bottom is None:
                s = self._screen()
                fb = s.availableGeometry().bottom() - self._window.height() if s else new_y
                self._cached_effective_bottom = fb
                effective_bottom = fb
            else:
                effective_bottom = self._cached_effective_bottom

        at_bottom = new_y >= effective_bottom
        if at_bottom:
            new_y = effective_bottom
        clamped = self.clamp_pos(QPoint(self._window.x(), new_y))
        self._window.move(clamped.x(), clamped.y())

        if at_bottom and self._falling:
            self._falling = False
            self._vy = 0.0
            self._force_standing_check = True
            self._play_once("idle")
            self.landed.emit()
        elif at_bottom and not self._falling:
            self._vy = 0.0
            if not self._suppress_idle:
                self._play_once("idle")
        elif not at_bottom and not self._falling:
            logger.debug(f"[Gravity] falling started at y={old_y}, bottom={effective_bottom}")
            self.begin_falling()

    def drive_step(self, new_x: int, walk_sign: int) -> DriveStep:
        """drive 期间的垂直单步；不移动窗口、不发站立丢失信号。

        垂直扫描与 tick 相似但检查间隔与信号不同，两处需同步演进。
        walk_sign 为行走方向（+1 向右 / -1 向左），走出站立窗口边缘时
        计算 clamp_x 需要它，不能用坐标差反推。
        """
        cur_y = self._window.y()
        w = self._window.width()
        h = self._window.height()
        self._vy = min(self._vy + self._GRAVITY_ACCEL, self._FALL_TERMINAL)
        new_y = cur_y + self._vy
        try:
            screen = self._screen()
            if screen is None:
                return DriveStep(y=int(new_y))
            screen_bottom = screen.availableGeometry().bottom() - h
            was_at_bottom = (
                self._cached_effective_bottom is not None
                and cur_y >= self._cached_effective_bottom)
            if was_at_bottom and self._standing_hwnd:
                rect = get_window_rect(self._standing_hwnd)
                if rect is None or is_window_occluded(
                        self._standing_hwnd,
                        skip_hwnd=int(self._window.winId())):
                    return DriveStep(
                        y=cur_y, lost_standing_title=self._clear_standing())
                l_rect = tuple(
                    int(round(v)) for v in self._to_logical_rect(rect))
                feet_l = int(new_x) + w // 3
                feet_r = int(new_x) + (2 * w) // 3
                if feet_l >= l_rect[2] or feet_r <= l_rect[0]:
                    clamp_x = (l_rect[2] - w // 3 if walk_sign > 0
                               else l_rect[0] - (2 * w) // 3)
                    return DriveStep(
                        y=cur_y,
                        lost_standing_title=self._clear_standing(),
                        clamp_x=clamp_x)
                if l_rect[1] != self._cached_effective_bottom + h:
                    return DriveStep(
                        y=cur_y, lost_standing_title=self._clear_standing())
                self._vy = 0.0
                return DriveStep(y=self._cached_effective_bottom)
            pet_hwnd = int(self._window.winId())
            pet_self = (int(new_x), cur_y, int(new_x) + w, cur_y + h)
            feet_l = int(new_x) + w // 3
            feet_r = int(new_x) + (2 * w) // 3
            effective_bottom = screen_bottom
            found_hwnd = 0
            found_title = ""
            for win in get_visible_windows():
                left, top, right, bottom = (
                    int(round(v)) for v in self._to_logical_rect(win["rect"]))
                if (left == pet_self[0] and top == pet_self[1]
                        and right == pet_self[2] and bottom == pet_self[3]):
                    continue
                if feet_l >= right or feet_r <= left:
                    continue
                if cur_y + h <= top <= new_y + h:
                    landing = top - h
                    if landing < effective_bottom:
                        if is_window_occluded(win["hwnd"], skip_hwnd=pet_hwnd):
                            continue
                        effective_bottom = int(round(landing))
                        found_hwnd = win["hwnd"]
                        found_title = win["title"][:30]
            self._cached_effective_bottom = int(round(effective_bottom))
            if found_hwnd:
                self._standing_hwnd = found_hwnd
                self._standing_title = found_title
                self._standing_rect = self._to_logical_rect(
                    get_window_rect(found_hwnd))
            elif effective_bottom == screen_bottom:
                self._standing_hwnd = 0
                self._standing_title = ""
                self._standing_rect = None
            if new_y >= effective_bottom:
                self._vy = 0.0
                return DriveStep(y=int(effective_bottom))
            return DriveStep(y=int(new_y))
        except Exception:
            logger.exception("[Gravity] drive_step scan failed")
            return DriveStep(y=int(new_y))

    def pause_timer(self):
        if self._timer.isActive():
            self._timer.stop()

    def resume_timer(self):
        if self._enabled and not self._timer.isActive():
            self._timer.start(self._interval)

    @staticmethod
    def _clamp_y(y: float, top_lim: int, bottom_lim: int) -> int:
        """撞边落点先夹进可用区：同一 tick 还会越过上/下界时贴边位置会偏出屏幕"""
        return max(top_lim, min(int(y), bottom_lim))

    def _tick_flick(self):
        screen = self._screen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        w, h = self._window.width(), self._window.height()

        self._vy = min(self._vy + self._GRAVITY_ACCEL, self._MAX_SPEED)
        self._vx *= self._FRICTION

        step_x = max(-self._MAX_SPEED, min(self._vx, self._MAX_SPEED))
        step_y = max(-self._MAX_SPEED, min(self._vy, self._MAX_SPEED))
        new_x = self._window.x() + step_x
        new_y = self._window.y() + step_y

        left_lim = geo.left()
        right_lim = geo.right() - w
        top_lim = geo.top()
        bottom_lim = geo.bottom() - h
        if new_x <= left_lim:
            if config.EDGE_DOCK_ENABLED:
                self._in_flick = False
                self._vx = 0.0
                self._vy = 0.0
                self._window.move(left_lim, self._clamp_y(new_y, top_lim, bottom_lim))
                self.edge_hit.emit("left")
                return
            new_x = left_lim
            self._vx = abs(self._vx) * (-self._EDGE_BOUNCE)
        elif new_x >= right_lim:
            if config.EDGE_DOCK_ENABLED:
                self._in_flick = False
                self._vx = 0.0
                self._vy = 0.0
                self._window.move(right_lim, self._clamp_y(new_y, top_lim, bottom_lim))
                self.edge_hit.emit("right")
                return
            new_x = right_lim
            self._vx = -abs(self._vx) * (-self._EDGE_BOUNCE)

        if new_y < top_lim:
            new_y = top_lim
            self._vy = 0.0

        old_pet_bottom = self._window.y() + h
        new_pet_bottom = int(new_y) + h
        screen_bottom = geo.bottom() - h
        effective_bottom = screen_bottom
        found_hwnd = 0
        found_title = ""
        found_rect = None
        try:
            pet_hwnd = int(self._window.winId())
            pet_x_int = int(new_x)
            feet_l = pet_x_int + w // 3
            feet_r = pet_x_int + (2 * w) // 3
            for win in get_visible_windows():
                left, top, right, bottom = (int(round(v)) for v in self._to_logical_rect(win["rect"]))
                if feet_l >= right or feet_r <= left:
                    continue
                if old_pet_bottom <= top <= new_pet_bottom:
                    if not is_window_occluded(win["hwnd"], skip_hwnd=pet_hwnd):
                        landing = top - h
                        if landing < effective_bottom:
                            effective_bottom = int(round(landing))
                            found_hwnd = win["hwnd"]
                            found_title = win["title"][:30]
                            found_rect = self._to_logical_rect(win["rect"])
        except Exception:
            pass

        at_bottom = new_y >= effective_bottom
        if at_bottom:
            new_y = effective_bottom
            self._in_flick = False
            self._vx = 0.0
            self._vy = 0.0
            self._cached_effective_bottom = effective_bottom
            self._standing_hwnd = found_hwnd
            self._standing_title = found_title
            self._standing_rect = found_rect
            self._falling = False
            self._force_standing_check = True
            self._play_once("idle")
            self.landed.emit()
            logger.info(f"[Gravity] flick landed at y={int(new_y)}, hwnd={found_hwnd}")

        self._window.move(int(new_x), int(new_y))
