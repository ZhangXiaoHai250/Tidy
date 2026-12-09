# -*- coding: utf-8 -*-
"""屏幕边缘指示箭头：鼠标贴近屏幕边缘时箭头滑出，单击唤出主面板。

停靠边可配置（right 默认 / left / top / bottom，设置 → 外观）：
- 常态：仅 7px 细条贴边（几乎不可见）
- 鼠标靠近（≤30px）：胶囊箭头滑出（180ms 缓动），箭头指向屏幕内部
- 单击：回调 on_activate 打开面板，箭头收起
- 仅游戏 / 全屏视频时自动隐藏并暂停轮询；普通全屏（浏览器 F11、
  IDE、资源管理器、Office、PPT 放映等）仍保持可用

视觉（本轮改版）：
- 黑色半透明胶囊（alpha 140，悬停加深）+ 1px 弱描边，背景圆角 10px
- 白色 V 形箭头，水平居中，悬停增亮
- 滑出/悬停动画均为 8ms QTimer 自驱补间，帧率 >60fps
"""
import math
import time

from PySide6.QtCore import QEasingCurve, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QWidget

import game_mode

# 黑色半透明胶囊 + 白色箭头（桌面常驻，不随应用主题）
CAPSULE_BASE = QColor(0, 0, 0, 160)           # 常态底色：黑色半透明
CAPSULE_HOVER = QColor(0, 0, 0, 205)          # 悬停加深
CAPSULE_LINE = QColor(255, 255, 255, 42)      # 1px 弱描边
CAPSULE_LINE_HOVER = QColor(255, 255, 255, 70)
ARROW_COLOR = QColor(255, 255, 255, 235)      # 白色箭头
ARROW_HOVER = QColor(255, 255, 255, 255)
CAPSULE_RADIUS = 10                           # 背景圆角（偏小，利落）


def fullscreen_active():
    """兼容旧调用名：现在只表示游戏 / 全屏视频，不是任意全屏。"""
    return game_mode.detect().active


_anim_interval_checked = False


def _anim_interval():
    """按主屏刷新率推导 tick 间隔（与 ui_main._anim_interval 同策略）。"""
    global _anim_interval_checked
    if not _anim_interval_checked:
        _anim_interval_checked = True
        try:
            scr = QApplication.primaryScreen()
            rate = scr.refreshRate() if scr is not None else 0.0
            if rate and rate > 1.0:
                return max(3, int(round(1000.0 / rate)))
        except Exception:
            pass
    return 8


class _Tween:
    """QTimer 自驱浮点补间：tick 对齐屏幕刷新率，滑动/悬停共用。"""

    def __init__(self, owner, apply, dur=160):
        self._apply = apply
        self._dur = dur
        self._v0 = self._v1 = 0.0
        self._t0 = 0.0
        self._ease = QEasingCurve(QEasingCurve.OutCubic)
        self._timer = QTimer(owner)
        self._timer.setInterval(_anim_interval())
        self._timer.timeout.connect(self._tick)

    def go(self, start, end, dur=None):
        self._v0, self._v1 = float(start), float(end)
        self._dur = max(1.0, float(dur if dur is not None else self._dur))
        self._t0 = time.monotonic()
        self._timer.start()

    def stop(self):
        self._timer.stop()

    def _tick(self):
        p = min(1.0, (time.monotonic() - self._t0) * 1000.0 / self._dur)
        self._apply(self._v0 + (self._v1 - self._v0)
                    * self._ease.valueForProgress(p))
        if p >= 1.0:
            self._timer.stop()


