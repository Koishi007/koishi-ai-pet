"""复合行为（移动、弹跳等），通过 PetAnimator 播放帧动画。"""

import logging

from PySide6.QtCore import QPoint, QTimer, QPropertyAnimation, QEasingCurve, QObject, Signal
from PySide6.QtWidgets import QWidget
from pet.config import config
from pet.action.gravity import GravitySystem
from pet.action.registry import EDGE_ACTION_NAMES, edge_asset

logger = logging.getLogger(__name__)


def coerce_int(value, default: int) -> int:
    """把来自模型的数值参数转成 int，转不出来就回退到默认值"""
    try:
        return int(value)
    except (TypeError, ValueError):
        logger.warning(f"[PetActions] 数值参数 {value!r} 非法，回退到 {default}")
        return default


def _target_screen(window: QWidget):
    """窗口所在屏幕；未挂到屏幕时退回主屏。"""
    from PySide6.QtWidgets import QApplication
    screen = window.screen()
    return screen if screen is not None else QApplication.primaryScreen()


class PetActions(QObject):
    """桌宠行为控制器 —— 管理复合动作。"""

    walk_finished = Signal()  # 普通行走完成时发出

    def __init__(self, window: QWidget, animator, parent=None):
        super().__init__(parent or window)
        self._window = window
        self._anim = animator

        self._win_anims: list[QPropertyAnimation] = []

        self.gravity = GravitySystem(window, animator, self._win_anims, parent=self)

        self._walking: bool = False
        self._walk_sign: int = 1       # 1=右, -1=左
        self._walk_speed: float = 3.0  # px/tick（约 100px/s @ 30ms tick）
        self._walk_target_x: int = 0
        self._walk_start_x: int = 0
        self._walk_timer = QTimer(self)
        self._walk_timer.setInterval(30)
        self._dock_side: str = ""

    def set_dock_side(self, side: str):
        """设置贴边侧别；影响 idle/grim 与八个贴边动作的素材名。"""
        self._dock_side = side if side in ("left", "right") else ""

    def _asset(self, name: str) -> str:
        if self._dock_side and (name in EDGE_ACTION_NAMES or name in ("idle", "grim")):
            return edge_asset(name)
        return name

    @property
    def idle_animation(self) -> str:
        return self._asset("idle")

    @property
    def grim_animation(self) -> str:
        return self._asset("grim")

    def _clamp_pos(self, pos: QPoint) -> QPoint:
        """将坐标限制在屏幕可用范围内。"""
        screen = _target_screen(self._window)
        if not screen:
            return pos
        geo = screen.availableGeometry()
        x = max(geo.left(), min(pos.x(), geo.right() - self._window.width()))
        y = max(geo.top(), min(pos.y(), geo.bottom() - self._window.height()))
        return QPoint(x, y)

    def _cleanup_stopped_anims(self):
        self._win_anims[:] = [
            a for a in self._win_anims
            if a.state() == QPropertyAnimation.State.Running
        ]

    @property
    def anim_playing(self) -> bool:
        """帧动画是否正在播放。"""
        return self._anim.is_playing

    def stop_anim(self):
        """停止帧动画。"""
        self._anim.stop()

    def connect_anim_finished(self, slot):
        """订阅帧动画结束信号。"""
        self._anim.animation_finished.connect(slot)

    def disconnect_anim_finished(self, slot):
        """退订帧动画结束信号。"""
        self._anim.animation_finished.disconnect(slot)

    def stop_all_anims(self):
        """停止所有运行中的窗口位置动画（walk hop、move_to 等），防止 clear/stop 后宠物继续滑行。"""
        for anim in self._win_anims:
            if anim.state() == QPropertyAnimation.State.Running:
                anim.stop()
        self._win_anims.clear()

    def move_to(self, start_pos, end_pos, duration=500, callback=None):
        """将窗口从 start_pos 移动到 end_pos，自动限制在屏幕内。"""
        self._cleanup_stopped_anims()
        start_pos = self._clamp_pos(start_pos)
        end_pos = self._clamp_pos(end_pos)
        logger.info(f"from {start_pos}  move to: {end_pos}")
        anim = QPropertyAnimation(self._window, b"pos")
        anim.setDuration(duration)
        anim.setStartValue(start_pos)
        anim.setEndValue(end_pos)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        if callback:
            anim.finished.connect(callback)
        anim.start()
        self._win_anims.append(anim)
        return anim

    def walk(self, direction: str = "right", distance: int = 400, bounce=25):
        """弹跳行走：每 50px 一跳，匀速，跳间留 250ms 供重力检测，悬空则自动取消。"""
        if direction not in ("left", "right"):
            logger.warning(f"[PetActions] walk: invalid direction {direction!r}, fallback to 'right'")
            direction = "right"
        distance = coerce_int(distance, 400)
        bounce = coerce_int(bounce, 25)

        walk_action = f"walk_{direction}"
        self._anim.play(walk_action)
        self._cleanup_stopped_anims()
        self.gravity.suppress_idle = True

        sign = 1 if direction == "right" else -1
        step_px = 50 * sign
        total_steps = max(1, distance // 50)
        hop_ms = 150   # 每跳动画时长，固定保证匀速
        gap_ms = 250   # 跳间停顿，供重力检测

        sentinel = QPropertyAnimation(self._window, b"objectName")
        sentinel.setStartValue(self._window.objectName())
        sentinel.setEndValue(self._window.objectName())
        sentinel.setDuration(100)
        sentinel.setLoopCount(-1)
        sentinel.start()

        def _finish(switch_idle: bool):
            """统一收尾：恢复 suppress_idle、按需切回 idle、停止 sentinel。"""
            self.gravity.suppress_idle = False
            if switch_idle:
                self._anim.play("idle")
            sentinel.stop()

        def _hop(step: int):
            if sentinel.state() != QPropertyAnimation.State.Running:
                # clear/stop 已终止此次行走，忽略残留的 singleShot 回调
                self.gravity.suppress_idle = False
                return
            if step >= total_steps:
                _finish(switch_idle=True)
                return
            if self.gravity.falling:
                # 已被重力接管，不覆盖动画（gravity 落地时会自行切 idle）
                _finish(switch_idle=False)
                return

            base_y = self._window.y()
            from_x = self._window.x()
            to_x = from_x + step_px
            mid_x = from_x + step_px // 2

            target = self._clamp_pos(QPoint(to_x, base_y))
            to_x, base_y = target.x(), target.y()

            # 碰到屏幕边缘无法前进：必须切回 idle，否则会卡在 walk 静帧上
            if abs(to_x - from_x) < 10:
                _finish(switch_idle=True)
                return

            anim = QPropertyAnimation(self._window, b"pos")
            anim.setDuration(hop_ms)
            anim.setKeyValueAt(0.0, QPoint(from_x, base_y))
            anim.setKeyValueAt(0.5, QPoint(mid_x, base_y - bounce))
            anim.setKeyValueAt(1.0, QPoint(to_x, base_y))
            anim.setEasingCurve(QEasingCurve.Type.InOutQuad)

            def _on_hop_done():
                self._win_anims.remove(anim)
                self.gravity.invalidate_bottom_cache()  # 位置变了，旧落点失效
                QTimer.singleShot(gap_ms, lambda: _hop(step + 1))

            anim.finished.connect(_on_hop_done)
            anim.start()
            self._win_anims.append(anim)

        # 延后到事件循环：_hop 可能立即停止 sentinel，此时 ActionQueue 还没连上 finished 信号
        QTimer.singleShot(0, lambda: _hop(0))
        return sentinel

    def drive(self, direction: str = "right", distance: int = 400):
        """骑小电驴"""
        if direction not in ("left", "right"):
            logger.warning(f"[PetActions] drive: invalid direction {direction!r}, fallback to 'right'")
            direction = "right"
        distance = coerce_int(distance, 400)

        walk_action = f"driving_{direction}"
        self._anim.play(walk_action)
        self._cleanup_stopped_anims()

        self._walk_sign = 1 if direction == "right" else -1
        self._walk_start_x = self._window.x()
        self._walk_target_x = self._walk_start_x + self._walk_sign * distance
        self._walking = True
        self.gravity.suppress_idle = True
        self.gravity.pause_timer()  # 暂停重力，由本方法 timer 接管

        self._walk_timer.timeout.connect(self._driving_tick)
        self._walk_timer.start()
        logger.info(f"[PetActions] drive dir={direction} dist={distance} "
                     f"from={self._walk_start_x} to={self._walk_target_x}")
        return "drive"

    def stop_drive(self, switch_idle: bool = True):
        """停止移动，恢复 gravity timer，发送 walk_finished 信号。"""
        if not self._walking:
            return
        self._walking = False
        self._walk_timer.stop()
        try:
            self._walk_timer.timeout.disconnect(self._driving_tick)
        except (TypeError, RuntimeError):
            pass
        self.gravity.suppress_idle = False
        self.gravity.resume_timer()
        if switch_idle:
            self._anim.play("idle")
        logger.info(f"[PetActions] stop_drive at x={self._window.x()}")
        self.walk_finished.emit()

    def _driving_tick(self):
        """开车行驶 tick：水平移动在本类，垂直步进由 GravitySystem 负责。"""
        cur_x = self._window.x()
        cur_y = self._window.y()
        w = self._window.width()

        new_x = cur_x + self._walk_speed * self._walk_sign
        reached_target = (
            (self._walk_sign > 0 and new_x >= self._walk_target_x) or
            (self._walk_sign < 0 and new_x <= self._walk_target_x)
        )
        screen = _target_screen(self._window)
        if screen:
            geo = screen.availableGeometry()
            hit_edge = (new_x <= geo.left()) or (new_x >= geo.right() - w)
        else:
            hit_edge = False
        if reached_target:
            new_x = self._walk_target_x
        if hit_edge and screen:
            new_x = max(geo.left(), min(new_x, geo.right() - w))

        step = self.gravity.drive_step(int(new_x), self._walk_sign)
        if step.lost_standing_title is not None:
            if step.clamp_x is not None:
                clamped = self.gravity.clamp_pos(QPoint(step.clamp_x, cur_y))
                self._window.move(clamped.x(), clamped.y())
            self.stop_drive(switch_idle=False)
            self.gravity.begin_falling(step.lost_standing_title)
            return
        clamped = self.gravity.clamp_pos(QPoint(int(new_x), step.y))
        self._window.move(clamped.x(), clamped.y())
        if reached_target or hit_edge:
            self.stop_drive()

    def fade_in(self, duration=300):
        """窗口淡入。"""
        self._cleanup_stopped_anims()
        self._window.setWindowOpacity(0.0)
        self._window.show()
        anim = QPropertyAnimation(self._window, b"windowOpacity")
        anim.setDuration(duration)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.start()
        self._win_anims.append(anim)
        return anim

    def fade_out(self, duration=300, callback=None):
        self._cleanup_stopped_anims()
        anim = QPropertyAnimation(self._window, b"windowOpacity")
        anim.setDuration(duration)
        anim.setStartValue(self._window.windowOpacity())
        anim.setEndValue(0.0)
        if callback:
            anim.finished.connect(callback)
        anim.start()
        self._win_anims.append(anim)
    
        # 15s 后若仍处于不可见状态，自动 fade_in 找回宠物
        QTimer.singleShot(15000, self._fade_in_safety_check)
        return anim
    

    def bounce(self, direction="right", distance=0, height=150, duration=800):
        distance = coerce_int(distance, 0)
        height = coerce_int(height, 150)
        duration = coerce_int(duration, 800)
        self._cleanup_stopped_anims()
        self._anim.play("bounce")
        original_pos = self._window.pos()

        sign = 1 if direction == "right" else -1
        dx = sign * distance

        # 限制不让弹跳弧线最高点超出屏幕上边界
        screen = _target_screen(self._window)
        if screen:
            max_height = original_pos.y() - screen.availableGeometry().top()
            if height > max_height:
                height = max_height
        dy = -height

        target = self._clamp_pos(QPoint(original_pos.x() + dx, original_pos.y() + dy))
        anim = QPropertyAnimation(self._window, b"pos")
        anim.setDuration(duration)
        anim.setStartValue(original_pos)
        anim.setEndValue(target)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.start()
        self._win_anims.append(anim)
        return anim

    def sit(self, duration=None):
        self._anim.play("sit", duration=duration)

    def daze(self, duration=None):
        self._anim.play("daze", duration=duration)

    def sleep(self, duration=None):
        self._anim.play(self._asset("sleep"), duration=duration)

    def idle(self, *_, **_kw):
        self._anim.play(self._asset("idle"))

    def shake_arms(self, *_, **_kw):
        self._anim.play(self._asset("shake_arms"))

    def look_around(self, *_, **_kw):
        self._anim.play("look_around")

    def stretch(self, *_, **_kw):
        self._anim.play("stretch")

    def thinking(self, duration=None):
        self._anim.play(self._asset("thinking"), duration=duration)

    def play_frame(self, action: str, index: int = 0) -> bool:
        """切到动作的第 index 帧。"""
        if self._dock_side:  # 动作帧没有贴边素材
            return False
        return self._anim.play_frame(action, index)

    def grim(self, *_, **_kw):
        self._anim.play(self._asset("grim"))

    def grabbed(self, *_, **_kw):
        self._cleanup_stopped_anims()
        self._anim.play("grabbed")

    def fishing(self, *_, **_kw):
        self._anim.play("fishing")

    def calling(self, duration=None):
        self._anim.play("calling", duration=duration)

    def finger_heart(self, duration=None):
        self._anim.play(self._asset("finger_heart"), duration=duration)

    def rotate(self, *_, **_kw):
        self._anim.play("rotate")
        
    def bathing(self, duration=None):
        self._anim.play("bathing", duration=duration)

    def confuse(self, *_, **_kw):
        self._anim.play(self._asset("confuse"))

    def embarrassed(self, *_, **_kw):
        self._anim.play(self._asset("embarrassed"))

    def shy(self, *_, **_kw):
        self._anim.play(self._asset("shy"))

    def dejected(self, *_, **_kw):
        self._anim.play(self._asset("dejected"))

    def hug(self, *_, **_kw):
        self._anim.play("hug")

    def stare(self, *_, **_kw):
        self._anim.play("stare")

    def cheer(self, *_, **_kw):
        self._anim.play("cheer")

    def hum(self, *_, **_kw):
        self._anim.play("hum")

    def sneeze(self, *_, **_kw):
        self._anim.play("sneeze")

    def sway_up(self, duration=None):
        self._anim.play("sway_up", duration=duration)

    def waiting(self, duration=None):
        self._anim.play("waiting", duration=duration)

    def unconsciousness(self, *_, **_kw):
        """无意识化，动作名 `unconsciousness`（系统动画，不进 registry）。"""
        self._anim.play("unconsciousness")

    def fall_down(self, *_, **_kw):
        """跌倒；返回是否播放成功，素材缺失时调用方不应等待它结束。"""
        return self._anim.play("fall_down")

    def _fade_in_safety_check(self):
        try:
            if self._window.windowOpacity() < 0.1:
                logger.warning("[PetActions] fade_out safety net triggered, forcing fade_in")
                self.fade_in()
        except RuntimeError:
            pass    