class EdgeTrigger(QWidget):
    """屏幕边缘触发器：滑出/收起动画 + 单击回调。

    支持四个边缘（edge）：right（默认）/ left / top / bottom。
    垂直边（左/右）窗口 40×150，水平边（上/下）150×40；
    箭头始终指向屏幕内部，收起时只露出 SLIVER 像素的细条。"""

    PROBE_PX = 30        # 鼠标距边缘多少像素内触发滑出
    SLIVER = 8           # 收起时露出的宽度（6px 过窄难以命中）
    LEN = 40             # 垂直于边缘方向的宽度
    LONG = 150           # 沿边缘方向的长度
    BAND_RATIO = 0.42    # 触发带半高 = 屏幕可用边长的 42%（沿边大范围可唤出）
    EDGES = ("right", "left", "top", "bottom")

    def __init__(self, on_activate, edge="right", pause_in_game=True):
        super().__init__()
        self.on_activate = on_activate
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                            | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("点击打开 Tidy")
        self.setAttribute(Qt.WA_Hover, True)

        self._edge = edge if edge in self.EDGES else "right"
        # 尺寸随边缘方向翻转：垂直边 40×150，水平边 150×40
        if self._edge in ("top", "bottom"):
            self.setFixedSize(self.LONG, self.LEN)
        else:
            self.setFixedSize(self.LEN, self.LONG)
        self._expanded = False
        self._active = False       # 面板已打开 → 箭头整体隐藏
        self._auto_hidden = False  # 游戏 / 全屏视频导致隐藏
        self._pause_in_game = bool(pause_in_game)
        self._mode_kind = ""
        self._hover = 0.0          # 悬停渐变 0→1

        # 滑动补间（沿垂直于边缘的轴）+ 悬停补间（透明度），tick 对齐刷新率
        self._slide = _Tween(self, self._apply_slide, 180)
        self._fade = _Tween(self, self._apply_hover, 130)

        # 待命呼吸脉冲：箭头 alpha 缓慢起伏（约 2.8s 周期），提示可交互。
        # 周期这么长，25fps 已经完全看不出台阶；8ms 会让这个 150×40 的小窗
        # 每秒重绘 125 次，常驻空耗 CPU/GPU。
        self._pulse = QTimer(self)
        self._pulse.setInterval(40)
        self._pulse.timeout.connect(self._pulse_tick)
        self._pulse.start()

        self._place()
        self.move(*self._target_xy(False))   # 初始：贴边只露细条
        self.show()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(33)       # 30Hz 轮询足够跟手：快速划过边缘也不会漏
        self._last_pos = None

        # 游戏 / 全屏视频检测：约 1 秒一次；命中后连主轮询与呼吸动画一起停，
        # 只保留这个低频检测计时器，退出游戏后自动恢复。
        self._mode_timer = QTimer(self)
        self._mode_timer.setInterval(900)
        self._mode_timer.timeout.connect(self._check_mode)
        if self._pause_in_game:
            self._mode_timer.start()
            self._check_mode()

    # ---------------- 边缘几何 ----------------
    def _place(self, screen=None):
        """按当前边缘与所在屏幕重算锚点（换边 / 换屏时调用）。

        用 screen.geometry()（真实屏幕边界）而非 availableGeometry()：
        任务栏停靠在上 / 下 / 左时，available* 会把锚点推离物理屏幕边，
        表现为「弹出按钮离边缘过远」。跟随鼠标所在屏幕，多屏不会跑错屏。"""
        scr = screen or getattr(self, "_screen", None) \
            or QApplication.primaryScreen()
        self._screen = scr
        geo = scr.geometry()
        self._geo = geo
        # 只需沿边方向的中心点；垂直于边缘的定位由 _target_xy 按屏幕边算
        if self._edge in ("left", "right"):
            self._center = geo.top() + geo.height() // 2
        else:
            self._center = geo.left() + geo.width() // 2
        along = geo.height() if self._edge in ("left", "right") \
            else geo.width()
        self._band = max(280, int(along * self.BAND_RATIO))

    def _target_xy(self, expanded):
        """收起/展开时的窗口左上角坐标。

        核心量是「垂直于边缘方向上，窗口留在屏幕内的厚度」vis：
        - 展开：vis = 窗口在该方向上的厚度（左右边取宽、上下边取高），
          整个按钮完全进屏并与屏幕边严格贴齐；
        - 收起：vis = SLIVER（其余全部推到屏幕外，只留一条细边）。

        旧实现把 vis 写成 `h if 左右 else w`（把沿边方向的长度当成了厚度），
        展开态因此多推出 110px（150-40），表现为「位置错误、弹出距离过远」；
        收起态又左右差 1px。上下边缘与左右边缘现在共用同一套对称公式。"""
        w, h = self.width(), self.height()
        g = self._geo
        perp = w if self._edge in ("left", "right") else h
        vis = perp if expanded else self.SLIVER
        if self._edge == "right":
            return g.left() + g.width() - vis, self._center - h // 2
        if self._edge == "left":
            return g.left() + vis - w, self._center - h // 2
        if self._edge == "top":
            return self._center - w // 2, g.top() + vis - h
        return self._center - w // 2, g.top() + g.height() - vis

    def _slide_axis(self):
        return "x" if self._edge in ("left", "right") else "y"

    def set_edge(self, edge):
        """切换停靠边缘（设置页即时生效）。"""
        if edge not in self.EDGES or edge == self._edge:
            return
        self._edge = edge
        # 尺寸随边缘方向翻转
        if edge in ("top", "bottom"):
            self.setFixedSize(self.LONG, self.LEN)
        else:
            self.setFixedSize(self.LEN, self.LONG)
        self._expanded = False
        self._slide.stop()
        self._place()
        self.move(*self._target_xy(False))
        self._last_pos = None      # 换边后重新判定一次鼠标位置
        self.update()

    # ---------------- 动画 ----------------
    def _apply_slide(self, v):
        if self._slide_axis() == "x":
            self.move(int(round(v)), self.y())
        else:
            self.move(self.x(), int(round(v)))

    def _apply_hover(self, v):
        self._hover = v
        self.update()

    def _pulse_tick(self):
        """呼吸脉冲：仅在待命且未悬停时生效，悬停/展开后立即静止。"""
        if self._active or self._auto_hidden or self._hover > 0.05:
            return
        t = time.monotonic() / 1.4    # 2.8s 全周期
        self._pulse_v = 0.5 + 0.5 * math.sin(2 * math.pi * (t % 1.0))
        self.update()

    def _slide_to(self, target):
        self._slide.stop()
        cur = self.x() if self._slide_axis() == "x" else self.y()
        self._slide.go(cur, target)

    def _target_slide(self, expanded):
        x, y = self._target_xy(expanded)
        return x if self._slide_axis() == "x" else y

    # ---------------- 探测 ----------------
    def _tick(self):
        if self._active or self._auto_hidden:
            return
        pos = self._cursor_pos()
        if pos is None:
            return
        # 鼠标没动就不重复做 screenAt / 边缘判定（这是常驻 CPU 的主要来源）
        if pos == self._last_pos and not self._expanded:
            return
        self._last_pos = pos
        # 多屏跟随：鼠标换屏时把触发器搬到该屏对应边缘（保持收起态）
        scr = QApplication.screenAt(pos)
        if scr is not None and scr is not getattr(self, "_screen", None):
            self._place(scr)
            self._expanded = False
            self._slide.stop()
            self.move(*self._target_xy(False))
            self.update()
        near = self._near(pos)
        if near and not self._expanded:
            self._expanded = True
            self._slide_to(self._target_slide(True))
        elif not near and self._expanded:
            self._expanded = False
            self._slide_to(self._target_slide(False))

    def _near(self, pos):
        """鼠标是否落在当前边缘的触发带内。"""
        g = self._geo
        d = abs(pos.y() - self._center) if self._edge in ("left", "right") \
            else abs(pos.x() - self._center)
        if d > self._band:
            return False
        if self._edge == "right":
            return pos.x() >= g.right() - self.PROBE_PX
        if self._edge == "left":
            return pos.x() <= g.left() + self.PROBE_PX
        if self._edge == "top":
            return pos.y() <= g.top() + self.PROBE_PX
        return pos.y() >= g.bottom() - self.PROBE_PX

    def _cursor_pos(self):
        return QApplication.primaryScreen() and _cursor()

    # ---------------- 游戏 / 全屏视频模式 ----------------
    def _stop_idle(self):
        """暂停边缘探测与呼吸动画（面板打开或进入游戏模式时）。"""
        self.timer.stop()
        self._pulse.stop()

    def _start_idle(self):
        """恢复待命：30Hz 鼠标探测 + 25fps 呼吸动画。"""
        if self._active or self._auto_hidden:
            return
        if not self.timer.isActive():
            self.timer.start(33)
        if not self._pulse.isActive():
            self._pulse.start()

    def _check_mode(self):
        """低频检查前台是否进入游戏 / 全屏视频。"""
        if not self._pause_in_game:
            self._mode_kind = ""
            self._leave_auto_hide()
            return
        info = game_mode.detect()
        self._mode_kind = info.kind
        if info.active:
            self._enter_auto_hide()
        else:
            self._leave_auto_hide()

    def _enter_auto_hide(self):
        if self._auto_hidden:
            return
        self._auto_hidden = True
        self._expanded = False
        self._slide.stop()
        self._fade.stop()
        self._hover = 0.0
        self._stop_idle()
        self.hide()
        self.update()

    def _leave_auto_hide(self):
        if not self._auto_hidden:
            return
        self._auto_hidden = False
        if self._active:
            return
        self._expanded = False
        self._hover = 0.0
        self._slide.stop()
        self._fade.stop()
        self.move(*self._target_xy(False))
        self._last_pos = None
        self.show()
        self._start_idle()
        self.update()

    def set_pause_in_game(self, enabled):
        """设置页开关：关闭后立即恢复边缘箭头，并停掉模式检测。"""
        enabled = bool(enabled)
        if enabled == self._pause_in_game:
            return
        self._pause_in_game = enabled
        if enabled:
            self._mode_timer.start()
            self._check_mode()
        else:
            self._mode_timer.stop()
            self._mode_kind = ""
            self._leave_auto_hide()

    def is_paused(self):
        """当前是否因游戏 / 全屏视频而暂停（测试与诊断用）。"""
        return self._auto_hidden

    # ---------------- 面板联动 ----------------
    def set_active(self, active):
        """面板打开 → 箭头整体撤回；面板关闭 → 恢复待命。"""
        self._active = bool(active)
        if self._active:
            self._slide.stop()
            self._fade.stop()
            self._expanded = False
            self._hover = 0.0
            self._stop_idle()
            self.hide()
        else:
            self._expanded = False
            self._slide.stop()
            self._fade.stop()
            self._hover = 0.0
            self.move(*self._target_xy(False))
            self._last_pos = None      # 面板收起后重新判定，恢复滑出
            if self._auto_hidden:
                self.hide()
            else:
                self.show()
                self._start_idle()
            self.update()

    # ---------------- 交互 ----------------
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.set_active(True)
            if self.on_activate:
                self.on_activate()

    def enterEvent(self, e):
        self._fade.go(self._hover, 1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._fade.go(self._hover, 0.0)
        super().leaveEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        t = self._hover
        r = CAPSULE_RADIUS

        # ---- 黑色半透明胶囊 ----
        # 竖向边缘：上下各留 8px（沿边方向的呼吸空间）；
        # 横向边缘（上/下）：屏幕侧不留空隙，贴着真实屏幕边
        if self._edge in ("left", "right"):
            body = QRectF(0.5, 8, w - 2, h - 16)
        else:
            body = QRectF(8, 0.5, w - 16, h - 1)
        base = QColor(CAPSULE_BASE)
        base.setAlpha(int(CAPSULE_BASE.alpha()
                          + (CAPSULE_HOVER.alpha()
                             - CAPSULE_BASE.alpha()) * t))
        p.setPen(Qt.NoPen)
        p.setBrush(base)
        p.drawRoundedRect(body, r, r)
        line = QColor(CAPSULE_LINE)
        line.setAlpha(int(CAPSULE_LINE.alpha()
                          + (CAPSULE_LINE_HOVER.alpha()
                             - CAPSULE_LINE.alpha()) * t))
        p.setPen(QPen(line, 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(body, r, r)

        # ---- 白色 V 形箭头（指向屏幕内部），待命时呼吸脉冲 ----
        cx = w / 2.0
        cy = h / 2
        base_alpha = ARROW_COLOR.alpha() + \
            (ARROW_HOVER.alpha() - ARROW_COLOR.alpha()) * t
        pulse = getattr(self, "_pulse_v", 0.0)
        if pulse > 0.0 and t < 0.05:
            base_alpha = min(255.0, base_alpha + pulse * 26)
        pen = QPen(self._arrow_alpha(int(base_alpha)), 3.4)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        chev = QPainterPath()
        if self._edge == "right":        # 指向左（屏幕内部）
            chev.moveTo(cx + 4.5, cy - 11)
            chev.lineTo(cx - 6.5, cy)
            chev.lineTo(cx + 4.5, cy + 11)
        elif self._edge == "left":       # 指向右
            chev.moveTo(cx - 4.5, cy - 11)
            chev.lineTo(cx + 6.5, cy)
            chev.lineTo(cx - 4.5, cy + 11)
        elif self._edge == "top":        # 指向下
            chev.moveTo(cx - 11, cy - 4.5)
            chev.lineTo(cx, cy + 6.5)
            chev.lineTo(cx + 11, cy - 4.5)
        else:                            # bottom：指向上
            chev.moveTo(cx - 11, cy + 4.5)
            chev.lineTo(cx, cy - 6.5)
            chev.lineTo(cx + 11, cy + 4.5)
        p.drawPath(chev)

    @staticmethod
    def _arrow_alpha(alpha):
        c = QColor(ARROW_COLOR)
        c.setAlpha(int(alpha))
        return c


def _cursor():
    from PySide6.QtGui import QCursor
    return QCursor.pos()
