# -*- coding: utf-8 -*-
"""主界面：玻璃侧栏 + 顶部胶囊搜索 + 图标卡片网格。

本轮改版要点：
1. 搜索框 = 圆角胶囊（聚焦态描边）；图标网格支持尺寸 / 行间距 / 左右间距调节
2. 字体统一为圆润的乐米浅荷体，字号整体上调；自绘控件同样使用该字体
3. 性能：搜索防抖、网格 item 复用、图标异步分批加载、侧栏动画期间冻结网格重排
4. 动画：侧栏展开/收起、二级菜单展开/收起（镂空箭头旋转）、按钮悬停/按下、
   页面切换淡入、右键菜单淡入；全部 120~240ms 且不依赖重特效
5. 侧栏：rgba 半透明玻璃面板 + 微渐变 + 顶部内高光，层级/间距/悬停/选中统一
6. 二级菜单：分类分组可折叠，缩进 + 计数徽标 + 左侧强调条，风格与一级导航一致

无框圆角窗口（原生拖动 / 边缘缩放 / 双击最大化），窗口几何记忆。
入口交互：鼠标贴近屏幕右缘 → 箭头滑出 → 点击唤出面板（淡入+滑入）。
"""
import ctypes
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from collections import OrderedDict
from ctypes import wintypes
from html import escape

from PySide6.QtCore import (QAbstractNativeEventFilter, QEasingCurve, QEvent,
                            QFileSystemWatcher, QMimeData, QObject,
                            QPoint, QPointF, QRect, QRectF, QSize,
                            Qt, QThread, QTimer, QUrl, Signal)
from PySide6.QtGui import (QAction, QBrush, QColor, QCursor, QDesktopServices,
                           QDrag, QFont, QFontDatabase, QFontMetrics, QIcon,
                           QKeySequence, QLinearGradient, QPainter,
                           QPainterPath, QPalette, QPen, QPixmap,
                           QRadialGradient, QShortcut)
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QApplication, QCheckBox, QComboBox,
    QDialog,
    QFrame, QGraphicsOpacityEffect, QHBoxLayout, QHeaderView,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QMenu, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSlider,
    QStackedWidget, QStyle, QStyledItemDelegate, QSystemTrayIcon, QTableWidget,
    QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

import scanner
import classifier
import autostart
import icons
import thumbnails
import render
import search_index
import updater
import version
from edge_trigger import EdgeTrigger
from themes import THEMES, build_qss, theme_tokens
from config import (Config, SPECIAL_CATEGORIES, app_dir, ICON_SIZE_MIN,
                    ICON_SIZE_MAX, ROW_GAP_MIN, ROW_GAP_MAX,
                    COL_GAP_MIN, COL_GAP_MAX, TRIGGER_EDGES)

PSEUDO_ALL = "__all__"
PSEUDO_DESKTOP = "__desktop__"   # 伪分类：只显示直接摆在桌面上的条目（实时跟随）

# 侧栏分类行拖拽排序使用的私有 MIME（仅在本进程内传递分类名）
NAV_DRAG_MIME = "application/x-tidy-nav-row"
# 网格条目拖到侧栏分类（JSON 数组：item key 列表）
ITEM_DRAG_MIME = "application/x-tidy-keys"
# 桌面体检：超过这么多天没用过 → 提示「久未使用」
HEALTH_UNUSED_DAYS = 90

# ---------- 设计令牌 ----------
ACCENT = "#ff4e45"          # 品牌红（托盘/默认兜底用）

# 字体家族（_load_fonts 时按实际加载结果覆盖）
UI_FAMILY = "Microsoft YaHei UI"

_COLOR_CACHE = {}
_PIX_CACHE = {}


def qcolor(value, alpha=None):
    """#RRGGBB / rgba(r,g,b,a) → QColor（缓存解析结果）。"""
    c = _COLOR_CACHE.get(value)
    if c is None:
        if value.startswith("rgba("):
            try:
                r, g, b, a = [p.strip() for p in value[5:-1].split(",")]
                c = QColor(int(float(r)), int(float(g)), int(float(b)),
                           int(round(float(a) * 255)))
            except Exception:
                c = QColor("#808080")
        else:
            c = QColor(value)
        _COLOR_CACHE[value] = c
    c = QColor(c)
    if alpha is not None:
        c.setAlphaF(alpha)
    return c


def mix(c1, c2, t):
    """两色线性插值（t=0→c1, t=1→c2）。"""
    t = max(0.0, min(1.0, float(t)))
    return QColor.fromRgbF(c1.redF() + (c2.redF() - c1.redF()) * t,
                           c1.greenF() + (c2.greenF() - c1.greenF()) * t,
                           c1.blueF() + (c2.blueF() - c1.blueF()) * t,
                           c1.alphaF() + (c2.alphaF() - c1.alphaF()) * t)


def ui_font(px, weight=QFont.Normal, spacing=None):
    f = QFont(UI_FAMILY)
    f.setPixelSize(px)
    f.setWeight(weight)
    f.setStyleStrategy(QFont.PreferAntialias)
    if spacing:
        f.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return f


_ANIM_INTERVAL_MS = 8
_ANIM_INTERVAL_CHECKED = False


def _anim_interval():
    """按主屏刷新率推导动画 tick 间隔：60Hz→16ms、144Hz→7ms、240Hz→4ms。

    与刷新率对齐可避免过度采样（原固定 8ms 在 60Hz 屏上空转 2 倍次数），
    高刷屏则自动加密 tick 吃满刷新率。异常时回退 8ms。
    """
    global _ANIM_INTERVAL_MS, _ANIM_INTERVAL_CHECKED
    if not _ANIM_INTERVAL_CHECKED:
        _ANIM_INTERVAL_CHECKED = True
        try:
            scr = QApplication.primaryScreen()
            rate = scr.refreshRate() if scr is not None else 0.0
            if rate and rate > 1.0:
                _ANIM_INTERVAL_MS = max(3, int(round(1000.0 / rate)))
        except Exception:
            pass
    return _ANIM_INTERVAL_MS


class _TimerAnim(QObject):
    """QTimer 自驱动画：tick 间隔自动对齐屏幕刷新率（高刷屏可跑满 >60fps）。"""

    def __init__(self, owner, start, end, dur, apply_fn, on_end=None,
                 curve=None):
        super().__init__(owner)
        self._v0 = float(start)
        self._v1 = float(end)
        self._dur = max(1.0, float(dur))
        self._apply = apply_fn
        self._on_end = on_end
        self._ease = QEasingCurve(curve if curve is not None
                                  else QEasingCurve.OutCubic)
        self._t0 = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(_anim_interval())
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def stop(self):
        t, self._timer = self._timer, None
        if t is not None:
            t.stop()
            t.deleteLater()

    def _tick(self):
        p = min(1.0, (time.monotonic() - self._t0) * 1000.0 / self._dur)
        v = self._v0 + (self._v1 - self._v0) * self._ease.valueForProgress(p)
        self._apply(v)
        if p >= 1.0:
            on_end = self._on_end
            self.stop()
            if on_end is not None:
                on_end()
            self.deleteLater()


def animate_value(owner, start, end, dur, apply_fn, on_end=None,
                  curve=QEasingCurve.OutCubic):
    """轻量数值动画：只做一次插值回调，避免为每个属性单独建动画对象。"""
    return _TimerAnim(owner, start, end, dur, apply_fn, on_end, curve)


def stop_anim(a):
    """停止动画；动画已随 deleteLater 释放时静默忽略。"""
    if a is None:
        return
    try:
        a.stop()
    except RuntimeError:
        pass


# ---------- 无框窗口原生行为（拖动 / 缩放 / 双击最大化） ----------
WM_NCHITTEST = 0x0084
HTCLIENT = 1
HTCAPTION = 2
HTLEFT, HTRIGHT, HTTOP, HTTOPLEFT = 10, 11, 12, 13
HTTOPRIGHT, HTBOTTOM, HTBOTTOMLEFT, HTBOTTOMRIGHT = 14, 15, 16, 17
RESIZE_MARGIN = 8
_INTERACTIVE = (QAbstractButton, QLineEdit, QComboBox, QListWidget, QTableWidget)


def nc_hit_test(win, message):
    """处理 WM_NCHITTEST：边缘 8px 返回缩放区，标题栏返回拖动区。"""
    msg = wintypes.MSG.from_address(int(message))
    if msg.message != WM_NCHITTEST:
        return None
    x = ctypes.c_short(msg.lParam & 0xFFFF).value
    y = ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value
    dpr = win.devicePixelRatioF() or 1.0
    local = win.mapFromGlobal(QPoint(round(x / dpr), round(y / dpr)))

    if not win.isMaximized() and not win.isFullScreen():
        m = RESIZE_MARGIN
        left = local.x() <= m
        right = local.x() >= win.width() - m
        top = local.y() <= m
        bottom = local.y() >= win.height() - m
        if top and left:
            return HTTOPLEFT
        if top and right:
            return HTTOPRIGHT
        if bottom and left:
            return HTBOTTOMLEFT
        if bottom and right:
            return HTBOTTOMRIGHT
        if left:
            return HTLEFT
        if right:
            return HTRIGHT
        if top:
            return HTTOP
        if bottom:
            return HTBOTTOM

    node = win.childAt(local)
    while node is not None and node is not win:
        if isinstance(node, _INTERACTIVE):
            return HTCLIENT
        if isinstance(node, TitleBar):
            return HTCAPTION
        node = node.parentWidget()
    return HTCLIENT


# 界面线性图标 → Lucide 图标名（ISC 开源许可，本地 assets/ui/icons）
LINE_SVG = {
    "close": "x", "min": "minus", "max": "square", "restore": "copy",
    "menu": "panel-left", "refresh": "refresh-cw", "rules": "sliders-horizontal",
    "theme": "palette", "search": "search", "clock": "clock", "plus": "plus",
    "mic": "mic", "settings": "settings", "perf": "monitor",
    "back": "arrow-left", "health": "shield-check",
}


def line_icon(kind, color, size=18):
    """界面线条图标：优先 Lucide SVG（2px 圆角笔画，随主题着色），
    资源缺失时回落到下方手绘实现。"""
    pm = icons.svg_pixmap(LINE_SVG.get(kind), color, 128)
    if pm is not None:
        ic = QIcon(pm)
        if not ic.isNull():
            return ic
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(2.0)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color), 1.6)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    if kind == "close":
        p.drawLine(QPointF(5, 5), QPointF(13, 13))
        p.drawLine(QPointF(13, 5), QPointF(5, 13))
    elif kind == "min":
        p.drawLine(QPointF(4.5, 10), QPointF(13.5, 10))
    elif kind == "max":
        p.drawRoundedRect(QRectF(4.5, 4.5, 9, 9), 2, 2)
    elif kind == "restore":
        p.drawRoundedRect(QRectF(4.5, 6.5, 7, 7), 1.6, 1.6)
        p.drawPolyline([QPointF(7.5, 6.2), QPointF(7.5, 3.5),
                        QPointF(13.5, 3.5), QPointF(13.5, 10.5)])
    elif kind == "menu":
        for y in (5.5, 9.5, 13.5):
            p.drawLine(QPointF(4, y), QPointF(14, y))
    elif kind == "refresh":
        p.drawArc(QRectF(4, 4, 10, 10), 30 * 16, 280 * 16)
        p.drawLine(QPointF(12.2, 12.8), QPointF(11.2, 10.9))
        p.drawLine(QPointF(12.2, 12.8), QPointF(14.0, 11.6))
    elif kind == "rules":
        for y, kx in ((4.5, 11.5), (9.0, 5.5), (13.5, 9.0)):
            p.drawLine(QPointF(3, y), QPointF(15, y))
            p.setBrush(QColor(color))
            p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(kx, y), 2.5, 2.5)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
    elif kind == "theme":
        p.drawEllipse(QRectF(4.5, 4.5, 10, 10))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color))
        p.drawPie(QRectF(4.5, 4.5, 10, 10), 90 * 16, 180 * 16)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(4.5, 4.5, 10, 10))
    elif kind == "search":
        p.drawEllipse(QRectF(4, 4, 8.5, 8.5))
        p.drawLine(QPointF(11.8, 11.8), QPointF(14.5, 14.5))
    elif kind == "clock":
        p.drawEllipse(QRectF(3.5, 3.5, 13, 13))
        p.drawLine(QPointF(10, 6.2), QPointF(10, 10.2))
        p.drawLine(QPointF(10, 10.2), QPointF(12.8, 11.8))
    elif kind == "plus":
        p.drawLine(QPointF(9, 4.5), QPointF(9, 13.5))
        p.drawLine(QPointF(4.5, 9), QPointF(13.5, 9))
    elif kind == "mic":
        # 话筒主体（竖向胶囊）
        p.drawRoundedRect(QRectF(6.9, 2.6, 4.2, 8.0), 2.1, 2.1)
        # U 型支架（下半弧，开口向上）
        p.drawArc(QRectF(5.0, 5.6, 8.0, 8.0), 180 * 16, 180 * 16)
        # 话筒杆 + 底座
        p.drawLine(QPointF(9, 13.6), QPointF(9, 15.0))
        p.drawLine(QPointF(6.2, 15.4), QPointF(11.8, 15.4))
    p.end()
    return QIcon(pm)


def tray_icon():
    """托盘 / 任务栏图标 = 收纳软件图标.ico（缺失时回退品牌标识）。"""
    return icons.app_icon()


class _GlobalHotkeyFilter(QAbstractNativeEventFilter):
    """全局热键 Ctrl+Alt+S：唤出 / 隐藏面板。

    右缘箭头被遮挡或失效时的兜底入口（系统级注册，任何前台程序下生效）。
    """

    WM_HOTKEY = 0x0312
    MOD_CONTROL = 0x0002
    MOD_ALT = 0x0001

    def __init__(self, cb, hotkey_id=0xB00B):
        super().__init__()
        self._cb = cb
        self._id = hotkey_id
        self._registered = bool(ctypes.windll.user32.RegisterHotKey(
            None, self._id, self.MOD_CONTROL | self.MOD_ALT, ord("S")))

    @property
    def registered(self):
        return self._registered

    def nativeEventFilter(self, eventType, message):
        if eventType == "windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == self.WM_HOTKEY and msg.wParam == self._id:
                self._cb()
                return True, 0
        return False, 0


class TitleBar(QFrame):
    """自定义标题栏：拖动 / 双击最大化由 WM_NCHITTEST(HTCAPTION) 原生处理。"""

    def __init__(self, window):
        super().__init__(window)
        self.setObjectName("titlebar")
        self.setFixedHeight(60)


class AnimatedIconButton(QPushButton):
    """顶栏图标按钮：悬停底色淡入 + 按下微缩，自绘以避免 QSS 重排版。"""

    def __init__(self, kind, tokens, tip="", diameter=36, danger=False,
                 parent=None):
        super().__init__(parent)
        self._kind = kind
        self._tokens = tokens
        self._diameter = diameter
        self._danger = danger
        self._hover = 0.0
        self._press = False
        self._anim = None
        self.setFixedSize(diameter, diameter)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tip)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFlat(True)
        self._pix = self._make_pix(tokens["TEXT2"])
        self._pix_white = self._make_pix("#ffffff")

    def _make_pix(self, color):
        pm = line_icon(self._kind, color, 18).pixmap(36, 36)
        pm.setDevicePixelRatio(2.0)
        return pm

    def set_kind(self, kind):
        self._kind = kind
        self._pix = self._make_pix(self._tokens["TEXT2"])
        self._pix_white = self._make_pix("#ffffff")
        self.update()

    def set_tokens(self, tokens):
        self._tokens = tokens
        self._pix = self._make_pix(tokens["TEXT2"])
        self._pix_white = self._make_pix("#ffffff")
        self.update()

    def _animate(self, target):
        stop_anim(self._anim)
        self._anim = animate_value(self, self._hover, target, 130,
                                   self._set_hover)

    def _set_hover(self, v):
        self._hover = v
        self.update()

    def enterEvent(self, e):
        self._animate(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._animate(0.0)
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        self._press = True
        self.update()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        self._press = False
        self.update()
        super().mouseReleaseEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        r = QRectF(1, 1, w - 2, h - 2)
        danger_on = self._danger and self._hover > 0.05
        if danger_on:
            bg = qcolor("#e81123")
            bg.setAlphaF(min(1.0, self._hover))
        else:
            bg = qcolor(self._tokens["ROW_HOVER"])
            bg.setAlphaF(bg.alphaF() * self._hover)
        if self._press:
            bg.setAlphaF(min(1.0, bg.alphaF() + 0.06))
        if bg.alphaF() > 0.01:
            p.setPen(Qt.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(r, 11, 11)

        pm = self._pix_white if danger_on else self._pix
        side = 18.0 * (0.9 if self._press else 1.0)
        cx, cy = w / 2.0, h / 2.0
        p.drawPixmap(QRectF(cx - side / 2, cy - side / 2, side, side), pm,
                     QRectF(0, 0, pm.width(), pm.height()))
        p.end()


class ToggleSwitch(QAbstractButton):
    """极简开关（自绘）：轨道圆角矩形 + 白色滑块，位置带过渡动画。"""

    def __init__(self, palette_fn=None, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(40, 22)
        self.setFocusPolicy(Qt.NoFocus)
        self._palette_fn = palette_fn or (
            lambda: {"ACCENT": ACCENT, "BORDER": "#303030"})
        self._pos = 0.0
        self._anim = None
        self.toggled.connect(self._animate)

    def _animate(self, checked):
        stop_anim(self._anim)
        self._anim = animate_value(self, self._pos, 1.0 if checked else 0.0,
                                   150, self._set_pos)

    def _set_pos(self, v):
        self._pos = v
        self.update()

    def setChecked(self, checked):
        super().setChecked(checked)
        self._pos = 1.0 if checked else 0.0
        self.update()

    def paintEvent(self, e):
        t = self._palette_fn()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        track = mix(qcolor(t["BORDER"]), qcolor(t["ACCENT"]), self._pos)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(0.5, 0.5, 39, 21), 10.5, 10.5)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QRectF(3.5 + self._pos * 17.5, 3.5, 15, 15))
        p.end()


class GlassSidebar(QFrame):
    """侧栏容器：与内容区同底色（参考图是无边框、无卡片的通栏侧栏）。

    早期版本画的是半透明玻璃卡片 + 渐变 + 品牌光晕，视觉重心偏重；
    改版后侧栏融进窗口底色，层级完全由导航行与分组分隔线承担。
    """

    def __init__(self, tokens, parent=None):
        super().__init__(parent)
        self._tokens = tokens
        self.setAttribute(Qt.WA_StyledBackground, False)

    def set_tokens(self, tokens):
        self._tokens = tokens
        self.update()

    def paintEvent(self, e):
        # 通栏透明：底色由窗口根节点的渐变统一提供
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.end()


class SideDivider(QWidget):
    """侧栏分组分隔线（1px，左右内缩），对齐参考图的分区层次。"""

    def __init__(self, tokens, parent=None):
        super().__init__(parent)
        self._t = tokens
        self.setFixedHeight(9)

    def set_tokens(self, tokens):
        self._t = tokens
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(qcolor(self._t["SIDEBAR_LINE"]), 1))
        y = self.height() // 2 + 0.5
        p.drawLine(QPointF(16, y), QPointF(max(17, self.width() - 16), y))
        p.end()


class LineChevron(QWidget):
    """镂空线性箭头：只描边不填充，展开/收起时旋转 90°。"""

    def __init__(self, color, size=12, parent=None):
        super().__init__(parent)
        self._color = QColor(color)
        self._angle = 0.0
        self._anim = None
        self.setFixedSize(size, size)

    def set_color(self, color):
        self._color = QColor(color)
        self.update()

    def set_angle(self, angle, animated=True):
        stop_anim(self._anim)
        if animated:
            self._anim = animate_value(self, self._angle, angle, 210,
                                       self._set_angle)
        else:
            self._angle = float(angle)
            self.update()

    def _set_angle(self, v):
        self._angle = v
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(self._color, 1.7)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.translate(self.width() / 2.0, self.height() / 2.0)
        p.rotate(self._angle)
        p.drawPolyline([QPointF(-2.2, -4.0), QPointF(2.2, 0.0),
                        QPointF(-2.2, 4.0)])
        p.end()


class SideNavRow(QWidget):
    """侧栏导航行（自绘）：参考图形态——40px 行高、24px 图标、
    无缩进的同级列表、选中为整行中性灰圆角胶囊 + 加粗文字。

    reorderable=True 的行支持按住拖动排序：越过系统的拖动阈值后启动
    QDrag，由容器（NavReorderBody）负责落点计算与重排。
    """

    clicked = Signal(str)
    contextRequested = Signal(str, QPoint)
    dragFinished = Signal(str)
    # 网格里的条目被拖到本行： (分类名, [item key])
    itemsDropped = Signal(str, list)

    ROW_H = 40
    ICON_PX = 22
    PAD_L = 14

    def __init__(self, name, label, tokens, sub=False, show_badge=True,
                 reorderable=False, parent=None):
        super().__init__(parent)
        self.name = name
        self.label = label
        self.sub = sub
        self._t = tokens
        self._count = 0
        self._show_badge = show_badge
        self._active = False
        self._active_flash = 0.0    # 选中瞬间的品牌色闪光 0→1 衰减
        self._flash_anim = None
        self._hover = 0.0
        self._press = False
        self._radius = 10
        # 拖动状态：_reorder_cap 是能力（创建时定），_reorderable 是当前可用
        self._reorder_cap = bool(reorderable)
        self._reorderable = bool(reorderable)
        self._press_pos = QPoint()
        self._drag_armed = False    # 本次按下已越过拖动阈值（用于吞掉随后的点击）
        self._dragging = False      # 正处在 QDrag 模态循环中
        self._drop_hover = False    # 网格条目悬停在本行上方（等待松手归类）
        self.setFixedHeight(self.ROW_H)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setAcceptDrops(True)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._emit_menu)
        self.setToolTip(label)
        self._font = ui_font(14.5)
        self._font_bold = ui_font(14.5, QFont.DemiBold)
        self._badge_font = ui_font(11)
        self._pm_normal = self._pixmap(tokens["NAV_TEXT"])
        self._pm_active = self._pixmap(tokens["TEXT"])
        self._anim = None

    # ---- 数据 ----
    def _icon_px(self):
        return self.ICON_PX

    # 动作行（刷新/设置）使用顶栏线条图标而非分类图标
    _LINE_KINDS = {"__act_refresh__": "refresh", "__act_settings__": "settings",
                   "__act_rules__": "rules", "__act_theme__": "theme",
                   "__act_health__": "health"}

    def _pixmap(self, color):
        kind = self._LINE_KINDS.get(self.name)
        if kind is not None:
            key = ("__line_" + kind, color, self._icon_px())
            pm = _PIX_CACHE.get(key)
            if pm is None:
                # line_icon 坐标空间固定 18px：统一按 18 绘制，再由 QIcon 缩放
                ic = line_icon(kind, color, 18)
                pm = ic.pixmap(self._icon_px() * 2, self._icon_px() * 2)
                pm.setDevicePixelRatio(2.0)
                _PIX_CACHE[key] = pm
            return pm
        cat = {PSEUDO_ALL: "全部", PSEUDO_DESKTOP: "桌面"}.get(self.name,
                                                             self.name)
        key = (cat, color, self._icon_px())
        pm = _PIX_CACHE.get(key)
        if pm is None:
            ic = icons.folder_icon(color) if cat == "文件夹" \
                else icons.cat_icon(cat, color)
            if ic is None:
                ic = icons.folder_icon(color)
            pm = ic.pixmap(self._icon_px() * 2, self._icon_px() * 2)
            pm.setDevicePixelRatio(2.0)
            _PIX_CACHE[key] = pm
        return pm

    def set_count(self, n):
        if self._count != n:
            self._count = n
            self.update()

    def set_active(self, active):
        active = bool(active)
        if self._active != active:
            self._active = active
            if active:
                # 选中闪光：品牌色短暂点亮后衰减，增强「切换成功」的反馈
                stop_anim(self._flash_anim)
                self._active_flash = 0.55
                self._flash_anim = animate_value(
                    self, 0.55, 0.0, 260, self._set_flash)
            self.update()

    def _set_flash(self, v):
        self._active_flash = v
        self.update()

    def set_tokens(self, tokens):
        self._t = tokens
        self._pm_normal = self._pixmap(tokens["NAV_TEXT"])
        self._pm_active = self._pixmap(tokens["TEXT"])
        self.update()

    # ---- 交互 ----
    def _emit_menu(self, pos):
        self.contextRequested.emit(self.name, self.mapToGlobal(pos))

    def _animate_hover(self, target):
        stop_anim(self._anim)
        self._anim = animate_value(self, self._hover, target, 130,
                                   self._set_hover)

    def _set_hover(self, v):
        self._hover = v
        self.update()

    def enterEvent(self, e):
        self._animate_hover(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._animate_hover(0.0)
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press = True
            self._press_pos = e.position().toPoint()
            self._drag_armed = False
            self.update()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press = False
            armed = self._drag_armed
            self._drag_armed = False
            self.update()
            # 拖动过的这一下不再当作点击，避免误切分类
            if not armed and self.rect().contains(e.position().toPoint()):
                self.clicked.emit(self.name)
        super().mouseReleaseEvent(e)

    def mouseMoveEvent(self, e):
        if (self._reorderable and not self._dragging
                and (e.buttons() & Qt.LeftButton) and not self._drag_armed):
            moved = (e.position().toPoint() - self._press_pos).manhattanLength()
            if moved >= QApplication.startDragDistance():
                self._drag_armed = True
                self._begin_drag()
                return
        super().mouseMoveEvent(e)

    # ---- 接收网格条目：拖到分类上松手 = 批量归类 ----
    def _dropped_keys(self, mime):
        if mime is None or not mime.hasFormat(ITEM_DRAG_MIME):
            return []
        try:
            raw = bytes(mime.data(ITEM_DRAG_MIME)).decode("utf-8")
            keys = json.loads(raw)
        except Exception:
            return []
        if not isinstance(keys, list):
            return []
        return [k for k in keys if isinstance(k, str) and k]

    def _accepts_items(self):
        if not self.name or self.name.startswith("__act"):
            return False
        # 「桌面」是实时视图，「未分类」不是手动分类目标
        return self.name not in (PSEUDO_DESKTOP, "未分类")

    def _set_drop_hover(self, on):
        on = bool(on)
        if self._drop_hover != on:
            self._drop_hover = on
            self.update()

    def dragEnterEvent(self, e):
        if self._accepts_items() and self._dropped_keys(e.mimeData()):
            self._set_drop_hover(True)
            e.acceptProposedAction()
            return
        e.ignore()

    def dragMoveEvent(self, e):
        if self._accepts_items() and self._dropped_keys(e.mimeData()):
            self._set_drop_hover(True)
            e.acceptProposedAction()
            return
        e.ignore()

    def dragLeaveEvent(self, e):
        self._set_drop_hover(False)
        super().dragLeaveEvent(e)

    def dropEvent(self, e):
        keys = self._dropped_keys(e.mimeData()) if self._accepts_items() else []
        self._set_drop_hover(False)
        if not keys:
            e.ignore()
            return
        e.acceptProposedAction()
        self.itemsDropped.emit(self.name, keys)

    # ---- 拖动排序 ----
    def set_reorderable(self, on):
        """缩略态（图标模式）下关闭拖动，避免误触。"""
        self._reorderable = bool(on) and self._reorder_cap

    def _begin_drag(self):
        # 先抓未淡化的原样作为拖影，再让原位进入「被拿起」的淡化态
        pm = self.grab()
        self._dragging = True
        self._press = False
        self._hover = 0.0
        self.update()

        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(NAV_DRAG_MIME, self.name.encode("utf-8"))
        drag.setMimeData(mime)

        # 拖影：整行半透明跟随鼠标，原位留一条淡化的「占位」
        ghost = QPixmap(pm.size())
        ghost.setDevicePixelRatio(pm.devicePixelRatio())
        ghost.fill(Qt.transparent)
        gp = QPainter(ghost)
        gp.setOpacity(0.9)
        gp.drawPixmap(0, 0, pm)
        gp.end()
        drag.setPixmap(ghost)
        drag.setHotSpot(QPoint(min(28, self.width() // 2),
                               self.height() // 2))

        try:
            drag.exec(Qt.MoveAction)
        finally:
            self._dragging = False
            self.update()
            self._animate_hover(1.0 if self.underMouse() else 0.0)
            self.dragFinished.emit(self.name)

    # ---- 绘制 ----
    def paintEvent(self, e):
        t = self._t
        w, h = self.width(), self.height()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self._dragging:
            p.setOpacity(0.4)    # 原位淡化，提示这一行正被「拿起来」

        compact = w < 118
        strength = max(self._hover, 1.0 if self._active else 0.0)
        if strength > 0.01:
            if self._active:
                bg = qcolor(t["NAV_SEL"])
            else:
                bg = qcolor(t["ROW_HOVER"])
                bg.setAlphaF(bg.alphaF() * strength)
            if self._press and not self._active:
                bg.setAlphaF(min(1.0, bg.alphaF() + 0.04))
            p.setPen(Qt.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(QRectF(0, 0, w, h),
                              self._radius, self._radius)

        if self._active_flash > 0.01 and not compact:
            flash = qcolor(t["ACCENT"])
            flash.setAlphaF(flash.alphaF() * self._active_flash * 0.35)
            p.setPen(Qt.NoPen)
            p.setBrush(flash)
            p.drawRoundedRect(QRectF(0, 0, w, h), self._radius, self._radius)

        # 网格条目悬停：虚线强调框 + 淡色底，明确「松手就归到这里」
        if self._drop_hover:
            accent = qcolor(t["ACCENT"])
            fill = qcolor(accent)
            fill.setAlphaF(0.10)
            pen = QPen(accent, 1.4)
            pen.setStyle(Qt.DashLine)
            p.setPen(pen)
            p.setBrush(fill)
            p.drawRoundedRect(QRectF(0.8, 0.8, w - 1.6, h - 1.6),
                              self._radius, self._radius)

        px = self._icon_px()
        if compact:
            ix = (w - px) / 2.0
        else:
            ix = float(self.PAD_L)
        iy = (h - px) / 2.0
        pm = self._pm_active if self._active else self._pm_normal
        p.drawPixmap(QRectF(ix, iy, px, px), pm,
                     QRectF(0, 0, pm.width(), pm.height()))

        if compact:
            p.end()
            return

        fm = QFontMetrics(self._font)
        tx = ix + px + 12.0
        badge_w = 0.0
        if self._show_badge and self._count is not None:
            badge_w = max(22.0, QFontMetrics(self._badge_font)
                          .horizontalAdvance(str(self._count)) + 13.0)
        avail = max(20.0, w - tx - 14.0 - (badge_w + 8.0 if badge_w else 0.0))

        text = fm.elidedText(self.label, Qt.ElideRight, int(avail))
        if self._active:
            color = qcolor(t["TEXT"])
        else:
            color = mix(qcolor(t["NAV_TEXT"]), qcolor(t["TEXT"]),
                        max(self._hover, 0.0))
        p.setFont(self._font_bold if self._active else self._font)
        p.setPen(color)
        p.drawText(QRectF(tx, 0, avail, h),
                   Qt.AlignVCenter | Qt.AlignLeft, text)

        if badge_w:
            bh = 19.0
            bx = w - 12.0 - badge_w
            badge = qcolor(t["BADGE_BG"])
            p.setPen(Qt.NoPen)
            p.setBrush(badge)
            p.drawRoundedRect(QRectF(bx, (h - bh) / 2, badge_w, bh), 9, 9)
            p.setFont(self._badge_font)
            p.setPen(qcolor(t["TEXT2"], 0.95))
            p.drawText(QRectF(bx, 0, badge_w, h), Qt.AlignCenter,
                       str(self._count))
        p.end()


class NavGroupHeader(QWidget):
    """二级菜单分组头：标题 + 计数 + 镂空箭头，点击展开/收起。"""

    toggled = Signal(bool)

    def __init__(self, title, tokens, parent=None):
        super().__init__(parent)
        self._t = tokens
        self._title = title
        self._open = True
        self._hover = 0.0
        self._anim = None
        self._font = ui_font(14.5, QFont.DemiBold)
        self.setFixedHeight(38)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.chevron = LineChevron(tokens["TEXT2"], 12, self)

    def set_tokens(self, tokens):
        self._t = tokens
        self.chevron.set_color(tokens["TEXT2"])
        self.update()

    def set_open(self, is_open, animated=True):
        self._open = bool(is_open)
        self.chevron.set_angle(90.0 if self._open else 0.0, animated)
        self.update()

    def resizeEvent(self, e):
        tw = QFontMetrics(self._font).horizontalAdvance(self._title)
        self.chevron.move(min(self.width() - 24, 14 + tw + 7),
                          (self.height() - 12) // 2)
        super().resizeEvent(e)

    def _animate_hover(self, target):
        stop_anim(self._anim)
        self._anim = animate_value(self, self._hover, target, 130,
                                   self._set_hover)

    def _set_hover(self, v):
        self._hover = v
        self.update()

    def enterEvent(self, e):
        self._animate_hover(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._animate_hover(0.0)
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(
                e.position().toPoint()):
            self.toggled.emit(not self._open)
        super().mouseReleaseEvent(e)

    def paintEvent(self, e):
        t = self._t
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self._hover > 0.01:
            bg = qcolor(t["ROW_HOVER"])
            bg.setAlphaF(bg.alphaF() * self._hover * 0.7)
            p.setPen(Qt.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(QRectF(0, 3, self.width(), self.height() - 6),
                              9, 9)
        p.setFont(self._font)
        p.setPen(qcolor(t["TEXT"]))
        p.drawText(QRectF(14, 0, self.width() - 40, self.height()),
                   Qt.AlignVCenter | Qt.AlignLeft, self._title)
        p.end()


class NavDropIndicator(QWidget):
    """插入指示线：独立覆盖层，压在被拖动行之上，首/末位也不会被裁掉。"""

    LINE_H = 2.5

    def __init__(self, parent, tokens_fn):
        super().__init__(parent)
        self._tokens_fn = tokens_fn
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.hide()

    def paintEvent(self, e):
        t = self._tokens_fn()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        y = self.height() / 2.0
        pen = QPen(qcolor(t["ACCENT"]), self.LINE_H)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawLine(QPointF(20.0, y), QPointF(max(21.0, self.width() - 14.0), y))
        # 左端圆点：给插入点一个明确的视觉锚
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(t["ACCENT"]))
        p.drawEllipse(QPointF(17.0, y), 3.2, 3.2)
        p.end()


class NavReorderBody(QWidget):
    """分类行容器：接收同类行的拖动，实时显示插入位置并在落点重排。

    两处约束：
    1. 特殊分类（文件夹 / 特殊文件 / 未分类）固定钉在末尾——不参与拖动，
       拖到它们上方时视为插到普通分类末尾（配置层同样按此规则落库）；
    2. 行数超出可视高度时，拖到上下边缘自动滚动，保证长列表也能拖到位。
    """

    reordered = Signal(list)     # 新的普通分类顺序（名称列表）

    EDGE = 30                    # 触发自动滚动的边缘带宽
    SCROLL_STEP = 14             # 每次滚动的像素

    def __init__(self, tokens, scroll=None, parent=None):
        super().__init__(parent)
        self._t = tokens
        self._scroll = scroll
        self._drag_name = None
        self._drop_index = None
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAcceptDrops(True)
        self._indicator = NavDropIndicator(self, lambda: self._t)
        self._auto = QTimer(self)
        self._auto.setInterval(16)
        self._auto.timeout.connect(self._auto_tick)
        self._auto_dir = 0

    def set_tokens(self, tokens):
        self._t = tokens
        self.update()

    # ---- 行读取 ----
    def rows(self):
        lay = self.layout()
        out = []
        if lay is None:
            return out
        for i in range(lay.count()):
            w = lay.itemAt(i).widget()
            if isinstance(w, SideNavRow):
                out.append(w)
        return out

    def _movable_rows(self):
        # 以行的能力位为准：分类区里特殊分类不可动，顶部两行都可动
        return [r for r in self.rows() if r._reorder_cap]

    # ---- 拖放 ----
    def dragEnterEvent(self, e):
        name = self._mime_name(e)
        if name and name in [r.name for r in self._movable_rows()]:
            self._drag_name = name
            self._update_index(e.position().toPoint())
            self._update_autoscroll(e.position().toPoint())
            e.acceptProposedAction()
            return
        e.ignore()

    def dragMoveEvent(self, e):
        if not self._drag_name:
            e.ignore()
            return
        self._update_index(e.position().toPoint())
        self._update_autoscroll(e.position().toPoint())
        e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self._reset()
        super().dragLeaveEvent(e)

    def dropEvent(self, e):
        name = self._drag_name
        self._update_index(e.position().toPoint())
        idx = self._drop_index
        self._reset()
        if not name or idx is None:
            e.ignore()
            return
        rows = self._movable_rows()
        names = [r.name for r in rows]
        if name not in names:
            e.ignore()
            return
        old = names.index(name)
        new_names = [n for n in names if n != name]
        # 落点索引是在「含被拖行的完整列表」上算的，移除自身后需要左移一位
        at = max(0, min(len(new_names), idx - (1 if idx > old else 0)))
        new_names.insert(at, name)
        e.acceptProposedAction()
        if new_names == names:
            return
        self._apply_order(new_names)
        self.reordered.emit(new_names)

    @staticmethod
    def _mime_name(e):
        md = e.mimeData()
        if md is None or not md.hasFormat(NAV_DRAG_MIME):
            return None
        try:
            return bytes(md.data(NAV_DRAG_MIME)).decode("utf-8")
        except Exception:
            return None

    def cancel_drag(self):
        """拖动收尾兜底：drop 已处理过也无害，Esc 取消时靠这里清掉指示线。"""
        self._reset()

    def _reset(self):
        self._auto.stop()
        self._auto_dir = 0
        self._drag_name = None
        self._drop_index = None
        self._indicator.hide()
        self.update()

    # ---- 落点计算 ----
    def _update_index(self, pos):
        rows = self._movable_rows()
        if not rows or not self._drag_name:
            self._drop_index = None
            self._indicator.hide()
            return
        y = pos.y()
        idx = len(rows)
        for i, r in enumerate(rows):
            if y < r.geometry().center().y():
                idx = i
                break
        if idx != self._drop_index:
            self._drop_index = idx
            self._sync_indicator()

    def _sync_indicator(self):
        rows = self._movable_rows()
        if self._drop_index is None or not rows:
            self._indicator.hide()
            return
        if self._drop_index < len(rows):
            y = float(rows[self._drop_index].geometry().top()) + 1.0
        else:
            y = float(rows[-1].geometry().bottom()) - 1.0
        h = 6
        self._indicator.setGeometry(0, int(round(y)) - h // 2, self.width(), h)
        self._indicator.show()
        self._indicator.raise_()
        self._indicator.update()

    def _apply_order(self, names):
        """把行按新顺序就位：先全部摘出布局再依次插回，避免索引漂移。"""
        lay = self.layout()
        if lay is None:
            return
        by_name = {r.name: r for r in self.rows()}
        rows = [by_name[n] for n in names if n in by_name]
        for r in rows:
            lay.removeWidget(r)
        for i, r in enumerate(rows):
            lay.insertWidget(i, r)
        lay.activate()
        self.updateGeometry()

    # ---- 边缘自动滚动 ----
    def _update_autoscroll(self, pos):
        sa = self._scroll
        if sa is None:
            return
        vp = sa.viewport()
        y = self.mapTo(vp, pos).y()
        d = 0
        if y < self.EDGE:
            d = -1
        elif y > vp.height() - self.EDGE:
            d = 1
        if d == self._auto_dir:
            return
        self._auto_dir = d
        if d:
            self._auto.start()
        else:
            self._auto.stop()

    def _auto_tick(self):
        sa = self._scroll
        if sa is None or not self._auto_dir:
            self._auto.stop()
            return
        bar = sa.verticalScrollBar()
        before = bar.value()
        bar.setValue(before + self._auto_dir * self.SCROLL_STEP)
        if bar.value() == before:      # 已到顶/底
            self._auto.stop()
            return
        # 鼠标未移动时也要重算落点，否则指示线会停在旧位置
        if self._drag_name:
            self._update_index(self.mapFromGlobal(QCursor.pos()))

    # ---- 绘制 ----
    def resizeEvent(self, e):
        # 行宽随容器变化时，指示线宽度跟着走
        if self._indicator.isVisible():
            self._sync_indicator()
        super().resizeEvent(e)


class NavPseudoBody(NavReorderBody):
    """顶部两行（桌面 / 全部）：中间固定一条分隔线，仅允许这两行互换顺序。

    与分类区的差别：分隔线属于本区块，换序后仍夹在两行之间，不参与拖动。
    """

    def __init__(self, tokens, parent=None):
        super().__init__(tokens, None, parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self._divider = SideDivider(tokens)
        self._order = []

    def attach(self, rows):
        """挂入两行，按「行 / 分隔线 / 行」组成固定结构。"""
        self._order = list(rows)
        self._relayout()

    def order(self):
        return [r.name for r in self._order]

    def set_order(self, names):
        names = [n for n in (names or [])]
        if sorted(names) != sorted(self.order()):
            return False
        self._apply_order(names)
        return True

    def _relayout(self):
        lay = self.layout()
        if lay is None or not self._order:
            return
        seq = []
        for i, r in enumerate(self._order):
            if i:
                seq.append(self._divider)
            seq.append(r)
        for w in seq:
            lay.removeWidget(w)
        for i, w in enumerate(seq):
            lay.insertWidget(i, w)
        lay.activate()
        self.updateGeometry()

    def _apply_order(self, names):
        by = {r.name: r for r in self._order}
        ordered = [by[n] for n in names if n in by]
        if len(ordered) != len(self._order):
            return
        self._order = ordered
        self._relayout()

    def set_tokens(self, tokens):
        super().set_tokens(tokens)
        self._divider.set_tokens(tokens)


class NavPanel(QWidget):
    """一级导航 + 可折叠的二级分类菜单。"""

    categoryChanged = Signal(str)
    contextRequested = Signal(str, QPoint)
    groupToggled = Signal(bool)
    orderChanged = Signal(list)      # 分类行被拖动重排后的新顺序
    topOrderChanged = Signal(list)   # 桌面 / 全部 互换后的新顺序
    itemsDropped = Signal(str, list)  # 网格条目被拖到某个分类上

    def __init__(self, tokens, parent=None):
        super().__init__(parent)
        self._t = tokens
        self._rows = {}
        self._current = PSEUDO_ALL
        self._open = True
        self._mini = False
        self._group_anim = None
        self.setAttribute(Qt.WA_TranslucentBackground)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("navScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setAttribute(Qt.WA_TranslucentBackground)
        self.scroll.viewport().setAutoFillBackground(False)
        lay.addWidget(self.scroll)

        self.body = QWidget()
        self.body.setObjectName("navBody")
        self.body.setAttribute(Qt.WA_TranslucentBackground)
        self.flow = QVBoxLayout(self.body)
        self.flow.setContentsMargins(10, 10, 10, 10)
        self.flow.setSpacing(2)

        self.row_desktop = SideNavRow(PSEUDO_DESKTOP, "桌面", tokens,
                                      show_badge=False, reorderable=True)
        self.row_desktop.clicked.connect(self._select)
        self.row_desktop.contextRequested.connect(self.contextRequested.emit)
        self.row_desktop.itemsDropped.connect(self.itemsDropped)
        self.row_desktop.setToolTip("桌面当前的内容（随桌面变化自动刷新）")

        self.row_all = SideNavRow(PSEUDO_ALL, "全部", tokens, show_badge=False,
                                  reorderable=True)
        self.row_all.clicked.connect(self._select)
        self.row_all.contextRequested.connect(self.contextRequested.emit)
        self.row_all.itemsDropped.connect(self.itemsDropped)

        self.divider = SideDivider(tokens)
        self.group_head = NavGroupHeader("分类", tokens)
        self.group_head.toggled.connect(self._on_group_toggle)

        self.top_body = NavPseudoBody(tokens)
        self.top_body.attach([self.row_desktop, self.row_all])
        self.top_body.reordered.connect(self._on_top_reordered)
        self.row_desktop.dragFinished.connect(self.top_body.cancel_drag)
        self.row_all.dragFinished.connect(self.top_body.cancel_drag)

        self.group_body = NavReorderBody(tokens, self.scroll)
        self.group_body.reordered.connect(self._on_rows_reordered)
        self.group_flow = QVBoxLayout(self.group_body)
        self.group_flow.setContentsMargins(0, 0, 0, 0)
        self.group_flow.setSpacing(2)

        self.flow.addWidget(self.top_body)
        self.flow.addWidget(self.divider)
        self.flow.addWidget(self.group_head)
        self.flow.addWidget(self.group_body)
        self.flow.addStretch(1)

        self.scroll.setWidget(self.body)
        self._rows[PSEUDO_DESKTOP] = self.row_desktop
        self._rows[PSEUDO_ALL] = self.row_all

    # ---------- 构建 ----------
    def rebuild(self, categories, label_of, counts):
        for name, row in list(self._rows.items()):
            if name in (PSEUDO_ALL, PSEUDO_DESKTOP):
                continue
            row.setParent(None)
            row.deleteLater()
        self._rows = {PSEUDO_DESKTOP: self.row_desktop,
                      PSEUDO_ALL: self.row_all}
        while self.group_flow.count():
            item = self.group_flow.takeAt(0)
            if item.widget():
                item.widget().setParent(None)

        for cat in categories:
            row = SideNavRow(cat, label_of.get(cat, cat), self._t, sub=True,
                             show_badge=False,
                             reorderable=cat not in SPECIAL_CATEGORIES)
            row.clicked.connect(self._select)
            row.contextRequested.connect(self.contextRequested.emit)
            row.itemsDropped.connect(self.itemsDropped)
            row.dragFinished.connect(self.group_body.cancel_drag)
            self.group_flow.addWidget(row)
            self._rows[cat] = row

        for row in self._rows.values():
            row.set_reorderable(not self._mini)
        self.set_counts(counts)
        self.set_current(self._current)
        self._apply_group(animate=False)

    def _on_rows_reordered(self, names):
        """容器内已完成视觉重排，这里把顺序向上同步（由主窗口落库）。"""
        self.orderChanged.emit(list(names))

    def _on_top_reordered(self, names):
        self.topOrderChanged.emit(list(names))

    def set_top_order(self, names):
        """按配置恢复顶部两行顺序；非法输入回落为 桌面 → 全部。"""
        order = [n for n in (names or [])
                 if n in (PSEUDO_DESKTOP, PSEUDO_ALL)]
        if len(order) != 2 or order[0] == order[1]:
            order = [PSEUDO_DESKTOP, PSEUDO_ALL]
        if self.top_body.order() != order:
            self.top_body.set_order(order)

    def top_order(self):
        return self.top_body.order()

    def set_counts(self, counts):
        for name, row in self._rows.items():
            row.set_count(counts.get(name, 0))

    def set_current(self, name):
        self._current = name
        for n, row in self._rows.items():
            row.set_active(n == name)

    def current(self):
        return self._current

    def set_tokens(self, tokens):
        self._t = tokens
        for row in self._rows.values():
            row.set_tokens(tokens)
        self.group_head.set_tokens(tokens)
        self.divider.set_tokens(tokens)
        self.top_body.set_tokens(tokens)
        self.group_body.set_tokens(tokens)
        self.update()

    # ---------- 交互 ----------
    def _select(self, name):
        if name != self._current:
            self.set_current(name)
        # 同名也会发一次：主窗口据此从文件夹二级视图退回分类根
        self.categoryChanged.emit(name)

    def _on_group_toggle(self, is_open):
        self._open = is_open
        self.group_head.set_open(is_open, animated=True)
        self._apply_group(animate=True)
        self.groupToggled.emit(bool(is_open))

    def _apply_group(self, animate=True):
        body = self.group_body
        if self._mini:
            body.setVisible(True)
            body.setMaximumHeight(16777215)
            return
        if not animate:
            body.setVisible(self._open)
            body.setMaximumHeight(16777215 if self._open else 0)
            return
        stop_anim(self._group_anim)
        if self._open:
            body.setVisible(True)
            target = body.sizeHint().height()
            start = body.maximumHeight() if body.maximumHeight() < 16000 \
                else float(body.height())
            self._group_anim = animate_value(
                self, start, target, 240, self._set_body_height,
                on_end=lambda: body.setMaximumHeight(16777215))
        else:
            start = body.height() if body.maximumHeight() >= 16000 \
                else float(body.maximumHeight())
            self._group_anim = animate_value(
                self, start, 0, 190, self._set_body_height,
                on_end=lambda: (body.setVisible(False),
                                body.setMaximumHeight(0)))

    def _set_body_height(self, v):
        self.group_body.setMaximumHeight(max(0, int(v)))
        # 收起过程中高度归零即隐藏，保证收尾确定性（不依赖 on_end 时序）
        if not self._open and v <= 0.5:
            self.group_body.setVisible(False)

    def set_group_open(self, is_open, animated=False):
        self._open = bool(is_open)
        self.group_head.set_open(self._open, animated=animated)
        self._apply_group(animate=animated)

    def is_group_open(self):
        return self._open

    def set_mini(self, mini):
        self._mini = bool(mini)
        self.group_head.setVisible(not self._mini)
        # 缩略态只有图标，拖动排序无从判断落点 → 暂停
        for row in self._rows.values():
            row.set_reorderable(not self._mini)
        self._apply_group(animate=False)


class SideSectionLabel(QWidget):
    """侧栏分区标题（不可折叠）：参考图 Explore / More from YouTube 形态。"""

    def __init__(self, title, tokens, parent=None):
        super().__init__(parent)
        self._t = tokens
        self._title = title
        self._font = ui_font(14.5, QFont.DemiBold)
        self.setFixedHeight(38)
        self.setAttribute(Qt.WA_TranslucentBackground)

    def set_tokens(self, tokens):
        self._t = tokens
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setFont(self._font)
        p.setPen(qcolor(self._t["TEXT"]))
        p.drawText(QRectF(14, 0, self.width() - 24, self.height()),
                   Qt.AlignVCenter | Qt.AlignLeft, self._title)
        p.end()


class AppGrid(QListWidget):
    """图标网格：支持 Ctrl/Shift/框选多选，并能把选中项拖到侧栏分类。

    拖动数据只带 item key（JSON），不移动任何真实文件；松手后由主窗口
    写入手动归类。文件夹浏览态（软件内进文件夹）不允许外拖。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragOnly)
        self.setDefaultDropAction(Qt.MoveAction)

    def _drag_keys(self):
        keys = []
        for it in self.selectedItems():
            key = it.data(Qt.ItemDataRole.UserRole + 1)
            if key:
                keys.append(key)
        return list(dict.fromkeys(keys))

    def startDrag(self, supported_actions):
        win = self.window()
        if getattr(win, "_folder_stack", None):
            return                      # 文件夹内部的条目不属于桌面，不能归类
        keys = self._drag_keys()
        if not keys:
            return
        mime = QMimeData()
        mime.setData(ITEM_DRAG_MIME, json.dumps(keys).encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self._drag_pixmap(keys))
        drag.setHotSpot(QPoint(24, 24))
        drag.exec(Qt.MoveAction)

    def _drag_pixmap(self, keys):
        """拖影：首个条目的图标 + 「N 项」标签，让批量拖动一眼可辨。"""
        count = len(keys)
        tokens = getattr(self.window(), "_tokens", None) or {}
        bg = qcolor(tokens.get("SURFACE", "#2b2b2b"))
        bg.setAlphaF(0.96)
        fg = qcolor(tokens.get("TEXT", "#ffffff"))
        border = qcolor(tokens.get("BORDER", "#555555"))
        icon = QIcon()
        items = self.selectedItems()
        if items:
            icon = items[0].icon()
        label = f"{count} 项" if count > 1 else (items[0].text() if items
                                                 else "")
        fm = QFontMetrics(ui_font(12))
        text_w = min(150, fm.horizontalAdvance(label)) if label else 0
        w = 12 + 40 + (10 + text_w if label else 0) + 12
        h = 64
        pm = QPixmap(int(w * 2), int(h * 2))
        pm.setDevicePixelRatio(2.0)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(border, 1))
        p.setBrush(bg)
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 12, 12)
        if not icon.isNull():
            pm_icon = icon.pixmap(80, 80)
            p.drawPixmap(QRectF(12, 12, 40, 40), pm_icon,
                         QRectF(0, 0, pm_icon.width(), pm_icon.height()))
        if label:
            p.setFont(ui_font(12))
            p.setPen(fg)
            p.drawText(QRectF(62, 0, text_w + 4, h),
                       Qt.AlignVCenter | Qt.AlignLeft,
                       fm.elidedText(label, Qt.ElideRight, text_w + 4))
        p.end()
        return pm


class GridDelegate(QStyledItemDelegate):
    """应用卡片委托：参考图的大卡片节奏——大图标 + 两行名称 + 一行分类说明。

    悬停索引由主窗口 eventFilter 通过 HoverEnter/HoverMove/HoverLeave
    直接驱动（不依赖鼠标追踪），过渡进度由内部 QTimer 插值，仅在过渡
    期间触发视口重绘；选中态沿用主题 SEL_BG/SEL_BORDER 绘制。

    GPU 渲染加速（gpu=True）时启用两条硬件友好路径：
    1. 图标纹理缓存 —— 按「条目 key + 设备像素尺寸」预缩放一次，
       动画帧不再调用 QIcon::pixmap 做重复缩放；
    2. 局部重绘 —— 每帧只刷新参与动画的卡片矩形，而不是整片视口，
       使每帧成本与条目数量脱钩（100+ 图标时差异最明显）。
    """

    ICON = 104
    CARD_W = 210
    # 图标之外的固定高度：上下留白 + 两行名称（不含可调行间距）
    BASE_H = 68
    # 纹理缓存上限（LRU）。128px 图标约 55KB/张，192 张 ≈ 10MB；
    # 旧实现是「到 320 张整表清空」，清空瞬间整片网格会重做缩放，
    # 长列表滚动时会周期性卡一下。
    TEX_MAX = 192

    def __init__(self, view, tokens_fn, parent=None, icon=ICON, gpu=False,
                 row_gap=4, h_inset=6):
        super().__init__(parent)
        self._view = view
        self._tokens_fn = tokens_fn
        self._t = 0.0                 # 悬停过渡进度 0..1
        self._target = 0.0
        self._hover_index = None      # QModelIndex
        self._tex = OrderedDict()     # (item_key, device_px, cacheKey) -> 纹理
        self._dirty_rows = set()      # 本帧需要重绘的行（GPU 局部刷新）
        self._icon = int(icon)
        self._row_gap = max(0, int(row_gap))
        self._h_inset = max(0, int(h_inset))
        self._gpu = bool(gpu)
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    # ---- 尺寸 ----
    def card_h(self):
        return self._icon + self.BASE_H + self._row_gap

    def set_h_inset(self, px):
        """卡片左右内缩：单元格宽 = 卡片宽 + 列间距，内缩取间距的一半。"""
        px = max(0, int(px))
        if px != self._h_inset:
            self._h_inset = px

    def set_icon_size(self, px):
        px = max(24, int(px))
        if px != self._icon:
            self._icon = px
            self._tex.clear()

    def set_row_gap(self, px):
        px = max(0, int(px))
        if px != self._row_gap:
            self._row_gap = px

    def set_gpu(self, on):
        on = bool(on)
        if on != self._gpu:
            self._gpu = on
            self._tex.clear()
            self._dirty_rows.clear()
            try:
                self._view.viewport().update()
            except RuntimeError:
                pass

    # ---- 悬停驱动（主窗口 eventFilter 调用）----
    def set_hover_index(self, index):
        if self._hover_index != index:
            if self._hover_index is not None:
                self._dirty_rows.add(self._hover_index.row())
            self._hover_index = index
            if index is not None:
                self._dirty_rows.add(index.row())
            self._t = 0.0
            self._set_target(1.0 if index is not None else 0.0)

    def clear_hover(self):
        self._dirty_rows.clear()
        self.set_hover_index(None)

    def _repaint_rows(self, rows):
        """GPU 路径：只刷新受影响的卡片矩形。"""
        vp = self._view.viewport()
        for row in rows:
            item = self._view.item(row)
            if item is None:
                continue
            r = self._view.visualItemRect(item)
            if r.isEmpty():
                continue
            vp.update(r.adjusted(-2, -2, 2, 2))

    def _tick(self):
        step = 1.0 / 9.0             # ~150ms 完成过渡
        if self._t < self._target:
            self._t = min(self._target, self._t + step)
        elif self._t > self._target:
            self._t = max(self._target, self._t - step)
        if self._gpu and self._dirty_rows:
            self._repaint_rows(self._dirty_rows)
        else:
            self._view.viewport().update()
        if self._t == self._target:
            self._timer.stop()
            self._dirty_rows.clear()

    def _set_target(self, v):
        if self._target != v:
            self._target = v
            self._timer.start()

    def _icon_texture(self, icon, key, side):
        """按设备像素预缩放的图标纹理（GPU 路径），避免每帧重复缩放。

        缓存键必须带 QIcon.cacheKey()：图标是异步加载的，条目先画占位图，
        真实图标到达后若仍命中旧纹理，卡片会永远停在占位图（曾导致
        「大多数图标显示不出来」）。缓存按 LRU 淘汰，不再整表清空。
        """
        dpr = self._view.devicePixelRatioF() or 1.0
        px = max(16, int(round(side * dpr / 4.0)) * 4)
        ck = (key, px, icon.cacheKey())
        pm = self._tex.get(ck)
        if pm is None:
            pm = icon.pixmap(QSize(px, px))
            if pm is None or pm.isNull():
                return None
            if pm.width() != px or pm.height() != px:
                pm = pm.scaled(px, px, Qt.KeepAspectRatio,
                               Qt.SmoothTransformation)
            pm.setDevicePixelRatio(dpr)
            while len(self._tex) >= self.TEX_MAX:
                self._tex.popitem(last=False)
            self._tex[ck] = pm
        else:
            self._tex.move_to_end(ck)
        return pm

    @staticmethod
    def _two_lines(fm, text, maxw):
        """把名称折成最多两行：第一行尽量填满，第二行超长省略。"""
        if fm.horizontalAdvance(text) <= maxw:
            return [text]
        cut = 0
        for i in range(len(text)):
            if fm.horizontalAdvance(text[:i + 1]) > maxw:
                break
            cut = i + 1
        if cut <= 0:
            return [fm.elidedText(text, Qt.ElideRight, maxw)]
        return [text[:cut],
                fm.elidedText(text[cut:].strip(), Qt.ElideRight, maxw)]

    def paint(self, painter, option, index):
        self.initStyleOption(option, index)   # 必须先填充 icon/text/font 等字段
        t = self._tokens_fn()
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        rect = QRectF(option.rect).adjusted(self._h_inset, 4,
                                            -self._h_inset, -4)
        radius = 14.0
        selected = bool(option.state & QStyle.State_Selected)
        hovered = self._hover_index is not None and \
            index.row() == self._hover_index.row() and \
            self._t > 0.01 and not selected
        p = self._t

        # ---- 卡片底色 ----
        if selected:
            bg = qcolor(t["SEL_BG"])
            bg.setAlphaF(max(bg.alphaF(), 0.10))
            painter.setPen(QPen(qcolor(t["SEL_BORDER"]), 1))
            painter.setBrush(bg)
            painter.drawRoundedRect(rect, radius, radius)
        elif hovered:
            bg = qcolor(t["ROW_HOVER"])
            bg.setAlphaF(bg.alphaF() * p)
            painter.setPen(Qt.NoPen)
            painter.setBrush(bg)
            painter.drawRoundedRect(rect, radius, radius)

        # ---- 图标（悬停微放大，无底板）----
        icon = option.icon
        icon_top = rect.top() + 10.0
        if icon is not None and not icon.isNull():
            scale = 1.0 + 0.05 * p if hovered else 1.0
            side = self._icon * scale
            cx = rect.center().x()
            iy = icon_top + (self._icon - side) / 2.0
            if self._gpu:
                # 纹理按最大缩放尺寸预生成，动画帧只做一次采样绘制
                pm = self._icon_texture(
                    icon, index.data(Qt.ItemDataRole.UserRole + 1),
                    self._icon * 1.05)
            else:
                pm = icon.pixmap(int(self._icon * 2), int(self._icon * 2))
                if pm is not None:
                    pm.setDevicePixelRatio(2.0)
            if pm is not None and not pm.isNull():
                slot = QRectF(cx - side / 2.0, iy, side, side)
                painter.drawPixmap(slot, pm,
                                   QRectF(0, 0, pm.width(), pm.height()))
                if index.data(Qt.ItemDataRole.UserRole + 3):
                    # 图片/视频封面的极淡描边：亮色主题下纯白截图（网页、文档）
                    # 否则会和卡片底色糊成一片，看不出边界
                    painter.setPen(QPen(QColor(0, 0, 0, 26), 1))
                    painter.setBrush(Qt.NoBrush)
                    r = side * 0.16
                    painter.drawRoundedRect(
                        slot.adjusted(0.5, 0.5, -0.5, -0.5), r, r)

        # ---- 收藏（置顶）标记：图标右上角一颗小星 ----
        if index.data(Qt.ItemDataRole.UserRole + 4):
            star = qcolor(t["ACCENT"])
            star.setAlphaF(0.92)
            painter.setPen(Qt.NoPen)
            painter.setBrush(star)
            cx = rect.center().x() + self._icon / 2.0 + 3.0
            cy = icon_top + 5.0
            painter.drawPath(self._star_path(cx, cy, 6.4))

        # ---- 名称（最多两行，居中）----
        text = option.text
        text_y = icon_top + self._icon + 8.0
        if text:
            tw = rect.width() - 24.0
            f_name = ui_font(15)
            fm = QFontMetrics(f_name)
            lines = self._two_lines(fm, text, int(tw))
            painter.setFont(f_name)
            painter.setPen(qcolor(t["TEXT"] if selected else t["GRID_TEXT"]))
            for i, line in enumerate(lines[:2]):
                painter.drawText(QRectF(rect.left() + 12, text_y + i * 20.0,
                                        tw, 20.0),
                                 Qt.AlignHCenter | Qt.AlignTop, line)

        painter.restore()

    @staticmethod
    def _star_path(cx, cy, r):
        """五角星路径（字体的 ★ 在部分机器上会掉字形，直接画更稳）。"""
        path = QPainterPath()
        for i in range(10):
            ang = -math.pi / 2.0 + i * math.pi / 5.0
            rr = r if i % 2 == 0 else r * 0.44
            x = cx + rr * math.cos(ang)
            y = cy + rr * math.sin(ang)
            if i == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)
        path.closeSubpath()
        return path


class VoiceBars(QWidget):
    """搜索胶囊内的聆听状态层：音量条 + 实时识别文本。

    定位策略（本轮修正）：作为 search_pill 的子控件铺满胶囊内部，
    而不是浮在窗口上的独立卡片——位置天然贴合搜索框，不会遮挡
    网格图标，也不再依赖跨控件的坐标映射。录音时覆盖输入框，
    显示「正在聆听…」，并把 Vosk 的中间识别结果实时回显，
    让用户能立刻判断是否被听到。
    """

    BAR_N = 5

    def __init__(self, window, pill):
        super().__init__(pill)
        self._win = window
        self._pill = pill
        self._levels = [0.12] * self.BAR_N
        self._target = 0.12
        self._phase = 0.0
        self._hint = ""
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()
        self._timer = QTimer(self)
        self._timer.setInterval(_anim_interval())
        self._timer.timeout.connect(self._tick)
        pill.installEventFilter(self)

    # ---- 生命周期 ----
    def start(self):
        self._reposition()
        self._target = 0.12
        self._hint = ""
        self.show()
        self.raise_()
        self._timer.start()

    def stop(self):
        self._timer.stop()
        self.hide()

    def set_hint(self, text):
        """实时识别文本（可为空，空则显示默认提示）。"""
        text = (text or "").strip()
        if text != self._hint:
            self._hint = text
            self.update()

    def eventFilter(self, obj, ev):
        if obj is self._pill and ev.type() == QEvent.Resize:
            self._reposition()
        return super().eventFilter(obj, ev)

    def reposition(self):
        if self.isVisible():
            self._reposition()

    def _reposition(self):
        r = self._pill.rect().adjusted(1, 1, -1, -1)
        self.setGeometry(r)

    # ---- 动画 ----
    def set_level(self, v):
        try:
            self._target = max(0.10, min(1.0, float(v)))
        except Exception:
            pass

    def _tick(self):
        self._phase += 0.35
        for i in range(self.BAR_N):
            tgt = self._target * (0.55 + 0.45 *
                                  abs(math.sin(self._phase + i * 0.9)))
            self._levels[i] += (tgt - self._levels[i]) * 0.35
        self.update()

    def paintEvent(self, e):
        t = getattr(self._win, "_tokens", {})
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        accent = qcolor(t.get("ACCENT", "#ff4e45"))

        # 底板：与胶囊同形，用不透明表面色盖住输入框
        rad = max(8.0, h / 2.0 - 1.0)
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(t.get("SURFACE2", "#26262a")))
        p.drawRoundedRect(QRectF(0, 0, w, h), rad, rad)
        # 强调描边随音量脉冲
        border = QColor(accent)
        border.setAlphaF(0.35 + 0.55 * min(1.0, self._target * 1.6))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(border, 1.2))
        p.drawRoundedRect(QRectF(0.6, 0.6, w - 1.2, h - 1.2), rad, rad)

        # 音量条（垂直居中）
        bar_w, gap = 3.0, 3.0
        x0 = 16.0
        mid = h / 2.0
        p.setPen(Qt.NoPen)
        for i, lv in enumerate(self._levels):
            bh = 5.0 + lv * 20.0
            c = accent if lv > 0.45 else \
                mix(accent, qcolor(t.get("TEXT2", "#888888")), 0.5)
            p.setBrush(c)
            p.drawRoundedRect(QRectF(x0 + i * (bar_w + gap),
                                     mid - bh / 2.0, bar_w, bh), 1.5, 1.5)

        # 文案：有中间识别结果时回显，否则提示说话
        p.setFont(ui_font(13))
        p.setPen(qcolor(t.get("TEXT2", "#888888")))
        tx = x0 + self.BAR_N * (bar_w + gap) + 10
        text = ("正在聆听… 「%s」" % self._hint) if self._hint \
            else "正在聆听… 说出应用名"
        fm = QFontMetrics(p.font())
        text = fm.elidedText(text, Qt.ElideRight, int(w - tx - 12))
        p.drawText(QRectF(tx, 0, w - tx - 10, h),
                   Qt.AlignVCenter | Qt.AlignLeft, text)
        p.end()


class Toast(QLabel):
    """底部居中的轻提示：淡入上滑出现，停留后淡出（不打断操作流）。"""

    def __init__(self, window):
        super().__init__(window)
        self._win = window
        self.setObjectName("toast")
        self.setAlignment(Qt.AlignCenter)
        self.setWordWrap(False)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()
        self._op = 0.0
        self._y_base = 0
        self._anim = None
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._fade_out)

    def show_message(self, text, ms=1800):
        self.setText(text)
        self.adjustSize()
        w, h = self._win.width(), self._win.height()
        self.adjustSize()
        g = self.geometry()
        self._y_base = h - g.height() - 42
        self.setGeometry(QRect(QPoint((w - g.width()) // 2, self._y_base),
                               g.size()))
        self._hide_timer.start(ms)
        self.show()
        self.raise_()
        if getattr(self, "_op", 0.0) < 1.0:
            stop_anim(self._anim)
            self._op = 0.0
            self._anim = animate_value(self, 0.0, 1.0, 180, self._set_op)

    def update_message(self, text, ms=60000):
        """可见时原地换文案（不重置透明度），用于下载进度等连续刷新。"""
        if self.isVisible():
            self.setText(text)
            self.adjustSize()
            w, h = self._win.width(), self._win.height()
            g = self.geometry()
            self._y_base = h - g.height() - 42
            self.setGeometry(QRect(QPoint((w - g.width()) // 2, self._y_base),
                                   g.size()))
            self._hide_timer.start(ms)
        else:
            self.show_message(text, ms)

    def _set_op(self, v):
        self._op = v
        eff = self._ensure_effect()
        eff.setOpacity(v)
        self.move(self.x(), self._y_base + int(round((1.0 - v) * 14)))

    def _ensure_effect(self):
        eff = self.graphicsEffect()
        if not isinstance(eff, QGraphicsOpacityEffect):
            eff = QGraphicsOpacityEffect(self)
            self.setGraphicsEffect(eff)
        return eff

    def _fade_out(self):
        stop_anim(self._anim)
        self._anim = animate_value(self, self._op, 0.0, 220,
                                   self._set_op, on_end=self.hide)

    def reposition(self, w, h):
        """窗口尺寸变化时保持 Toast 底部居中。"""
        g = self.geometry()
        self.setGeometry(QRect(QPoint((w - g.width()) // 2,
                                      h - g.height() - 42), g.size()))

    def paintEvent(self, e):
        # 玻璃胶囊底 + 细描边
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = getattr(self._win, "_tokens", {})
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        bg = qcolor(t.get("MENU_BG", "#242427"))
        bg.setAlphaF(0.92)
        p.setPen(QPen(qcolor(t.get("BORDER", "#313136")), 1))
        p.setBrush(bg)
        p.drawRoundedRect(r, 10, 10)
        super().paintEvent(e)


class WakeCard(QWidget):
    """语音唤醒后的顶部 mini 卡片。

    独立置顶小窗（不进任务栏、不抢焦点）：淡入 + 17px 下滑出现，
    4.2s 后自动淡出；点击卡片唤出主面板。仅在面板处于后台时弹出。
    """

    opened = Signal()

    W = 452
    H = 92

    def __init__(self, window):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint |
                         Qt.WindowStaysOnTopHint |
                         Qt.WindowDoesNotAcceptFocus)
        self._win = window
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.PointingHandCursor)
        self._title = "语音唤醒"
        self._text = ""
        self._op = 0.0
        self._y_base = 24
        self._anim = None
        self._eff = QGraphicsOpacityEffect(self)
        self._eff.setOpacity(0.0)
        self.setGraphicsEffect(self._eff)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._fade_out)

    # ---- 展示 ----
    def show_wake(self, title, text, sub=""):
        self._title = title or "语音唤醒"
        self._text = text or sub or "点击打开面板"
        self._place()
        self.show()
        self.raise_()
        stop_anim(self._anim)
        self._op = 0.0
        self._eff.setOpacity(0.0)
        self.move(self.x(), self._y_base - 17)
        self._anim = animate_value(self, 0.0, 1.0, 210, self._set_op)
        self._hide_timer.start(4200)

    def _place(self):
        scr = QApplication.primaryScreen()
        avail = scr.availableGeometry() if scr else QRect(0, 0, 1920, 1080)
        self._y_base = avail.top() + 24
        self.setGeometry((avail.width() - self.W) // 2 + avail.left(),
                         self._y_base, self.W, self.H)

    def _set_op(self, v):
        self._op = v
        self._eff.setOpacity(v)
        self.move(self.x(), self._y_base - int(round((1.0 - v) * 17)))

    def _fade_out(self):
        stop_anim(self._anim)
        self._anim = animate_value(self, self._op, 0.0, 190,
                                   self._set_op, on_end=self.hide)

    def close_card(self):
        self._hide_timer.stop()
        stop_anim(self._anim)
        self.hide()

    # ---- 交互 ----
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.opened.emit()
            self.close_card()
        super().mousePressEvent(e)

    # ---- 绘制 ----
    def paintEvent(self, e):
        t = getattr(self._win, "_tokens", {}) or {}
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1.5, self.height() - 1.5)

        bg = qcolor(t.get("MENU_BG", "#242427"))
        bg.setAlphaF(0.97)
        p.setPen(QPen(qcolor(t.get("BORDER", "#313136")), 1))
        p.setBrush(bg)
        p.drawRoundedRect(r, 16, 16)

        # 左侧强调色细条（品牌色 3px，两头收窄）
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(t.get("ACCENT", "#ff4e45")))
        p.drawRoundedRect(QRectF(r.left() + 1, r.top() + 22, 3, self.height()
                                 - 45), 1.5, 1.5)

        # 应用图标
        pm = icons.app_icon().pixmap(64, 64)
        pm.setDevicePixelRatio(2.0)
        p.drawPixmap(QRectF(18, (self.height() - 32) / 2, 32, 32), pm,
                     QRectF(0, 0, pm.width(), pm.height()))

        # 标题 + 识别内容
        p.setFont(ui_font(13.5, QFont.DemiBold))
        p.setPen(qcolor(t.get("TEXT", "#f2f2f4")))
        p.drawText(QRectF(60, 18, self.width() - 96, 22),
                   Qt.AlignLeft | Qt.AlignVCenter, self._title)
        p.setFont(ui_font(13))
        p.setPen(qcolor(t.get("TEXT2", "#a6a6ad")))
        fm = QFontMetrics(ui_font(13))
        p.drawText(QRectF(60, 44, self.width() - 96, 22),
                   Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(self._text, Qt.ElideRight,
                                 int(self.width() - 96)))

        # 右箭头（细线 chevron，避免字体缺字）
        pen = QPen(qcolor(t.get("TEXT2", "#a6a6ad")), 1.6)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        cx, cy = self.width() - 26, self.height() / 2
        p.drawLine(QPointF(cx - 3, cy - 5), QPointF(cx + 2, cy))
        p.drawLine(QPointF(cx + 2, cy), QPointF(cx - 3, cy + 5))
        p.end()


class FlatCombo(QComboBox):
    """无原生箭头样式的下拉框：箭头自绘（随主题变色），与卡片同一视觉语言。"""

    def __init__(self, tokens_fn=None, parent=None):
        super().__init__(parent)
        self._tk = tokens_fn or (lambda: theme_tokens("暗色"))
        self.setObjectName("setCombo")
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, e):
        super().paintEvent(e)
        t = self._tk()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(qcolor(t.get("TEXT2", "#a6a6ad")), 1.6)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        cx, cy = self.width() - 18, self.height() / 2
        p.drawLine(QPointF(cx - 4, cy - 2), QPointF(cx, cy + 2))
        p.drawLine(QPointF(cx, cy + 2), QPointF(cx + 4, cy - 2))
        p.end()


class RuleRow(QFrame):
    """一条规则：关键词 + 所属分类 + 删除按钮（悬停显现描边）。"""

    removed = Signal(str, str)

    def __init__(self, keyword, category, tokens_fn, parent=None):
        super().__init__(parent)
        self.setObjectName("ruleRow")
        self.setFixedHeight(44)
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 0, 8, 0)
        h.setSpacing(10)
        kw = QLabel(keyword)
        kw.setObjectName("ruleKw")
        cat = QLabel(category)
        cat.setObjectName("ruleCat")
        h.addWidget(kw, 1)
        h.addWidget(cat)
        self.btn = QToolButton()
        self.btn.setObjectName("ruleDel")
        self.btn.setFixedSize(26, 26)
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.setIconSize(QSize(14, 14))
        self.btn.setToolTip("删除这条规则")
        self.btn.clicked.connect(lambda: self.removed.emit(keyword, category))
        h.addWidget(self.btn)
        self.set_tokens(tokens_fn)

    def set_tokens(self, tokens_fn):
        t = tokens_fn()
        self.btn.setIcon(line_icon("close", t["TEXT2"], 14))


class RulesEditor(QWidget):
    """关键词规则编辑器。

    顶部一行「关键词 + 分类 + 添加」，下方是已生效规则的列表；
    增删即时写盘并发出 changed，由调用方重判分类——不再需要保存按钮。
    """

    changed = Signal()

    def __init__(self, cfg: Config, parent=None, tokens_fn=None):
        super().__init__(parent)
        self.cfg = cfg
        self._tk = tokens_fn or (lambda: theme_tokens("暗色"))
        self._rules = list(cfg.rules())
        self.setAttribute(Qt.WA_TranslucentBackground)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)

        # ---- 添加条 ----
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.ed_keyword = QLineEdit()
        self.ed_keyword.setObjectName("setInput")
        self.ed_keyword.setPlaceholderText("关键词，例如 微信")
        self.ed_keyword.setFixedHeight(38)
        self.ed_keyword.returnPressed.connect(self._add)
        self.cb_category = FlatCombo(self._tk)
        self.cb_category.setFixedHeight(38)
        self.cb_category.setFixedWidth(132)
        self.cb_category.addItems(self._normal_categories())
        self.btn_add = QPushButton("添加")
        self.btn_add.setObjectName("btnPrimary")
        self.btn_add.setCursor(Qt.PointingHandCursor)
        self.btn_add.setFixedSize(78, 38)
        self.btn_add.clicked.connect(self._add)
        bar.addWidget(self.ed_keyword, 1)
        bar.addWidget(self.cb_category)
        bar.addWidget(self.btn_add)
        lay.addLayout(bar)

        # ---- 规则列表 ----
        self.scroll = QScrollArea()
        self.scroll.setObjectName("rulesScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setAttribute(Qt.WA_TranslucentBackground)
        self.scroll.viewport().setAutoFillBackground(False)
        self.host = QWidget()
        self.host.setAttribute(Qt.WA_TranslucentBackground)
        self.rows_lay = QVBoxLayout(self.host)
        self.rows_lay.setContentsMargins(0, 0, 4, 8)
        self.rows_lay.setSpacing(6)
        self.rows_lay.addStretch(1)
        self.scroll.setWidget(self.host)
        lay.addWidget(self.scroll, 1)

        self.lb_empty = QLabel("暂无规则")
        self.lb_empty.setObjectName("setRowHint")
        self.lb_empty.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.lb_empty)

        self._rebuild()

    # ---- 数据 ----
    def _normal_categories(self):
        return [c for c in self.cfg.categories()
                if c not in SPECIAL_CATEGORIES
                and c not in icons.HIDDEN_CATEGORIES]

    def _rebuild(self):
        while self.rows_lay.count() > 1:
            item = self.rows_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        for r in self._rules:
            row = RuleRow(r["keyword"], r["category"], self._tk)
            row.removed.connect(self._remove)
            self.rows_lay.insertWidget(self.rows_lay.count() - 1, row)
        self.lb_empty.setVisible(not self._rules)
        self.scroll.setVisible(bool(self._rules))

    def _commit(self):
        self.cfg.set_rules(self._rules)
        self._rebuild()
        self.changed.emit()

    def _add(self):
        kw = self.ed_keyword.text().strip()
        cat = self.cb_category.currentText().strip()
        if not kw or not cat:
            self.ed_keyword.setFocus()
            return
        if {"keyword": kw, "category": cat} in self._rules:
            self.ed_keyword.selectAll()
            return
        self._rules.append({"keyword": kw, "category": cat})
        self.ed_keyword.clear()
        self._commit()

    def _remove(self, keyword, category):
        self._rules = [r for r in self._rules
                       if not (r["keyword"] == keyword
                               and r["category"] == category)]
        self._commit()

    # ---- 对外 ----
    def collect(self):
        return list(self._rules)

    def apply(self):
        self._commit()

    def set_tokens(self, tokens_fn):
        self._tk = tokens_fn
        for i in range(self.rows_lay.count()):
            w = self.rows_lay.itemAt(i).widget()
            if isinstance(w, RuleRow):
                w.set_tokens(tokens_fn)

    def reload_categories(self):
        """分类增删后刷新下拉框选项（保持当前选中项不丢）。"""
        cur = self.cb_category.currentText()
        self.cb_category.blockSignals(True)
        self.cb_category.clear()
        self.cb_category.addItems(self._normal_categories())
        if cur and cur in self._normal_categories():
            self.cb_category.setCurrentText(cur)
        self.cb_category.blockSignals(False)


class HealthCheck(QCheckBox):
    """体检清单用的自绘勾选框：圆角方块 + 手绘对勾。

    原生指示器在深色主题下是系统白框，和整体视觉割裂；这里全部自绘，
    选中态用品牌色 + 白色对勾，未选中态跟随主题边框。
    """

    BOX = 18.0

    def __init__(self, text="", tokens=None, parent=None):
        super().__init__(text, parent)
        self._t = tokens or {}
        self._hover = False
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        # 显式保存字体：QSS 的 * 规则会覆盖 setFont，绘制时不能只信 self.font()
        self._font = ui_font(13, QFont.DemiBold if text else QFont.Normal)
        self.setFont(self._font)
        self.setFixedHeight(20)

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def sizeHint(self):
        fm = QFontMetrics(self._font)
        w = int(self.BOX) + (9 + fm.horizontalAdvance(self.text())
                             if self.text() else 0)
        return QSize(w, 20)

    def paintEvent(self, e):
        t = self._t
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        box = self.BOX
        x, y = 1.0, (self.height() - box) / 2.0
        if self.isChecked():
            p.setPen(Qt.NoPen)
            p.setBrush(qcolor(t.get("ACCENT", ACCENT)))
            p.drawRoundedRect(QRectF(x, y, box, box), 5, 5)
            pen = QPen(qcolor(t.get("ACCENT_TEXT", "#ffffff")), 2.0)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawPolyline([QPointF(x + 4.4, y + 9.2),
                            QPointF(x + 7.5, y + 12.1),
                            QPointF(x + 13.2, y + 5.9)])
        else:
            border = qcolor(t.get("TEXT2", "#888888")) if self._hover \
                else qcolor(t.get("BORDER", "#555555"))
            p.setPen(QPen(border, 1.3))
            p.setBrush(qcolor(t.get("SURFACE", "#222222")))
            p.drawRoundedRect(QRectF(x + 0.5, y + 0.5, box - 1, box - 1),
                              5, 5)
        if self.text():
            p.setFont(self._font)
            p.setPen(qcolor(t.get("TEXT", "#ffffff")))
            p.drawText(QRectF(box + 9, 0, self.width() - box - 9,
                              self.height()),
                       Qt.AlignVCenter | Qt.AlignLeft, self.text())
        p.end()


class HealthRow(QWidget):
    """体检清单里的一行：勾选框 + 图标 + 名称 + 原因。"""

    changed = Signal()

    def __init__(self, item, hint, icon, tokens=None, checked=False,
                 parent=None):
        super().__init__(parent)
        self.item = item
        self.setObjectName("healthRow")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(46)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 12, 0)
        lay.setSpacing(10)
        self.cb = HealthCheck("", tokens, self)
        self.cb.setChecked(bool(checked))
        self.cb.toggled.connect(lambda _=False: self.changed.emit())
        lay.addWidget(self.cb)
        pic = QLabel()
        pic.setFixedSize(26, 26)
        pic.setScaledContents(True)
        if icon is not None and not icon.isNull():
            pic.setPixmap(icon.pixmap(52, 52))
        lay.addWidget(pic)
        name = QLabel(item.name)
        name.setObjectName("healthName")
        name.setToolTip(item.path)
        lay.addWidget(name, 1)
        hint_label = QLabel(hint)
        hint_label.setObjectName("healthHint")
        lay.addWidget(hint_label)
        self.setCursor(Qt.PointingHandCursor)

    def set_checked(self, on):
        self.cb.setChecked(bool(on))

    def is_checked(self):
        return self.cb.isChecked()

    def mouseReleaseEvent(self, e):
        # 点行内空白/文字也能勾选；点在勾选框上时交给它自己处理
        if e.button() == Qt.LeftButton and \
                not self.cb.geometry().contains(e.position().toPoint()):
            self.cb.toggle()
        super().mouseReleaseEvent(e)


class HealthDialog(QDialog):
    """桌面体检：失效快捷方式 / 久未使用 / 同名重复，勾选后批量处理。"""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self._rows = []
        self.setWindowTitle("桌面体检")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self.setMinimumSize(680, 500)
        self.resize(780, 640)

        root = QFrame()
        root.setObjectName("dlgRoot")
        outer = QVBoxLayout(root)
        outer.setContentsMargins(1, 1, 1, 1)
        outer.setSpacing(0)

        bar = TitleBar(self)
        bar.setFixedHeight(58)
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(18, 0, 12, 0)
        bl.setSpacing(12)
        logo = QLabel()
        logo.setPixmap(icons.app_icon().pixmap(30, 30))
        logo.setFixedSize(30, 30)
        logo.setScaledContents(True)
        title = QLabel("桌面体检")
        title.setObjectName("dlgTitle")
        self.btn_close = QPushButton()
        self.btn_close.setObjectName("titleBtn")
        self.btn_close.setProperty("isClose", True)
        self.btn_close.setFixedSize(34, 34)
        self.btn_close.setIconSize(QSize(18, 18))
        self.btn_close.setToolTip("关闭")
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.clicked.connect(self.reject)
        bl.addWidget(logo)
        bl.addWidget(title)
        bl.addStretch(1)
        bl.addWidget(self.btn_close)
        outer.addWidget(bar)

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(18, 10, 18, 16)
        lay.setSpacing(10)
        self.summary = QLabel("")
        self.summary.setObjectName("healthSummary")
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("healthScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setAttribute(Qt.WA_TranslucentBackground)
        self.scroll.viewport().setAutoFillBackground(False)
        self.list_host = QWidget()
        self.list_host.setAttribute(Qt.WA_TranslucentBackground)
        self.list_lay = QVBoxLayout(self.list_host)
        self.list_lay.setContentsMargins(0, 0, 4, 0)
        self.list_lay.setSpacing(5)
        self.scroll.setWidget(self.list_host)
        lay.addWidget(self.scroll, 1)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.sel_label = QLabel("未选择项目")
        self.sel_label.setObjectName("healthSummary")
        foot.addWidget(self.sel_label)
        foot.addStretch(1)
        self.btn_rescan = QPushButton("重新检查")
        self.btn_rescan.setObjectName("btnCreate")
        self.btn_rescan.clicked.connect(self.reload)
        self.btn_assign = QPushButton("归入「待清理」")
        self.btn_assign.setObjectName("btnCreate")
        self.btn_assign.clicked.connect(self._on_assign)
        self.btn_delete = QPushButton("删除到回收站")
        self.btn_delete.setObjectName("btnPrimary")
        self.btn_delete.clicked.connect(self._on_delete)
        for b in (self.btn_rescan, self.btn_assign, self.btn_delete):
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(36)
            foot.addWidget(b)
        lay.addLayout(foot)
        outer.addWidget(body, 1)

        wrap = QVBoxLayout(self)
        wrap.setContentsMargins(0, 0, 0, 0)
        wrap.addWidget(root)

        self.reload()

    # ---------- 内容 ----------
    def _clear(self):
        self._rows = []
        while self.list_lay.count():
            item = self.list_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def reload(self):
        self._clear()
        report = self.win.build_health_report()
        invalid = report.get("invalid") or []
        unused = report.get("unused") or []
        dups = report.get("duplicates") or []
        total = len(invalid) + len(unused) + len(dups)
        if total:
            self.summary.setText(
                "发现 %d 个可整理的项目（失效 %d · 久未使用 %d · 重复 %d）。"
                "收藏（置顶）的项目不参与「久未使用」判定，文件夹不在检查范围内。"
                % (total, len(invalid), len(unused), len(dups)))
        else:
            self.summary.setText("桌面很干净，没有发现失效、久未使用或重复的项目。")

        if invalid:
            self._add_section(
                "失效的快捷方式（%d）" % len(invalid),
                [(it, "目标不存在") for it in invalid], True)
        if unused:
            self._add_section(
                "%d 天未使用（%d）" % (HEALTH_UNUSED_DAYS, len(unused)),
                [(it, "%d 天未使用" % days) for it, days in unused], False)
        if dups:
            self._add_section(
                "重复项（%d）" % len(dups),
                [(it, "另有 %d 个指向同一程序" % n) for it, n in dups], False)
        if not total:
            empty = QLabel("没有需要处理的项目")
            empty.setObjectName("healthEmpty")
            empty.setAlignment(Qt.AlignCenter)
            self.list_lay.addWidget(empty, 1)
        self.list_lay.addStretch(1)
        self._sync_footer()

    def _add_section(self, title, entries, checked):
        head = HealthCheck(title, self.win._tokens, self.list_host)
        self.list_lay.addSpacing(4)
        self.list_lay.addWidget(head)
        rows = []
        for it, hint in entries:
            icon = None
            try:
                icon = icons.icon_for_item(it, self.win.icon_cache)
            except Exception:
                icon = None
            row = HealthRow(it, hint, icon, tokens=self.win._tokens,
                            checked=checked, parent=self.list_host)
            row.changed.connect(self._sync_footer)
            self.list_lay.addWidget(row)
            rows.append(row)
            self._rows.append(row)
        head.setChecked(all(r.is_checked() for r in rows))
        head.toggled.connect(
            lambda on, rs=rows: [r.set_checked(on) for r in rs])

    def _checked_items(self):
        # 同一项目可能同时出现在「久未使用」和「重复项」里，按 key 去重
        out, seen = [], set()
        for r in self._rows:
            if r.is_checked() and r.item.key not in seen:
                seen.add(r.item.key)
                out.append(r.item)
        return out

    def _sync_footer(self):
        n = len(self._checked_items())
        self.sel_label.setText("已选 %d 项" % n if n else "未选择项目")
        for b in (self.btn_assign, self.btn_delete):
            b.setEnabled(n > 0)
        self.btn_delete.setText("删除到回收站（%d）" % n if n
                                else "删除到回收站")

    # ---------- 动作 ----------
    def _on_assign(self):
        items = self._checked_items()
        if not items:
            return
        self.win._assign_many(items, "待清理")
        self.accept()

    def _on_delete(self):
        items = self._checked_items()
        if not items:
            return
        if self.win._delete_items(items):
            self.accept()

    # ---------- 窗口 ----------
    def showEvent(self, e):
        parent = self.parent()
        c = parent._tokens["TEXT2"] if parent \
            and hasattr(parent, "_tokens") else "#aaaaaa"
        self.btn_close.setIcon(line_icon("close", c))
        self.setWindowOpacity(0.0)
        animate_value(self, 0.0, 1.0, 160, self.setWindowOpacity)
        super().showEvent(e)

    def nativeEvent(self, eventType, message):
        if eventType == "windows_generic_MSG":
            hit = nc_hit_test(self, message)
            if hit is not None:
                return True, hit
        return super().nativeEvent(eventType, message)


class RulesDialog(QDialog):
    """独立的关键词规则窗口（内容复用 RulesEditor，改动即时生效）。"""

    def __init__(self, cfg: Config, parent=None, on_saved=None):
        super().__init__(parent)
        self.cfg = cfg
        self.on_saved = on_saved
        self.setWindowTitle("分类规则设置")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self.setMinimumSize(560, 440)
        self.resize(620, 520)

        root = QFrame()
        root.setObjectName("dlgRoot")
        outer = QVBoxLayout(root)
        outer.setContentsMargins(1, 1, 1, 1)
        outer.setSpacing(0)

        bar = TitleBar(self)
        bar.setFixedHeight(58)
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(18, 0, 12, 0)
        bl.setSpacing(12)
        logo = QLabel()
        logo.setPixmap(icons.app_icon().pixmap(30, 30))
        logo.setFixedSize(30, 30)
        logo.setScaledContents(True)
        t = QLabel("分类规则")
        t.setObjectName("dlgTitle")
        self.btn_close = QPushButton()
        self.btn_close.setObjectName("titleBtn")
        self.btn_close.setProperty("isClose", True)
        self.btn_close.setFixedSize(34, 34)
        self.btn_close.setIconSize(QSize(18, 18))
        self.btn_close.setToolTip("关闭")
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.clicked.connect(self.accept)
        bl.addWidget(logo)
        bl.addWidget(t)
        bl.addStretch(1)
        bl.addWidget(self.btn_close)
        outer.addWidget(bar)

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(18, 8, 18, 16)
        lay.setSpacing(12)
        parent_tokens = (lambda: parent._tokens) if parent \
            and hasattr(parent, "_tokens") else None
        self.editor = RulesEditor(cfg, self, tokens_fn=parent_tokens)
        self.editor.changed.connect(lambda: self.on_saved and self.on_saved())
        lay.addWidget(self.editor, 1)
        outer.addWidget(body)

        wrap = QVBoxLayout(self)
        wrap.setContentsMargins(0, 0, 0, 0)
        wrap.addWidget(root)

    def showEvent(self, e):
        parent = self.parent()
        c = parent._tokens["TEXT2"] if parent \
            and hasattr(parent, "_tokens") else "#aaaaaa"
        self.btn_close.setIcon(line_icon("close", c))
        self.setWindowOpacity(0.0)
        animate_value(self, 0.0, 1.0, 160, self.setWindowOpacity)
        super().showEvent(e)

    def nativeEvent(self, eventType, message):
        if eventType == "windows_generic_MSG":
            hit = nc_hit_test(self, message)
            if hit is not None:
                return True, hit
        return super().nativeEvent(eventType, message)


class SettingNavRow(QWidget):
    """设置对话框左侧二级菜单行（自绘，与侧栏导航同一视觉语言）。"""

    clicked = Signal(str)

    ROW_H = 38

    def __init__(self, name, label, kind, tokens_fn, parent=None):
        super().__init__(parent)
        self.name = name
        self.label = label
        self._kind = kind
        self._tk = tokens_fn
        self._hover = 0.0
        self._active = False
        self._anim = None
        self.setFixedHeight(self.ROW_H)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setToolTip(label)

    def set_active(self, on):
        on = bool(on)
        if on != self._active:
            self._active = on
            self.update()

    def _animate_hover(self, target):
        stop_anim(self._anim)
        self._anim = animate_value(self, self._hover, target, 120,
                                   self._set_hover)

    def _set_hover(self, v):
        self._hover = v
        self.update()

    def enterEvent(self, e):
        self._animate_hover(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._animate_hover(0.0)
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit(self.name)
        super().mousePressEvent(e)

    def paintEvent(self, e):
        t = self._tk()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 1, -0.5, -1)
        if self._active:
            p.setPen(Qt.NoPen)
            p.setBrush(qcolor(t["NAV_SEL"]))
            p.drawRoundedRect(r, 9, 9)
        elif self._hover > 0.01:
            c = qcolor(t["ROW_HOVER"])
            c.setAlphaF(c.alphaF() * self._hover)
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(r, 9, 9)
        color = t["TEXT"] if self._active else t["NAV_TEXT"]
        line_icon(self._kind, color, 18).paint(
            p, QRect(13, (self.height() - 18) // 2, 18, 18))
        p.setFont(ui_font(13.5, QFont.DemiBold if self._active
                          else QFont.Normal))
        p.setPen(qcolor(color))
        p.drawText(QRectF(43, 0, self.width() - 51, self.height()),
                   Qt.AlignLeft | Qt.AlignVCenter, self.label)
        p.end()


class ThemeSwatch(QWidget):
    """主题色卡：用目标主题的真实配色渲染缩略图，点击立即切换。"""

    clicked = Signal(str)

    def __init__(self, name, tokens_fn, parent=None):
        super().__init__(parent)
        self.name = name
        self._tk = tokens_fn
        self._selected = False
        self._hover = 0.0
        self._anim = None
        # 96×78：六个一行放进设置页 640px 的卡片内宽（6×96 + 5×10 = 626）
        self.setFixedSize(96, 78)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setToolTip("切换到「%s」主题" % name)

    def set_selected(self, on):
        on = bool(on)
        if on != self._selected:
            self._selected = on
            self.update()

    def _animate_hover(self, target):
        stop_anim(self._anim)
        self._anim = animate_value(self, self._hover, target, 120,
                                   self._set_hover)

    def _set_hover(self, v):
        self._hover = v
        self.update()

    def enterEvent(self, e):
        self._animate_hover(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._animate_hover(0.0)
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit(self.name)
        super().mousePressEvent(e)

    def paintEvent(self, e):
        th = THEMES.get(self.name, THEMES["暗色"])
        t = self._tk()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        p.setBrush(qcolor(th["BG"]))
        if self._selected:
            p.setPen(QPen(qcolor(t["ACCENT"]), 2))
        else:
            p.setPen(QPen(qcolor(t["BORDER"]), 1))
        p.drawRoundedRect(r, 11, 11)

        # 缩略示意：侧栏条 + 两张卡片 + 强调色圆点（按卡片宽度均分，6 张一行也不挤）
        p.setPen(Qt.NoPen)
        pad, gap = 10.0, 5.0
        bw = (r.width() - pad * 2 - gap * 2) / 3.0
        top = r.top() + 12
        p.setBrush(qcolor(th["SURFACE"]))
        p.drawRoundedRect(QRectF(r.left() + pad, top, bw, 40), 6, 6)
        x2 = r.left() + pad + bw + gap
        p.setBrush(qcolor(th["SURFACE2"]))
        p.drawRoundedRect(QRectF(x2, top, bw, 26), 6, 6)
        p.drawRoundedRect(QRectF(x2 + bw + gap, top, bw, 26), 6, 6)
        p.setBrush(qcolor(th["ACCENT"]))
        p.drawEllipse(QPointF(x2 + bw / 2.0, top + 40), 5.5, 5.5)

        p.setFont(ui_font(12.5, QFont.DemiBold if self._selected
                          else QFont.Normal))
        p.setPen(qcolor(th["TEXT"]))
        p.drawText(QRectF(r.left() + pad, r.bottom() - 22,
                          r.width() - pad * 2, 18),
                   Qt.AlignLeft | Qt.AlignVCenter, self.name)
        p.end()


class SettingsDialog(QDialog):
    """设置窗口：左侧二级菜单（通用 / 外观 / 性能 / 分类规则）+ 右侧设置页。

    原则：只留控件与当前状态，不写说明性长文本；所有改动即时生效并落盘。
    """

    PAGES = (
        ("general", "通用", "settings"),
        ("appearance", "外观", "theme"),
        ("perf", "性能", "perf"),
        ("rules", "分类规则", "rules"),
    )

    def __init__(self, window, cfg: Config):
        super().__init__(window)
        self.win = window
        self.cfg = cfg
        self._rows = {}
        self.setWindowTitle("设置")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self.setMinimumSize(860, 552)
        self.resize(920, 592)

        root = QFrame()
        root.setObjectName("setRoot")
        wrap = QVBoxLayout(self)
        wrap.setContentsMargins(0, 0, 0, 0)
        wrap.addWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(1, 1, 1, 1)
        outer.setSpacing(0)

        # ---- 标题栏 ----
        bar = TitleBar(self)
        bar.setFixedHeight(58)
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(18, 0, 12, 0)
        bl.setSpacing(12)
        logo = QLabel()
        logo.setPixmap(icons.app_icon().pixmap(30, 30))
        logo.setFixedSize(30, 30)
        logo.setScaledContents(True)
        title = QLabel("设置")
        title.setObjectName("dlgTitle")
        self.btn_close = QPushButton()
        self.btn_close.setObjectName("titleBtn")
        self.btn_close.setProperty("isClose", True)
        self.btn_close.setFixedSize(34, 34)
        self.btn_close.setIconSize(QSize(18, 18))
        self.btn_close.setToolTip("关闭")
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.clicked.connect(self.accept)
        bl.addWidget(logo)
        bl.addWidget(title)
        bl.addStretch(1)
        bl.addWidget(self.btn_close)
        outer.addWidget(bar)

        # ---- 主体：二级菜单 + 设置页 ----
        body = QWidget()
        body.setAttribute(Qt.WA_TranslucentBackground)
        hl = QHBoxLayout(body)
        hl.setContentsMargins(16, 4, 16, 16)
        hl.setSpacing(14)

        nav = QFrame()
        nav.setObjectName("setNav")
        nav.setFixedWidth(178)
        nl = QVBoxLayout(nav)
        nl.setContentsMargins(10, 12, 10, 12)
        nl.setSpacing(3)
        cap = QLabel("设置")
        cap.setObjectName("setNavTitle")
        nl.addWidget(cap)
        nl.addSpacing(6)
        self._tokens_fn = lambda: self.win._tokens
        for key, label, kind in self.PAGES:
            row = SettingNavRow(key, label, kind, self._tokens_fn)
            row.clicked.connect(self._switch)
            nl.addWidget(row)
            self._rows[key] = row
        nl.addStretch(1)
        hl.addWidget(nav)

        self.stack = QStackedWidget()
        for page in (self._page_general(), self._page_appearance(),
                     self._page_perf(), self._page_rules()):
            # 锁定页面最小高度 = 内容完整高度：视口不足时滚动而非压缩
            # （否则 QScrollArea 按 minimumSizeHint 复用空间，色卡仍被裁）
            page.setMinimumHeight(page.sizeHint().height())
            self.stack.addWidget(page)
        # 右侧页面包进滚动容器：内容超过窗口高度时滚动而非压缩裁切
        # （外观页加「弹出按钮位置」后，主题色卡底部曾被裁掉）
        page_scroll = QScrollArea()
        page_scroll.setObjectName("rulesScroll")   # 复用透明滚动容器样式
        page_scroll.setWidgetResizable(True)
        page_scroll.setFrameShape(QFrame.NoFrame)
        page_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        page_scroll.setAttribute(Qt.WA_TranslucentBackground)
        page_scroll.viewport().setAutoFillBackground(False)
        page_scroll.setWidget(self.stack)
        hl.addWidget(page_scroll, 1)
        outer.addWidget(body)

        # 滑块拖动时的重排防抖（连续拖动只在停顿后真正重排）
        self._size_timer = QTimer(self)
        self._size_timer.setSingleShot(True)
        self._size_timer.setInterval(70)
        self._size_timer.timeout.connect(self._commit_icon_size)
        self._gap_timer = QTimer(self)
        self._gap_timer.setSingleShot(True)
        self._gap_timer.setInterval(70)
        self._gap_timer.timeout.connect(self._commit_row_gap)
        self._col_timer = QTimer(self)
        self._col_timer.setSingleShot(True)
        self._col_timer.setInterval(70)
        self._col_timer.timeout.connect(self._commit_col_gap)

        self._switch("general")
        self.refresh()

    # ---------------- 页面骨架 ----------------
    def _page(self, title):
        page = QWidget()
        page.setAttribute(Qt.WA_TranslucentBackground)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(10)
        t = QLabel(title)
        t.setObjectName("setPageTitle")
        lay.addWidget(t)
        lay.addSpacing(2)
        return page, lay

    def _card(self, lay):
        card = QFrame()
        card.setObjectName("setCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(16, 14, 16, 14)
        cl.setSpacing(10)
        lay.addWidget(card)
        return cl

    def _label(self, cl, title):
        t = QLabel(title)
        t.setObjectName("setRowTitle")
        cl.addWidget(t)

    def _switch_row(self, cl, title, checked, on_toggle):
        w = QWidget()
        w.setAttribute(Qt.WA_TranslucentBackground)
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(14)
        t = QLabel(title)
        t.setObjectName("setRowTitle")
        h.addWidget(t, 1)
        sw = ToggleSwitch(self._tokens_fn)
        sw.setChecked(bool(checked))
        sw.toggled.connect(on_toggle)
        h.addWidget(sw, 0, Qt.AlignVCenter)
        cl.addWidget(w)
        return sw

    def _input_row(self, cl, title, value, on_commit):
        w = QWidget()
        w.setAttribute(Qt.WA_TranslucentBackground)
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(12)
        t = QLabel(title)
        t.setObjectName("setRowTitle")
        le = QLineEdit(value)
        le.setObjectName("setInput")
        le.setFixedSize(190, 36)
        le.editingFinished.connect(lambda: on_commit(le.text()))
        h.addWidget(t)
        h.addStretch(1)
        h.addWidget(le)
        cl.addWidget(w)
        return le

    def _slider_row(self, cl, title, lo, hi, value, step, on_change):
        head = QHBoxLayout()
        head.setSpacing(10)
        t = QLabel(title)
        t.setObjectName("setRowTitle")
        lb = QLabel("%d px" % value)
        lb.setObjectName("setValue")
        lb.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lb.setFixedWidth(62)
        head.addWidget(t)
        head.addStretch(1)
        head.addWidget(lb)
        cl.addLayout(head)
        sl = QSlider(Qt.Horizontal)
        sl.setRange(lo, hi)
        sl.setSingleStep(step)
        sl.setPageStep(step * 2)
        sl.setValue(value)
        sl.valueChanged.connect(on_change)
        cl.addWidget(sl)
        return sl, lb

    # ---------------- 通用 ----------------
    def _page_general(self):
        page, lay = self._page("通用")

        # ---- 版本与更新 ----
        cl0 = self._card(lay)
        self._label(cl0, "版本")
        self.lb_version = QLabel("")
        self.lb_version.setObjectName("setStatus")
        self.lb_version.setWordWrap(True)
        cl0.addWidget(self.lb_version)

        row = QWidget()
        row.setAttribute(Qt.WA_TranslucentBackground)
        rh = QHBoxLayout(row)
        rh.setContentsMargins(0, 0, 0, 0)
        rh.setSpacing(12)
        self.btn_check_update = QPushButton("检查更新")
        self.btn_check_update.setObjectName("btnCreate")
        self.btn_check_update.setCursor(Qt.PointingHandCursor)
        self.btn_check_update.setFixedHeight(34)
        self.btn_check_update.setToolTip(
            "读取 GitHub 仓库的最新 Release / 标签 / 提交")
        self.btn_check_update.clicked.connect(self._check_update_now)
        rh.addWidget(self.btn_check_update)
        rh.addStretch(1)
        t_auto = QLabel("启动时自动检查更新")
        t_auto.setObjectName("setRowTitle")
        rh.addWidget(t_auto)
        self.sw_auto_update = ToggleSwitch(self._tokens_fn)
        self.sw_auto_update.setChecked(
            bool(self.cfg.data.get("auto_update", True)))
        self.sw_auto_update.toggled.connect(self._toggle_auto_update)
        rh.addWidget(self.sw_auto_update, 0, Qt.AlignVCenter)
        cl0.addWidget(row)

        cl = self._card(lay)
        self.sw_autostart = self._switch_row(
            cl, "开机自启动", autostart.is_enabled(), self._toggle_autostart)

        cl2 = self._card(lay)
        self.sw_wake = self._switch_row(
            cl2, "语音唤醒", self.cfg.wake_enabled(), self._toggle_wake)
        self.le_wake = self._input_row(
            cl2, "唤醒词", self.cfg.wake_word(), self._commit_wake_word)
        self.le_wake.setEnabled(self.cfg.wake_enabled())
        lay.addStretch(1)
        return page

    def _check_update_now(self):
        """设置页里的立即检查：关闭设置再查，避免两个对话框叠在一起。"""
        self.accept()
        self.win._check_updates(manual=True)

    def _toggle_auto_update(self, checked):
        self.cfg.data["auto_update"] = bool(checked)
        self.cfg.save()
        self.win.toast.show_message(
            "启动时自动检查更新已%s" % ("开启" if checked else "关闭"), 1800)

    def _refresh_version(self):
        if not hasattr(self, "lb_version"):
            return
        text = "当前版本 %s" % version.version_text()
        try:
            ts = int(self.cfg.data.get("last_update_check") or 0)
        except (TypeError, ValueError):
            ts = 0
        if ts:
            text += "　·　上次检查 %s" % time.strftime(
                "%Y-%m-%d %H:%M", time.localtime(ts))
        else:
            text += "　·　尚未检查更新"
        self.lb_version.setText(text)

    def _toggle_autostart(self, checked):
        if not self.win._toggle_autostart(checked):
            self.sw_autostart.blockSignals(True)
            self.sw_autostart.setChecked(not checked)
            self.sw_autostart.blockSignals(False)

    def _toggle_wake(self, checked):
        if not self.win._set_wake_enabled(checked):
            self.sw_wake.blockSignals(True)
            self.sw_wake.setChecked(False)
            self.sw_wake.blockSignals(False)
        self.le_wake.setEnabled(self.cfg.wake_enabled())

    def _commit_wake_word(self, text):
        word = self.win._set_wake_word(text)
        if word != text:
            self.le_wake.setText(word)
        self.win.toast.show_message("唤醒词：%s" % word, 1800)

    # ---------------- 外观 ----------------
    def _page_appearance(self):
        page, lay = self._page("外观")
        cl = self._card(lay)
        self._label(cl, "主题")
        row = QHBoxLayout()
        row.setSpacing(10)
        self._swatches = {}
        for name in THEMES:
            sw = ThemeSwatch(name, self._tokens_fn)
            sw.clicked.connect(self._pick_theme)
            row.addWidget(sw)
            self._swatches[name] = sw
        row.addStretch(1)
        cl.addLayout(row)

        # 屏幕边缘弹出按钮的停靠边（右/左/上/下）
        cl_t = self._card(lay)
        row_t = QWidget()
        row_t.setAttribute(Qt.WA_TranslucentBackground)
        h_t = QHBoxLayout(row_t)
        h_t.setContentsMargins(0, 0, 0, 0)
        h_t.setSpacing(12)
        t_t = QLabel("弹出按钮位置")
        t_t.setObjectName("setRowTitle")
        h_t.addWidget(t_t)
        h_t.addStretch(1)
        self.cb_trigger = FlatCombo(self._tokens_fn)
        self.cb_trigger.setFixedHeight(36)
        self.cb_trigger.setFixedWidth(132)
        self.cb_trigger.addItems(
            [TRIGGER_EDGES[e] for e in ("right", "left", "top", "bottom")])
        self.cb_trigger.setCurrentIndex(
            list(TRIGGER_EDGES).index(self.win.cfg.trigger_edge()))
        self.cb_trigger.currentIndexChanged.connect(self._on_trigger_edge)
        h_t.addWidget(self.cb_trigger)
        cl_t.addWidget(row_t)

        cl2 = self._card(lay)
        self.sl_icon, self.lb_icon_size = self._slider_row(
            cl2, "图标大小", ICON_SIZE_MIN, ICON_SIZE_MAX,
            self.cfg.icon_size(), 4, self._on_icon_slider)

        cl3 = self._card(lay)
        self.sl_gap, self.lb_gap = self._slider_row(
            cl3, "行间距", ROW_GAP_MIN, ROW_GAP_MAX,
            self.cfg.row_gap(), 2, self._on_gap_slider)

        cl4 = self._card(lay)
        self.sl_col, self.lb_col_gap = self._slider_row(
            cl4, "左右间距", COL_GAP_MIN, COL_GAP_MAX,
            self.cfg.col_gap(), 2, self._on_col_slider)
        lay.addStretch(1)
        return page

    def _on_icon_slider(self, v):
        self.lb_icon_size.setText("%d px" % v)
        self._size_timer.start()

    def _commit_icon_size(self):
        self.win._apply_icon_size(self.sl_icon.value(), persist=True)

    def _on_gap_slider(self, v):
        self.lb_gap.setText("%d px" % v)
        self._gap_timer.start()

    def _commit_row_gap(self):
        self.win._apply_row_gap(self.sl_gap.value(), persist=True)

    def _on_col_slider(self, v):
        self.lb_col_gap.setText("%d px" % v)
        self._col_timer.start()

    def _commit_col_gap(self):
        self.win._apply_col_gap(self.sl_col.value(), persist=True)

    def _pick_theme(self, name):
        self.win._set_theme(name)
        self.refresh()

    def _on_trigger_edge(self, idx):
        """弹出按钮换边：落盘 + 触发器立即移位。"""
        edge = self.win.cfg.set_trigger_edge(list(TRIGGER_EDGES)[idx])
        self.win.trigger.set_edge(edge)
        self.win.toast.show_message(
            "弹出按钮已移到屏幕%s" % TRIGGER_EDGES[edge])

    # ---------------- 性能 ----------------
    def _page_perf(self):
        page, lay = self._page("性能")
        cl = self._card(lay)
        self.sw_gpu = self._switch_row(
            cl, "GPU 渲染加速", self.cfg.gpu_accel(), self._toggle_gpu)
        self.lb_gpu_state = QLabel("")
        self.lb_gpu_state.setObjectName("setStatus")
        self.lb_gpu_state.setWordWrap(True)
        cl.addWidget(self.lb_gpu_state)

        cl2 = self._card(lay)
        self.sw_pause = self._switch_row(
            cl2, "游戏 / 全屏视频时暂停边缘按钮",
            self.cfg.pause_in_game(), self._toggle_pause_in_game)
        self.lb_pause_state = QLabel(
            "命中后箭头隐藏、轮询暂停；普通全屏仍可使用")
        self.lb_pause_state.setObjectName("setStatus")
        self.lb_pause_state.setWordWrap(True)
        cl2.addWidget(self.lb_pause_state)
        lay.addStretch(1)
        return page

    def _toggle_gpu(self, checked):
        self.win._set_gpu(checked)
        self._refresh_perf()

    def _toggle_pause_in_game(self, checked):
        self.win._set_pause_in_game(checked)
        self._refresh_pause()

    def _refresh_pause(self):
        if not hasattr(self, "lb_pause_state"):
            return
        self.lb_pause_state.setText(
            "命中后箭头隐藏、轮询暂停；普通全屏仍可使用"
            if self.cfg.pause_in_game()
            else "已关闭：任何全屏下都保留边缘按钮")

    def _refresh_perf(self):
        info = render.gpu_info()
        if info["available"]:
            state = "已启用" if self.cfg.gpu_accel() else "已关闭"
            self.lb_gpu_state.setText("%s · %s" % (info["renderer"], state))
            obj = "setStatusOn" if self.cfg.gpu_accel() else "setStatus"
        else:
            self.lb_gpu_state.setText("未检测到 OpenGL，动画回退软件光栅")
            obj = "setStatus"
        if self.lb_gpu_state.objectName() != obj:
            self.lb_gpu_state.setObjectName(obj)
            self.lb_gpu_state.style().unpolish(self.lb_gpu_state)
            self.lb_gpu_state.style().polish(self.lb_gpu_state)

    # ---------------- 分类规则 ----------------
    def _page_rules(self):
        page, lay = self._page("分类规则")
        # 新建分类：原本在顶栏的 Create 按钮，统一收进设置
        cl = self._card(lay)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        t = QLabel("分类")
        t.setObjectName("setRowTitle")
        self.btn_new_cat = QPushButton("新建分类")
        self.btn_new_cat.setObjectName("btnCreate")
        self.btn_new_cat.setIcon(line_icon("plus", self.win._tokens["TEXT"], 14))
        self.btn_new_cat.setIconSize(QSize(14, 14))
        self.btn_new_cat.setCursor(Qt.PointingHandCursor)
        self.btn_new_cat.setFixedHeight(34)
        self.btn_new_cat.setToolTip("新建一个自定义分类")
        self.btn_new_cat.clicked.connect(self._new_category)
        row.addWidget(t)
        row.addStretch(1)
        row.addWidget(self.btn_new_cat)
        cl.addLayout(row)

        self.rules_editor = RulesEditor(self.cfg, self,
                                        tokens_fn=self._tokens_fn)
        self.rules_editor.changed.connect(self._on_rules_changed)
        lay.addWidget(self.rules_editor, 1)
        return page

    def _new_category(self):
        if self.win._new_category(self):
            self.rules_editor.reload_categories()
            self.update()

    def _on_rules_changed(self):
        self.win._on_rules_saved()

    # ---------------- 通用 ----------------
    def _switch(self, key):
        for k, row in self._rows.items():
            row.set_active(k == key)
        for i, (k, _label, _kind) in enumerate(self.PAGES):
            if k == key:
                self.stack.setCurrentIndex(i)
                break

    def refresh(self):
        """与配置/系统状态同步（打开时、以及主题切换后调用）。"""
        if hasattr(self, "sw_autostart"):
            self.sw_autostart.blockSignals(True)
            self.sw_autostart.setChecked(autostart.is_enabled())
            self.sw_autostart.blockSignals(False)
        if hasattr(self, "sw_wake"):
            self.sw_wake.blockSignals(True)
            self.sw_wake.setChecked(self.cfg.wake_enabled())
            self.sw_wake.blockSignals(False)
            self.le_wake.blockSignals(True)
            self.le_wake.setText(self.cfg.wake_word())
            self.le_wake.blockSignals(False)
            self.le_wake.setEnabled(self.cfg.wake_enabled())
        if hasattr(self, "sw_gpu"):
            self.sw_gpu.blockSignals(True)
            self.sw_gpu.setChecked(self.cfg.gpu_accel())
            self.sw_gpu.blockSignals(False)
            self._refresh_perf()
        if hasattr(self, "sw_pause"):
            self.sw_pause.blockSignals(True)
            self.sw_pause.setChecked(self.cfg.pause_in_game())
            self.sw_pause.blockSignals(False)
            self._refresh_pause()
        if hasattr(self, "sl_icon"):
            self.sl_icon.blockSignals(True)
            self.sl_icon.setValue(self.cfg.icon_size())
            self.sl_icon.blockSignals(False)
            self.lb_icon_size.setText("%d px" % self.cfg.icon_size())
        if hasattr(self, "sl_gap"):
            self.sl_gap.blockSignals(True)
            self.sl_gap.setValue(self.cfg.row_gap())
            self.sl_gap.blockSignals(False)
            self.lb_gap.setText("%d px" % self.cfg.row_gap())
        if hasattr(self, "sl_col"):
            self.sl_col.blockSignals(True)
            self.sl_col.setValue(self.cfg.col_gap())
            self.sl_col.blockSignals(False)
            self.lb_col_gap.setText("%d px" % self.cfg.col_gap())
        if hasattr(self, "btn_new_cat"):
            self.btn_new_cat.setIcon(
                line_icon("plus", self.win._tokens["TEXT"], 14))
        if hasattr(self, "btn_check_update"):
            self.btn_check_update.setIcon(
                line_icon("refresh", self.win._tokens["TEXT"], 14))
            self.btn_check_update.setIconSize(QSize(14, 14))
            self.sw_auto_update.blockSignals(True)
            self.sw_auto_update.setChecked(
                bool(self.cfg.data.get("auto_update", True)))
            self.sw_auto_update.blockSignals(False)
        self._refresh_version()
        for name, sw in getattr(self, "_swatches", {}).items():
            sw.set_selected(name == self.win._theme_name)
            sw.update()          # 主题切换后按新 token 重绘描边
        if hasattr(self, "cb_trigger"):
            self.cb_trigger.blockSignals(True)
            self.cb_trigger.setCurrentIndex(
                list(TRIGGER_EDGES).index(self.win.cfg.trigger_edge()))
            self.cb_trigger.blockSignals(False)
        if hasattr(self, "rules_editor"):
            self.rules_editor.set_tokens(self._tokens_fn)
        for row in self._rows.values():
            row.update()
        self.update()

    def showEvent(self, e):
        t = self.win._tokens
        self.btn_close.setIcon(line_icon("close", t["TEXT2"]))
        self.setWindowOpacity(0.0)
        animate_value(self, 0.0, 1.0, 160, self.setWindowOpacity)
        super().showEvent(e)

    def nativeEvent(self, eventType, message):
        if eventType == "windows_generic_MSG":
            hit = nc_hit_test(self, message)
            if hit is not None:
                return True, hit
        return super().nativeEvent(eventType, message)

def disable_menu_fade():
    """关闭 Qt 自带的菜单淡入效果（windowOpacity 动画）。

    Qt 的 windows11 样式默认开启 UI_FadeMenu：每次 popup 都会给菜单挂一个
    windowOpacity 动画。菜单是「无边框 + 半透明」的分层窗口，叠加透明度
    动画后 Windows 退回常量 alpha 合成、丢失逐像素透明 → 四个圆角在淡入
    过程中发黑、子菜单偶发卡在半透明。圆角容器改为瞬时显示，故整体关闭。"""
    try:
        if QApplication.instance() is not None:
            QApplication.setEffectEnabled(Qt.UI_FadeMenu, False)
    except Exception:
        pass


class _UpdateWorker(QThread):
    """后台查 GitHub：连不上时最多等十几秒，不能卡在主线程里。"""

    done = Signal(object, str)      # (UpdateInfo | None, 错误文案)

    def run(self):
        try:
            info = updater.check()
        except Exception as e:
            self.done.emit(None, str(e) or e.__class__.__name__)
            return
        self.done.emit(info, "")


class _DownloadWorker(QThread):
    """后台下载更新包（几十~上百 MB，必须离开主线程）。"""

    progress = Signal(int, int)
    finished_ok = Signal(str)
    failed = Signal(str)

    def __init__(self, url, dest):
        super().__init__()
        self._url = url
        self._dest = dest

    def run(self):
        try:
            updater.download(
                self._url, self._dest,
                progress=lambda d, t: self.progress.emit(int(d), int(t)))
        except Exception as e:
            self.failed.emit(str(e) or e.__class__.__name__)
            return
        self.finished_ok.emit(self._dest)


class UpdateDialog(QDialog):
    """软件更新提示：版本对比 + 更新说明 + 前往下载 / 自动更新。"""

    def __init__(self, window, info):
        super().__init__(window)
        self.win = window
        self.info = info
        self.setWindowTitle("软件更新")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(False)
        self.setMinimumSize(580, 470)
        self.resize(620, 540)

        root = QFrame()
        root.setObjectName("dlgRoot")
        outer = QVBoxLayout(root)
        outer.setContentsMargins(1, 1, 1, 1)
        outer.setSpacing(0)

        # ---- 标题栏 ----
        bar = TitleBar(self)
        bar.setFixedHeight(58)
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(18, 0, 12, 0)
        bl.setSpacing(12)
        logo = QLabel()
        logo.setPixmap(icons.app_icon().pixmap(30, 30))
        logo.setFixedSize(30, 30)
        logo.setScaledContents(True)
        t = QLabel("软件更新")
        t.setObjectName("dlgTitle")
        self.btn_close = QPushButton()
        self.btn_close.setObjectName("titleBtn")
        self.btn_close.setProperty("isClose", True)
        self.btn_close.setFixedSize(34, 34)
        self.btn_close.setIconSize(QSize(18, 18))
        self.btn_close.setToolTip("关闭")
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.clicked.connect(self.close)
        bl.addWidget(logo)
        bl.addWidget(t)
        bl.addStretch(1)
        bl.addWidget(self.btn_close)
        outer.addWidget(bar)

        # ---- 正文 ----
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(22, 6, 22, 18)
        lay.setSpacing(12)

        self.lb_title = QLabel("发现新版本 %s" % info.version)
        self.lb_title.setObjectName("setPageTitle")
        lay.addWidget(self.lb_title)

        meta = "当前版本 %s" % version.version_text()
        if info.date:
            meta += "　·　发布 %s" % info.date
        if info.source == "commit":
            meta += "　·　开发分支"
        self.lb_meta = QLabel(meta)
        self.lb_meta.setObjectName("setStatus")
        lay.addWidget(self.lb_meta)

        card = QFrame()
        card.setObjectName("setCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(16, 14, 16, 14)
        cl.setSpacing(8)
        cap = QLabel("更新内容")
        cap.setObjectName("setRowTitle")
        cl.addWidget(cap)

        self.lb_notes = QLabel(self._clean_notes(info.notes))
        self.lb_notes.setObjectName("setStatus")
        self.lb_notes.setTextFormat(Qt.PlainText)   # Release 正文按纯文本显示
        self.lb_notes.setWordWrap(True)
        self.lb_notes.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.lb_notes.setTextInteractionFlags(Qt.TextSelectableByMouse)
        scroll = QScrollArea()
        scroll.setObjectName("rulesScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setAttribute(Qt.WA_TranslucentBackground)
        scroll.viewport().setAutoFillBackground(False)
        scroll.setMinimumHeight(150)
        scroll.setWidget(self.lb_notes)
        cl.addWidget(scroll, 1)
        lay.addWidget(card, 1)

        self.lb_status = QLabel("")
        self.lb_status.setObjectName("setStatus")
        self.lb_status.setWordWrap(True)
        lay.addWidget(self.lb_status)

        # ---- 按钮 ----
        row = QHBoxLayout()
        row.setSpacing(10)
        self.btn_install = QPushButton("自动更新并重启")
        self.btn_install.setObjectName("btnPrimary")
        self.btn_install.setCursor(Qt.PointingHandCursor)
        self.btn_install.setFixedHeight(36)
        self.btn_install.setToolTip("下载更新包，退出后自动替换并重新启动")
        self.btn_install.clicked.connect(
            lambda: self.win._install_update(self.info))
        self.btn_download = QPushButton("前往下载")
        self.btn_download.setObjectName("btnCreate")
        self.btn_download.setCursor(Qt.PointingHandCursor)
        self.btn_download.setFixedHeight(36)
        self.btn_download.clicked.connect(
            lambda: self.win._open_update_page(self.info))
        self.btn_later = QPushButton("稍后提醒")
        self.btn_later.setCursor(Qt.PointingHandCursor)
        self.btn_later.setFixedHeight(36)
        self.btn_later.clicked.connect(self._later)
        can_auto = self.win._can_auto_install(info)
        self.btn_install.setVisible(can_auto)
        if not can_auto:
            self.btn_download.setObjectName("btnPrimary")
            self.btn_download.style().unpolish(self.btn_download)
            self.btn_download.style().polish(self.btn_download)
        row.addWidget(self.btn_install)
        row.addStretch(1)
        row.addWidget(self.btn_later)
        row.addWidget(self.btn_download)
        lay.addLayout(row)
        outer.addWidget(body, 1)   # body 必须挂进 root，否则子控件会被析构

        wrap = QVBoxLayout(self)
        wrap.setContentsMargins(0, 0, 0, 0)
        wrap.addWidget(root)

    @staticmethod
    def _clean_notes(text):
        """把 Release 正文的 Markdown 粗略转成纯文本（标题井号、**、反引号）。"""
        import re
        t = (text or "").strip()
        t = re.sub(r"^#{1,6}\s*", "", t, flags=re.M)
        t = t.replace("**", "").replace("`", "")
        t = re.sub(r"\n{3,}", "\n\n", t).strip()
        if len(t) > 4000:
            t = t[:4000].rstrip() + "…"
        return t or "本次更新没有填写说明。"

    def _later(self):
        self.win._dismiss_update(self.info)
        self.close()

    def set_busy(self, busy, text=""):
        for b in (self.btn_install, self.btn_download, self.btn_later):
            b.setEnabled(not busy)
        if text:
            self.lb_status.setText(text)

    def set_progress(self, done, total):
        mb = done / 1048576.0
        if total > 0:
            self.lb_status.setText("正在下载更新包 %d%%（%.1f / %.1f MB）"
                                   % (done * 100 // total, mb,
                                      total / 1048576.0))
        else:
            self.lb_status.setText("正在下载更新包 %.1f MB" % mb)

    def showEvent(self, e):
        t = self.win._tokens
        self.btn_close.setIcon(line_icon("close", t["TEXT2"]))
        self.setWindowOpacity(0.0)
        animate_value(self, 0.0, 1.0, 160, self.setWindowOpacity)
        super().showEvent(e)

    def nativeEvent(self, eventType, message):
        if eventType == "windows_generic_MSG":
            hit = nc_hit_test(self, message)
            if hit is not None:
                return True, hit
        return super().nativeEvent(eventType, message)


class RoundedMenu(QMenu):
    """圆角菜单：无边框 + 无系统投影 + 半透明底。

    圆角之外的四角必须靠半透明背景"透"出去，否则露出窗口默认的黑底，
    表现为四角黑边。这几项必须在**原生窗口创建之前**设好，所以在构造
    函数里完成，而不是等 exec 前的临时补挂；子菜单同样用它构造，
    避免出现主菜单干净、子菜单四角发黑的不一致。
    """

    def __init__(self, title="", parent=None):
        super().__init__(title, parent)
        self.setWindowFlags(self.windowFlags()
                            | Qt.FramelessWindowHint
                            | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)

    SUBMENU_GAP = 6

    def showEvent(self, event):
        super().showEvent(event)
        # Qt 默认把子菜单紧贴在父菜单边缘（窗口还互相重叠），两块面板糊成
        # 一体。这里在子菜单显示时按父菜单外侧再挪开一点，留出可见空隙。
        owner = self.parentWidget()
        if not isinstance(owner, QMenu) or not owner.isVisible():
            return
        og = owner.frameGeometry()
        mg = self.frameGeometry()
        if mg.left() >= og.center().x():          # 向右展开
            nx = og.x() + og.width() + self.SUBMENU_GAP
        else:                                      # 空间不足时向左展开
            nx = og.x() - self.SUBMENU_GAP - mg.width()
        scr = self.screen()
        if scr is not None:
            avail = scr.availableGeometry()
            nx = max(avail.left(),
                     min(nx, avail.right() - mg.width() + 1))
        if nx != mg.x():
            self.move(nx, mg.y())


class MainWindow(QMainWindow):
    SIDEBAR_W = 240          # 侧栏展开宽度（对齐参考图）
    SIDEBAR_MINI = 78        # 折叠为迷你导轨
    UI_REV = 3               # 布局版本：升版后旧窗口几何作废一次
    DEFAULT_W = 1760         # 默认窗口尺寸（大屏信息密度：4 列大卡片）
    DEFAULT_H = 1060
    MIN_W = 1200
    MIN_H = 740

    def __init__(self):
        super().__init__()
        self.cfg = Config()
        self.all_items = []
        self.icon_cache = {}
        self._tray_tip_shown = False
        self._normal_size = QSize(self.DEFAULT_W, self.DEFAULT_H)
        self._sidebar_expanded = bool(self.cfg.data.get("sidebar_expanded", True))
        # 记忆上次浏览的分类（配置损坏/分类被删时回落「全部」）
        last_cat = self.cfg.data.get("last_category")
        if isinstance(last_cat, str) and \
                (last_cat in (PSEUDO_ALL, PSEUDO_DESKTOP)
                 or last_cat in self.cfg.categories()):
            self._current_cat = last_cat
        else:
            self._current_cat = PSEUDO_ALL
        self._grid_items = {}
        self._item_pool = {}     # key -> QListWidgetItem，跨视图复用，减少重建
        # 软件内文件夹浏览：钻取路径栈（空 = 普通分类视图）+ 当前目录条目缓存
        self._folder_stack = []
        self._folder_listing = []
        self._grid_sig = None
        self._grid_dirty = False  # 使用频率变过，下次面板激活时重排
        # 界面设置（设置菜单）：图标尺寸 + 行间距 + 左右间距 + GPU 渲染加速
        self._icon_size = self.cfg.icon_size()
        self._row_gap = self.cfg.row_gap()
        self._col_gap = self.cfg.col_gap()
        self._gpu_accel = self.cfg.gpu_accel()
        self._settings_dialog = None
        self._wake_worker = None
        self._wake_card = None
        self._icon_queue = []
        self._icon_pending = set()
        self._vscroll_target = None    # 平滑滚动目标
        self._vscroll_anim = None
        self._voice_worker = None
        self._voice_pulse = None
        self._voice_idle = None        # 闲置释放识别模型（约 300MB）
        self._update_worker = None     # 检查更新线程
        self._download_worker = None   # 更新包下载线程
        self._update_dialog = None
        self._thumb_worker = None      # 图片/视频封面后台线程
        # key -> QIcon；按显示尺寸缩放的封面（不再常驻 320px 全尺寸：
        # 100 张图就是 40MB，缩到 2×图标尺寸后只要几 MB），LRU 上限 240
        self._thumb_icons = OrderedDict()
        self._thumb_cap = 240
        self._thumb_pending = set()    # 已排队/生成中的封面
        self._thumb_failed = set()     # 解码失败的 key：别在每次刷新时反复重试
        # 封面按「2×图标尺寸」生成：高 DPI 下 QIcon 还要再放大一次，
        # 2.1 倍是两条绘制路径（GPU 纹理 / 普通 pixmap）的共同上限
        self._thumb_px = max(96, min(thumbnails.THUMB_PX,
                                     int(round(self._icon_size * 2.1))))
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(90)
        self._search_timer.timeout.connect(lambda: self.refresh_grid(animate=True))
        # 网格视口尺寸稳定后再算列宽（窗口 resize 时子布局滞后一拍）
        self._metrics_timer = QTimer(self)
        self._metrics_timer.setSingleShot(True)
        self._metrics_timer.setInterval(0)
        self._metrics_timer.timeout.connect(self._apply_grid_metrics)
        # 桌面变化监听（新增/删除/改名 → 防抖后自动重扫）
        self._fs_watch = None
        self._scan_fp = None
        self._watch_timer = QTimer(self)
        self._watch_timer.setSingleShot(True)
        self._watch_timer.setInterval(400)
        self._watch_timer.timeout.connect(
            lambda: self.rescan(silent=True, force=False))

        self.setWindowTitle("Tidy")
        self.setMinimumSize(self.MIN_W, self.MIN_H)
        self.resize(self.DEFAULT_W, self.DEFAULT_H)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground)
        # 圆角菜单依赖逐像素透明，先关掉 Qt 的菜单透明度淡入
        disable_menu_fade()

        self._load_fonts()

        # 主题（config.json 的 "theme"，缺省暗色）
        self._theme_name = self.cfg.data.get("theme") if \
            self.cfg.data.get("theme") in THEMES else "暗色"
        self._tokens = theme_tokens(self._theme_name)
        QApplication.instance().setStyleSheet(
            build_qss(self._theme_name, self._font_stack))

        self.setWindowIcon(tray_icon())   # 任务栏图标 = 收纳箱品牌标识
        self._build_ui()
        self._build_tray()
        self._restore_geometry()
        self._build_trigger()
        self._install_global_hotkey()
        self.rescan()
        # 语音唤醒：启用状态下随程序常驻监听（延迟启动，避免拖慢开屏）
        if self.cfg.wake_enabled():
            QTimer.singleShot(1800, self._start_wake)
        # 启动后自动检查更新（后台线程，不阻塞开屏；自启实例晚一点再查，
        # 避免一开机就在桌面中央弹窗）
        QTimer.singleShot(15000 if "--autostart" in sys.argv else 3200,
                          self._auto_check_update)
        # 托盘「退出」直接 QApplication.quit，不走 closeEvent，这里兜底收线程
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._stop_thumb_worker)
            app.aboutToQuit.connect(self._stop_update_workers)

    def _stop_thumb_worker(self):
        if self._thumb_worker is not None:
            self._thumb_worker.stop(1500)
            self._thumb_worker = None

    # ---------------- 字体 ----------------
    def _load_fonts(self):
        """加载随应用分发的字体：Roboto（西文）+ 微软雅黑（中文兜底）。

        乐米浅荷体观感较差已弃用；栈顺序为 Roboto 优先渲染西文/数字，
        中文字形回退到 Microsoft YaHei UI，整体观感干净利落。
        """
        global UI_FAMILY
        from config import resource_dir
        font_dir = os.path.join(resource_dir(), "assets", "fonts")
        if os.path.isdir(font_dir):
            for fn in sorted(os.listdir(font_dir)):
                if fn.lower().endswith((".ttf", ".otf")):
                    QFontDatabase.addApplicationFont(os.path.join(font_dir, fn))
        parts = []
        if "Roboto" in QFontDatabase.families():
            parts.append('"Roboto"')
        UI_FAMILY = "Microsoft YaHei UI"
        parts += ['"Microsoft YaHei UI"', '"Microsoft YaHei"']
        self._font_stack = ", ".join(parts) + ", sans-serif"

    # ---------------- UI 搭建 ----------------
    def _build_ui(self):
        root = QFrame()
        root.setObjectName("root")
        self.root_frame = root
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(1, 1, 1, 1)
        outer.setSpacing(0)

        # ================= 侧栏（玻璃面板 + 可折叠二级菜单）=================
        sidebar = GlassSidebar(self._tokens)
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(self.SIDEBAR_W if self._sidebar_expanded
                              else self.SIDEBAR_MINI)
        self.sidebar_frame = sidebar
        sl = QVBoxLayout(sidebar)
        sl.setContentsMargins(0, 8, 0, 10)
        sl.setSpacing(0)

        self.nav = NavPanel(self._tokens)
        self.nav.categoryChanged.connect(self._on_category_changed)
        self.nav.contextRequested.connect(self._cat_menu_at)
        self.nav.groupToggled.connect(self._on_group_toggled)
        self.nav.orderChanged.connect(self._on_nav_order_changed)
        self.nav.topOrderChanged.connect(self._on_top_order_changed)
        self.nav.itemsDropped.connect(self._on_nav_drop_items)
        self.nav.set_top_order(self.cfg.data.get("top_order"))
        sl.addWidget(self.nav, 1)

        foot = QWidget()
        foot.setAttribute(Qt.WA_TranslucentBackground)
        fl = QVBoxLayout(foot)
        fl.setContentsMargins(10, 0, 10, 0)
        fl.setSpacing(2)
        self.foot_divider = SideDivider(self._tokens)
        fl.addWidget(self.foot_divider)
        self.side_more_label = SideSectionLabel("更多", self._tokens)
        fl.addWidget(self.side_more_label)

        def foot_row(name, label, kind, tip, slot):
            r = SideNavRow(name, label, self._tokens, sub=True,
                           show_badge=False)
            r.setToolTip(tip)
            r.clicked.connect(lambda _=None: slot())
            fl.addWidget(r)
            return r

        self.act_refresh = foot_row("__act_refresh__", "刷新桌面",
                                    "refresh", "重新扫描桌面", self.rescan)
        self.act_health = foot_row("__act_health__", "桌面体检", "health",
                                   "检查失效快捷方式、久未使用与重复项",
                                   self._open_health)
        # 分类规则 / 主题外观 / 开机自启 已统一内嵌进「设置」二级菜单
        self.act_settings = foot_row("__act_settings__", "设置", "settings",
                                     "分类规则、主题外观、开机自启、图标大小、GPU 加速",
                                     self._open_settings)
        fl.addSpacing(8)
        sl.addWidget(foot)

        outer.addWidget(sidebar)

        # ================= 右侧：应用栏 + 最近使用 + 区块标题 + 网格 =================
        right = QWidget()
        right.setAttribute(Qt.WA_TranslucentBackground)
        rlay = QVBoxLayout(right)
        rlay.setContentsMargins(0, 0, 0, 0)
        rlay.setSpacing(0)

        # ---- 顶部应用栏 ----
        bar = TitleBar(self)
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(10, 0, 12, 0)
        bl.setSpacing(4)
        self.btn_menu = AnimatedIconButton(
            "menu", self._tokens, "展开 / 收起侧栏", 38)
        self.btn_menu.clicked.connect(self._toggle_sidebar)
        bl.addWidget(self.btn_menu)
        logo = QLabel()
        logo.setPixmap(icons.app_icon().pixmap(30, 30))
        logo.setFixedSize(30, 30)
        logo.setScaledContents(True)
        bl.addWidget(logo)
        bl.addSpacing(6)
        t = QLabel("Tidy")
        t.setObjectName("appTitle")
        bl.addWidget(t)
        bl.addStretch(1)

        # 胶囊搜索框（居中，右侧内嵌圆形搜索按钮 —— YouTube 附加式搜索）
        pill = QFrame()
        pill.setObjectName("searchPill")
        pill.setMinimumWidth(480)
        pill.setMaximumWidth(780)
        pill.setFixedHeight(42)
        pill.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.search_pill = pill
        pl = QHBoxLayout(pill)
        pl.setContentsMargins(16, 0, 5, 0)
        pl.setSpacing(8)
        self.search = QLineEdit()
        self.search.setObjectName("searchBox")
        self.search.setPlaceholderText("搜索应用或分类…")
        self.search.setToolTip(
            "支持名称、全拼与拼音首字母：wyyyy → 网易云音乐，vsc → Visual Studio Code")
        self.search.setClearButtonEnabled(True)
        self.search.installEventFilter(self)   # Esc 清空 / 焦点描边
        self.search.textChanged.connect(self._on_search_changed)
        self.search.returnPressed.connect(self._launch_first_result)
        self._style_clear_button()
        pl.addWidget(self.search, 1)
        self.btn_search = AnimatedIconButton(
            "search", self._tokens, "搜索（回车启动首个结果）", 32)
        self.btn_search.clicked.connect(self._launch_first_result)
        pl.addWidget(self.btn_search)
        bl.addWidget(pill)
        # 独立圆形麦克风按钮（参考图：搜索框右侧，不进胶囊）
        self.btn_mic = AnimatedIconButton(
            "mic", self._tokens, "语音搜索（点击说话）", 38)
        self.btn_mic.clicked.connect(self._start_voice_search)
        bl.addWidget(self.btn_mic)
        bl.addStretch(1)

        sep = QFrame()
        sep.setFixedSize(1, 22)
        sep.setStyleSheet("background: %s;" % self._tokens["BORDER"])
        self._title_sep = sep
        bl.addWidget(sep)
        bl.addSpacing(2)

        self.btn_min = AnimatedIconButton("min", self._tokens, "最小化", 36)
        self.btn_min.clicked.connect(self.showMinimized)
        self.btn_max = AnimatedIconButton(
            "max", self._tokens, "最大化 / 还原（双击标题栏同效）", 36)
        self.btn_max.clicked.connect(self._toggle_max)
        self.btn_close = AnimatedIconButton(
            "close", self._tokens, "关闭面板（右缘箭头可再次唤出）", 36,
            danger=True)
        self.btn_close.clicked.connect(self.hide)
        for b in (self.btn_min, self.btn_max, self.btn_close):
            bl.addWidget(b)
        rlay.addWidget(bar)

        # ---- 区块标题行（当前分类 + 计数）----
        head = QWidget()
        self.section_head = head
        hl = QHBoxLayout(head)
        hl.setContentsMargins(32, 18, 32, 10)
        hl.setSpacing(10)
        self.section_icon = QLabel()
        self.section_icon.setFixedSize(24, 24)
        self.section_icon.setScaledContents(True)
        # 返回上一级：只在「软件内文件夹浏览」时出现
        self.btn_back = AnimatedIconButton("back", self._tokens, "返回上一级", 30)
        self.btn_back.clicked.connect(self.folder_back)
        self.btn_back.hide()
        self.section_title = QLabel("全部")
        self.section_title.setObjectName("sectionTitle")
        self.section_title.setOpenExternalLinks(False)
        self.section_title.linkActivated.connect(self._on_crumb_clicked)
        hl.addWidget(self.btn_back)
        hl.addWidget(self.section_icon)
        hl.addWidget(self.section_title)
        hl.addStretch(1)
        rlay.addWidget(head)

        # ---- 图标卡片网格 ----
        self.grid = AppGrid()
        self.grid.setObjectName("appGrid")
        self.grid.setViewMode(QListWidget.IconMode)
        self.grid.setIconSize(QSize(self._icon_size, self._icon_size))
        self.grid.setGridSize(QSize(GridDelegate.CARD_W, self._card_h()))
        self._cell_w = GridDelegate.CARD_W
        self._cell_h = self._card_h()
        self.grid.setMovement(QListWidget.Static)
        # QListView 在 movement=Static 时会顺手把 dragEnabled 关掉
        # （见 Qt 源码 QListView::setMovement），这里恢复为「只出不进」
        self.grid.setDragDropMode(QAbstractItemView.DragOnly)
        self.grid.setResizeMode(QListWidget.Adjust)
        self.grid.setWordWrap(True)
        self.grid.setTextElideMode(Qt.ElideRight)
        self.grid.setUniformItemSizes(True)
        self.grid.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.grid.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid.itemDoubleClicked.connect(
            lambda lw: self.activate_item(lw.data(Qt.UserRole)))
        self.grid.itemSelectionChanged.connect(self._update_selection_hint)
        self.grid.customContextMenuRequested.connect(self._grid_menu)
        self.grid.setItemDelegate(GridDelegate(
            self.grid, lambda: self._tokens, icon=self._icon_size,
            gpu=self._gpu_accel, row_gap=self._row_gap,
            h_inset=max(2, self._col_gap // 2)))
        self._grid_delegate = self.grid.itemDelegate()
        self.grid.viewport().setAttribute(Qt.WA_Hover, True)
        rlay.addWidget(self.grid, 1)

        # 空状态：贴在网格视口中央的图标+标题+提示组合（不占用列表条目）
        self.empty_host = QWidget(self.grid.viewport())
        self.empty_host.setObjectName("emptyState")
        self.empty_host.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        ev = QVBoxLayout(self.empty_host)
        ev.setContentsMargins(0, 0, 0, 0)
        ev.setSpacing(10)
        ev.addStretch(2)
        self.empty_icon = QLabel()
        self.empty_icon.setAlignment(Qt.AlignCenter)
        self.empty_icon.setFixedSize(64, 64)
        self.empty_icon.setScaledContents(True)
        ev.addWidget(self.empty_icon, 0, Qt.AlignCenter)
        self.empty_title = QLabel("")
        self.empty_title.setAlignment(Qt.AlignCenter)
        ev.addWidget(self.empty_title, 0, Qt.AlignCenter)
        self.empty_label = QLabel("")
        self.empty_label.setObjectName("emptyState")
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setWordWrap(True)
        ev.addWidget(self.empty_label, 0, Qt.AlignCenter)
        ev.addStretch(3)
        self.empty_host.hide()
        self._empty_host = self.grid.viewport()
        self._empty_host.installEventFilter(self)

        # 网格平滑滚动（接管滚轮，插值滚动）+ 回车启动选中项
        self.grid.viewport().installEventFilter(self)
        self.nav.scroll.viewport().installEventFilter(self)
        for key in (Qt.Key_Return, Qt.Key_Enter):
            sc = QShortcut(QKeySequence(key), self.grid)
            sc.setContext(Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(self._launch_selected)

        # 轻提示 Toast（归类/主题/语音等操作反馈）
        self.toast = Toast(self)
        self.voice_bars = VoiceBars(self, self.search_pill)

        outer.addWidget(right, 1)

        self._icon_timer = QTimer(self)
        self._icon_timer.setInterval(12)
        self._icon_timer.timeout.connect(self._drain_icons)

        sc_find = QShortcut(QKeySequence("Ctrl+F"), self)
        sc_find.activated.connect(self._focus_search)
        sc_rescan = QShortcut(QKeySequence("Ctrl+R"), self)
        sc_rescan.activated.connect(self.rescan)

        if not self._sidebar_expanded:
            self.nav.set_mini(True)
            self._set_foot_visible(False)

    # ---------------- 搜索 ----------------
    def _focus_search(self):
        self.search.setFocus(Qt.ShortcutFocusReason)
        self.search.selectAll()

    def _on_search_changed(self, _):
        self._search_timer.start()

    def _launch_first_result(self):
        for i in range(self.grid.count()):
            lw = self.grid.item(i)
            if lw.flags() & Qt.ItemIsEnabled:
                self.activate_item(lw.data(Qt.UserRole))
                return

    # ---------------- 语音搜索 ----------------
    def _start_voice_search(self):
        """点击麦克风：录音识别线程 + 胶囊内聆听状态 + 按钮脉冲动画。

        录音进行中再次点击 = 取消（中断线程），避免「点了没反应」。
        """
        if self._voice_worker is not None and self._voice_worker.isRunning():
            self._voice_worker.requestInterruption()
            self._stop_voice_pulse()
            return
        import voice as voice_mod
        if not voice_mod.available():
            self.toast.show_message(
                "语音依赖未安装：pip install sherpa-onnx pyaudio", 3200)
            return
        self._voice_pulse_t0 = time.monotonic()
        self._voice_pulse = QTimer(self)
        self._voice_pulse.setInterval(_anim_interval())
        self._voice_pulse.timeout.connect(self._voice_pulse_tick)
        self._voice_pulse.start()
        self.btn_mic.setToolTip("正在聆听…（再次点击取消）")
        self.voice_bars.start()
        # 唤醒监听与一次性识别共用麦克风：先让出设备，结束再恢复
        self._stop_wake()

        self._voice_worker = voice_mod.VoiceWorker(timeout=7.0,
                                                   cfg=self.cfg, parent=self)
        self._voice_worker.listening.connect(self._on_voice_listening)
        self._voice_worker.level.connect(self.voice_bars.set_level)
        self._voice_worker.partial.connect(self.voice_bars.set_hint)
        self._voice_worker.status.connect(
            lambda msg: self.toast.update_message(msg))
        self._voice_worker.progress.connect(self._on_voice_progress)
        self._voice_worker.finished_ok.connect(self._on_voice_result)
        self._voice_worker.failed.connect(self._on_voice_failed)
        self._voice_worker.finished.connect(self._on_voice_done)
        self._voice_worker.start()

    def _on_voice_progress(self, pct):
        self.toast.update_message("正在下载语音识别模型 %d%%" % pct)

    def _on_voice_listening(self):
        pass  # 聆听反馈由胶囊内 VoiceBars 承担

    def _voice_aliases(self):
        """软件名 → 别名（可执行文件名、快捷方式名），供语音模糊匹配。"""
        aliases = {}
        for it in self.all_items:
            extra = []
            for p in (getattr(it, "target", "") or "", it.path or ""):
                base = os.path.basename(p)
                if base:
                    extra.append(os.path.splitext(base)[0])
                    extra.append(base)
            aliases[it.name] = [a for a in extra if a]
        return aliases

    def _on_voice_result(self, cn_text, en_text):
        """双路识别结果 → 与全部软件名（含别名）模糊匹配，取最优。"""
        import voice as voice_mod
        names = [it.name for it in self.all_items]
        score, name = voice_mod.best_match(cn_text, en_text, names,
                                           aliases=self._voice_aliases())
        self._focus_search()
        if name and score >= voice_mod.MATCH_THRESHOLD:
            self.toast.show_message(
                "语音匹配：%s（回车或双击启动）" % name, 3000)
            self.search.setText(name)          # 网格过滤到该应用
            self.grid.setCurrentRow(0)         # 选中 → 回车即启动
        else:
            # 回退搜索时去掉标点与「打开/帮我」，否则搜索框里是一整句废话
            text = voice_mod.clean_query(cn_text or en_text) or \
                (cn_text or en_text)
            if text:
                self.toast.show_message(
                    "没有匹配到软件，已按「%s」搜索" % text, 2600)
                self.search.setText(text)
            else:
                self.toast.show_message("没有识别到内容", 2200)

    def _voice_pulse_tick(self):
        # 麦克风按钮呼吸脉冲（正弦，约 1.4s 周期）
        t = (time.monotonic() - getattr(self, "_voice_pulse_t0",
                                        time.monotonic())) / 0.7
        self.btn_mic._set_hover(0.55 + 0.45 * abs(math.sin(math.pi * t)))

    def _stop_voice_pulse(self):
        if self._voice_pulse is not None:
            self._voice_pulse.stop()
            self._voice_pulse.deleteLater()
            self._voice_pulse = None
        self.btn_mic._set_hover(0.0)
        self.btn_mic.setToolTip("语音搜索（点击说话）")
        self.voice_bars.stop()

    def _on_voice_failed(self, msg):
        self.toast.show_message(msg, 2800)

    def _on_voice_done(self):
        self._stop_voice_pulse()
        self._schedule_engine_release()
        if self.cfg.wake_enabled():
            self._start_wake()      # 释放麦克风后恢复后台唤醒

    def _schedule_engine_release(self, ms=600000):
        """识别模型常驻约 300MB：闲置 10 分钟后释放，下次使用再加载。"""
        if self._voice_idle is None:
            self._voice_idle = QTimer(self)
            self._voice_idle.setSingleShot(True)
            self._voice_idle.timeout.connect(self._release_voice_engine)
        self._voice_idle.start(ms)

    def _release_voice_engine(self):
        if self._voice_worker is not None and self._voice_worker.isRunning():
            return
        import voice as voice_mod
        voice_mod.release_engine()

    # ---------------- 主题 / 图标同步 ----------------
    def _style_clear_button(self):
        """把 QLineEdit 自带的清除按钮换成细线图标，去掉系统默认的方块样式。"""
        btn = self.search.findChild(QToolButton)
        if btn is None:
            return
        btn.setIcon(line_icon("close", self._tokens["TEXT2"], 14))
        btn.setIconSize(QSize(14, 14))
        btn.setCursor(Qt.PointingHandCursor)
        btn.setStyleSheet(
            "QToolButton{background:transparent;border:none;border-radius:7px;"
            "padding:0;} QToolButton:hover{background:%s;}"
            % self._tokens["ROW_HOVER"])

    def _apply_tokens_to_widgets(self):
        t = self._tokens
        for b in (self.btn_menu, self.btn_min, self.btn_max, self.btn_close,
                  self.btn_search, self.btn_mic, self.btn_back):
            b.set_tokens(t)
        self.btn_max.set_kind("restore" if self.isMaximized() else "max")
        self._style_clear_button()
        self._title_sep.setStyleSheet("background: %s;" % t["BORDER"])
        self.sidebar_frame.set_tokens(t)
        self.nav.set_tokens(t)
        self.side_more_label.set_tokens(t)
        self.foot_divider.set_tokens(t)
        for r in (self.act_refresh, self.act_health, self.act_settings):
            r.set_tokens(t)
        pal = self.search.palette()
        pal.setColor(QPalette.PlaceholderText, qcolor(t["TEXT2"]))
        self.search.setPalette(pal)

    def _toggle_max(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def eventFilter(self, obj, ev):
        if obj is self.search:
            if ev.type() == QEvent.KeyPress and ev.key() == Qt.Key_Escape:
                if self.search.text():
                    self.search.clear()
                    self.refresh_grid(animate=True)
                elif self._folder_stack:
                    self.folder_back()      # 文件夹视图：Esc 退一层
                else:
                    self.grid.setFocus()
                return True
            if ev.type() in (QEvent.FocusIn, QEvent.FocusOut):
                focused = ev.type() == QEvent.FocusIn
                self.search_pill.setProperty("focused", focused)
                self.search_pill.style().unpolish(self.search_pill)
                self.search_pill.style().polish(self.search_pill)
        elif obj is getattr(self, "_empty_host", None) \
                and ev.type() == QEvent.Resize:
            self.empty_host.setGeometry(self._empty_host.rect())
            # 窗口 resizeEvent 触发时子布局尚未更新，视口宽度是旧值；
            # 视口自身变化后再补一次列宽计算，避免右侧残留半列空白
            self._metrics_timer.start()
        elif ev.type() == QEvent.Wheel:
            if obj is self.grid.viewport():
                self._smooth_scroll(self.grid.verticalScrollBar(),
                                    ev.angleDelta().y())
                return True
            if obj is self.nav.scroll.viewport():
                self._smooth_scroll(self.nav.scroll.verticalScrollBar(),
                                    ev.angleDelta().y())
                return True
        elif ev.type() in (QEvent.HoverEnter, QEvent.HoverMove) \
                and obj is self.grid.viewport():
            idx = self.grid.indexAt(ev.position().toPoint())
            self._grid_delegate.set_hover_index(idx if idx.isValid() else None)
        elif ev.type() == QEvent.HoverLeave and obj is self.grid.viewport():
            self._grid_delegate.clear_hover()
        return super().eventFilter(obj, ev)

    def _smooth_scroll(self, bar, delta):
        """滚轮 → 目标值插值的平滑滚动（连续滚动时目标值累加）。"""
        if self._vscroll_target is None:
            self._vscroll_target = float(bar.value())
        self._vscroll_target = max(float(bar.minimum()),
                                   min(float(bar.maximum()),
                                       self._vscroll_target - delta))
        start = bar.value()
        target = self._vscroll_target
        if abs(target - start) < 0.5:
            return
        stop_anim(self._vscroll_anim)

        def _end():
            self._vscroll_target = None
            self._vscroll_anim = None
        self._vscroll_anim = animate_value(self, start, target, 240,
                                           bar.setValue, on_end=_end)

    def _launch_selected(self):
        selected = self._selected_items()
        if len(selected) > 1:
            self.toast.show_message(
                f"已选中 {len(selected)} 项，回车只启动一个应用", 2000)
            return
        lw = self.grid.currentItem()
        if lw is not None and (lw.flags() & Qt.ItemIsEnabled):
            self.activate_item(lw.data(Qt.UserRole))

    # ---------------- 原生窗口行为 ----------------
    def nativeEvent(self, eventType, message):
        if eventType == "windows_generic_MSG":
            hit = nc_hit_test(self, message)
            if hit is not None:
                return True, hit
        return super().nativeEvent(eventType, message)

    def showEvent(self, e):
        super().showEvent(e)
        self._resort_if_dirty()
        self._check_desktop_changed()

    def changeEvent(self, e):
        if e.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            # 从别的程序切回面板：把期间新增的使用次数落到排序上，
            # 并顺手检查桌面是否在后台发生了变化
            self._resort_if_dirty()
            self._check_desktop_changed()
        if e.type() == QEvent.Type.WindowStateChange:
            maxi = self.isMaximized()
            # QWidget 已有只读 maximized 属性，故用 winMax
            for w in (self.root_frame, self.sidebar_frame):
                w.setProperty("winMax", maxi)
                w.style().unpolish(w)
                w.style().polish(w)
            self.sidebar_frame.update()
            self.btn_max.set_kind("restore" if maxi else "max")
            if self.isMinimized():
                # 最小化≠关闭：恢复右缘箭头，避免「箭头消失无法唤出」
                self.trigger.set_active(False)
            elif self.isVisible():
                self.trigger.set_active(True)
        super().changeEvent(e)

    def hideEvent(self, e):
        # 关键修复：关闭按钮走 hide()，不触发 closeEvent ——
        # 任何路径进入后台都必须恢复右缘箭头，否则「弹出 UI 失效」
        if getattr(self, "trigger", None) is not None:
            self.trigger.set_active(False)
        super().hideEvent(e)

    def resizeEvent(self, e):
        if not self.isMaximized() and not self.isFullScreen():
            self._normal_size = self.size()
        if getattr(self, "toast", None) is not None and self.toast.isVisible():
            self.toast.reposition(self.width(), self.height())
        if getattr(self, "voice_bars", None) is not None:
            self.voice_bars.reposition()
        super().resizeEvent(e)
        self._apply_grid_metrics()

    def _card_min_w(self):
        """卡片宽度：容得下图标 + 两行名称（随图标尺寸缩放）。"""
        return max(148, int(self._icon_size * 1.45) + 52)

    def _apply_grid_metrics(self):
        """单元格宽 = 卡片宽 + 左右间距：间距严格等于设置值，滑块 1:1 生效。

        卡片宽度只由图标尺寸决定，不再随窗口宽度拉伸；因此调小间距后
        图标排布会真实变紧（而不是只把卡片背景横向缩窄）。
        """
        grid = getattr(self, "grid", None)
        if grid is None:
            return
        vw = grid.viewport().width() - 10   # 预留 Qt 布局自身的安全边距
        if vw < 240:
            return
        gap = max(0, int(self._col_gap))
        card_w = self._card_min_w()
        cell_w = max(80, card_w + gap)
        cell_h = self._card_h()
        inset = max(2, gap // 2)
        self._grid_delegate.set_h_inset(inset)
        if cell_w == getattr(self, "_cell_w", None) and \
                cell_h == getattr(self, "_cell_h", None):
            return
        self._cell_w = cell_w
        self._cell_h = cell_h
        grid.setGridSize(QSize(cell_w, cell_h))
        for i in range(grid.count()):
            lw = grid.item(i)
            if lw is not None:
                lw.setSizeHint(QSize(cell_w, cell_h))
        # 仅改 gridSize 不会让已有条目重排，必须显式触发一次布局
        grid.doItemsLayout()

    def _restore_geometry(self):
        g = self.cfg.data.get("window") or {}
        avail = self.screen().availableGeometry()
        # 布局升版（ui_rev<2）：旧配置里的小窗口几何不再沿用，
        # 首次按新的默认尺寸展开，之后照常记忆用户调整过的尺寸与位置。
        legacy = int(self.cfg.data.get("ui_rev", 1) or 1) < self.UI_REV
        dw = self.DEFAULT_W if legacy else int(g.get("w", self.DEFAULT_W))
        dh = self.DEFAULT_H if legacy else int(g.get("h", self.DEFAULT_H))
        w = max(self.MIN_W, min(dw, avail.width()))
        h = max(self.MIN_H, min(dh, avail.height()))
        self.resize(w, h)
        x, y = g.get("x"), g.get("y")
        if not legacy and isinstance(x, int) and isinstance(y, int) \
                and avail.adjusted(40, 40, -40, -40).contains(QPoint(x, y)):
            self.move(x, y)
        else:
            self.move(avail.x() + (avail.width() - w) // 2,
                      avail.y() + (avail.height() - h) // 2)
        if g.get("maximized") and not legacy:
            self.setWindowState(Qt.WindowMaximized)
        if legacy:
            # 迁移时立刻把新几何写回配置，否则下次启动会退回旧的小尺寸
            self.cfg.data["ui_rev"] = self.UI_REV
            self.cfg.data["window"] = {"maximized": False, "w": w, "h": h,
                                       "x": self.x(), "y": self.y()}
            self.cfg.save()

    def _save_geometry(self):
        g = {"maximized": self.isMaximized(),
             "w": self._normal_size.width(), "h": self._normal_size.height(),
             "x": self.x(), "y": self.y()}
        self.cfg.data["window"] = g
        self.cfg.save()

    def _build_trigger(self):
        self.trigger = EdgeTrigger(self.show_animated,
                                   self.cfg.trigger_edge(),
                                   pause_in_game=self.cfg.pause_in_game())

    def _install_global_hotkey(self):
        """全局热键 Ctrl+Alt+S：唤出/隐藏面板（右缘箭头的兜底入口）。"""
        try:
            self._hotkey_filter = _GlobalHotkeyFilter(self._toggle_panel)
            QApplication.instance().installNativeEventFilter(
                self._hotkey_filter)
            tip = "全局热键 Ctrl+Alt+S 可随时唤出 / 隐藏面板"
            self.btn_menu.setToolTip("展开 / 收起侧栏\n" + tip)
        except Exception:
            pass

    def _toggle_panel(self):
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self._show_from_tray()

    def _build_tray(self):
        self.tray = QSystemTrayIcon(tray_icon(), self)
        menu = RoundedMenu()
        act_show = QAction("显示面板", menu)
        act_show.triggered.connect(self._show_from_tray)
        act_scan = QAction("立即刷新", menu)
        act_scan.triggered.connect(self.rescan)
        act_health = QAction("桌面体检…", menu)
        act_health.triggered.connect(self._open_health)
        act_update = QAction("检查更新", menu)
        act_update.triggered.connect(lambda: self._check_updates(manual=True))
        act_quit = QAction("退出", menu)
        act_quit.triggered.connect(QApplication.quit)
        for a in (act_show, act_scan, act_health, act_update):
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(act_quit)
        self._style_menu(menu)   # 托盘菜单同样去圆角黑角
        self.tray.setContextMenu(menu)
        self.tray.setToolTip("Tidy")
        self.tray.activated.connect(
            lambda reason: self._show_from_tray()
            if reason == QSystemTrayIcon.DoubleClick else None)
        self.tray.show()

    # ---------------- 面板出现动画 ----------------
    def _restore_if_minimized(self):
        """最小化到任务栏时 isVisible() 仍为 True，直接 raise/activateWindow
        不会还原窗口（箭头/热键唤出「无效」的根因），必须先 showNormal。"""
        if self.isMinimized():
            self.showNormal()
            self.raise_()
            self.activateWindow()
            return True
        return False

    def show_animated(self):
        """淡入 + 右侧滑入的过渡动画（配合边缘箭头唤出）。"""
        if self._restore_if_minimized():
            return
        if self.isVisible():
            self.raise_()
            self.activateWindow()
            return
        self.trigger.set_active(True)
        target = self.geometry()
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.activateWindow()

        # 淡入 + 滑入（8ms 自驱动画，>60fps）
        _target = QRect(target)
        _start = QRect(_target.translated(56, 0))
        if not self.isMaximized():
            self.setGeometry(_start)

        def _set_geo(t):
            if self.isMaximized():
                return
            x = _start.x() + (_target.x() - _start.x()) * t
            y = _start.y() + (_target.y() - _start.y()) * t
            w = _start.width() + (_target.width() - _start.width()) * t
            h = _start.height() + (_target.height() - _start.height()) * t
            self.setGeometry(QRect(int(round(x)), int(round(y)),
                                   int(round(w)), int(round(h))))

        animate_value(self, 0.0, 1.0, 240, self.setWindowOpacity)
        if not self.isMaximized():
            animate_value(self, 0.0, 1.0, 260, _set_geo)

    # ---------------- 侧栏 ----------------
    def _toggle_sidebar(self):
        self._sidebar_expanded = not self._sidebar_expanded
        target = self.SIDEBAR_W if self._sidebar_expanded else self.SIDEBAR_MINI
        if not self._sidebar_expanded:
            # 收起：先隐藏文字类控件，再收窄面板（面板收窄过程本身是动画）
            self._set_foot_visible(False)
        self._animate_sidebar(target)
        self.cfg.data["sidebar_expanded"] = self._sidebar_expanded

    def _set_foot_visible(self, visible):
        """侧栏底部文字区随展开/收起显隐（迷你导轨只保留图标行）。"""
        self.side_more_label.setVisible(visible)

    def _animate_sidebar(self, target):
        stop_anim(getattr(self, "_side_anim", None))
        # 关键修复：若上一次收/展动画被本次点击打断，必须先补齐其收尾状态，
        # 否则网格 ResizeMode 永远停在 Fixed，布局不再随窗口/侧栏变化重排
        self._finish_sidebar_layout()
        # 侧栏宽度变化会触发网格重排，动画期间冻结布局以保持帧率
        self.grid.setResizeMode(QListWidget.Fixed)
        self._side_anim = animate_value(
            self, self.sidebar_frame.width(), target, 230,
            self._set_sidebar_width, on_end=self._on_sidebar_anim_end)

    def _set_sidebar_width(self, v):
        self.sidebar_frame.setFixedWidth(max(60, int(v)))

    def _finish_sidebar_layout(self):
        self.grid.setResizeMode(QListWidget.Adjust)
        self.grid.doItemsLayout()      # 强制立即重排一次，确保布局确定性
        self.nav.set_mini(not self._sidebar_expanded)
        if self._sidebar_expanded:
            self._set_foot_visible(True)
        self.cfg.save()

    def _on_sidebar_anim_end(self):
        self._finish_sidebar_layout()

    def _on_category_changed(self, name):
        same = name == self._current_cat
        left_folder = self.exit_folder_view()
        if same:
            # 重复点击当前分类 = 从文件夹二级视图退回分类根视图
            if left_folder:
                self.refresh_grid(animate=True)
            return
        self._current_cat = name
        self.cfg.data["last_category"] = name
        self.refresh_grid(animate=True)

    def _on_group_toggled(self, is_open):
        self.cfg.data["sidebar_group"] = bool(is_open)
        self.cfg.save()

    def _on_nav_order_changed(self, names):
        """侧栏拖动排序：只落库顺序，分类归属不变（无需重新分类）。"""
        if self.cfg.set_category_order(names):
            self.toast.show_message("分类顺序已保存")

    def _on_top_order_changed(self, names):
        """桌面 / 全部 互换位置：同样只落库，不影响分类与扫描。"""
        self.cfg.data["top_order"] = list(names)
        self.cfg.save()
        self.toast.show_message("顺序已保存")

    def _current_category(self):
        return self._current_cat

    # ---------------- 数据 ----------------
    def rescan(self, silent=False, force=True):
        """重新扫描桌面。

        silent=True：后台触发（桌面变化 / 窗口激活），不显示等待光标；
        force=False：先比对桌面指纹，没变化就直接返回，避免无谓重建。
        """
        fp = scanner.fingerprint()
        if not force and fp == self._scan_fp:
            return
        if not silent:
            self.setCursor(Qt.WaitCursor)
        try:
            items = scanner.scan()
            for it in items:
                classifier.classify(it, self.cfg)
            self.all_items = items
            # 图标按条目 key 复用：只丢弃已不存在的条目。
            # 曾在这里整表清空，导致每次重扫全部图标回到占位图。
            valid = {it.key for it in items}
            for k in [k for k in self.icon_cache if k not in valid]:
                del self.icon_cache[k]
            for k in [k for k in self._thumb_icons if k not in valid]:
                del self._thumb_icons[k]
            # 重扫时失败记录一并清掉：文件可能已被换成能解码的版本
            self._thumb_failed.clear()
            self._icon_queue.clear()
            self._icon_pending.clear()
            self.rebuild_nav()
            # 不强行清空 _grid_sig：内容没变（只是别处文件 touched）时
            # refresh_grid 会自行跳过重建，避免整片网格闪一下
            if self._folder_stack:
                # 正停留在文件夹视图：顺带重读该目录，点刷新能反映内部变化
                self._reload_folder()
                self._grid_sig = None
            self.refresh_grid()
            self._scan_fp = fp
            self._sync_desktop_watch()
        finally:
            if not silent:
                self.unsetCursor()

    # ---------------- 桌面实时监听 ----------------
    def _sync_desktop_watch(self):
        """把 QFileSystemWatcher 挂到所有桌面目录上（目录增删后自动补挂）。"""
        try:
            if self._fs_watch is None:
                self._fs_watch = QFileSystemWatcher(self)
                self._fs_watch.directoryChanged.connect(self._on_desktop_changed)
            dirs = scanner.desktop_dirs()
            watched = self._fs_watch.directories()
            add = [d for d in dirs if d not in watched]
            rem = [d for d in watched if d not in dirs]
            if rem:
                self._fs_watch.removePaths(rem)
            if add:
                self._fs_watch.addPaths(add)
        except Exception:
            pass      # 监听失败不影响主流程，激活窗口时还有指纹兜底

    def _on_desktop_changed(self, _path=""):
        """桌面目录变动：防抖 400ms 后静默重扫（避免拖拽时反复重建）。"""
        self._watch_timer.start()

    def _check_desktop_changed(self):
        """窗口重新激活时的兜底：指纹变了就静默重扫一次。"""
        try:
            if scanner.fingerprint() != self._scan_fp:
                self.rescan(silent=True, force=False)
        except Exception:
            pass

    def rebuild_nav(self):
        cats = [c for c in self.cfg.categories()
                if c not in icons.HIDDEN_CATEGORIES]
        counts = {PSEUDO_ALL: len(self.all_items),
                  PSEUDO_DESKTOP: sum(1 for it in self.all_items
                                      if getattr(it, "level", 0) == 0)}
        for c in cats:
            counts[c] = sum(1 for it in self.all_items if it.category == c)
        self.nav.rebuild(cats, icons.RAIL_LABEL, counts)
        self.nav.set_current(self._current_cat)
        self.nav.set_group_open(
            bool(self.cfg.data.get("sidebar_group", True)), animated=False)

    def _select_category(self, name):
        """分类只有左侧导航一个入口（原顶部胶囊条已移除）。"""
        self.nav.set_current(name)
        self._on_category_changed(name)

    def _new_category(self, parent=None):
        """弹窗新建分类（入口收在「设置 → 分类规则」里）。"""
        name, ok = QInputDialog.getText(parent or self, "新建分类", "分类名称：")
        if ok and name.strip():
            return self.create_category(name.strip())
        return False

    def create_category(self, name):
        """按名称新建分类并跳转到该分类；成功返回 True。"""
        name = (name or "").strip()
        if not name or not self.cfg.add_category(name):
            return False
        self.rebuild_nav()
        self._select_category(name)   # 跳转到新分类（空态 + 提示）
        self.toast.show_message("已创建分类「%s」" % name)
        return True

    def _nav_counts(self):
        counts = {PSEUDO_ALL: len(self.all_items),
                  PSEUDO_DESKTOP: sum(1 for it in self.all_items
                                      if getattr(it, "level", 0) == 0)}
        for c in self.cfg.categories():
            counts[c] = sum(1 for it in self.all_items if it.category == c)
        return counts

    # ---------------- 软件内文件夹浏览 ----------------
    def _folder_name(self):
        if not self._folder_stack:
            return ""
        p = self._folder_stack[-1]
        return os.path.basename(p.rstrip("\\/")) or p

    def _folder_crumb_html(self):
        """面包屑：中间层级可点击跳回；层级过深时只显示最后三层。"""
        names = [os.path.basename(p.rstrip("\\/")) or p
                 for p in self._folder_stack]
        idxs = list(range(len(names)))
        lead = ""
        if len(idxs) > 3:
            idxs = idxs[-3:]
            lead = "\u2026"
        dim = self._tokens.get("TEXT2", "#8a8a90")
        sep = '<span style="color:%s">&nbsp;\u203a&nbsp;</span>' % dim
        last = idxs[-1]
        parts = []
        for i in idxs:
            name = names[i]
            if i == last:
                label = escape(name[:25] + "\u2026" if len(name) > 26 else name)
                parts.append(label)
            else:
                label = escape(name[:13] + "\u2026" if len(name) > 14 else name)
                parts.append('<a href="%d" style="color:%s; '
                             'text-decoration:none">%s</a>' % (i, dim, label))
        if lead:
            parts.insert(0, '<span style="color:%s">%s</span>' % (dim, lead))
        return sep.join(parts)

    def _on_crumb_clicked(self, href):
        """点面包屑中的某一级：直接回退到该层。"""
        try:
            idx = int(href)
        except (TypeError, ValueError):
            return
        if 0 <= idx < len(self._folder_stack) - 1:
            del self._folder_stack[idx + 1:]
            self._reload_folder()
            self.refresh_grid(animate=True)
            self.grid.scrollToTop()

    def _reload_folder(self):
        self._folder_listing = (scanner.list_dir(self._folder_stack[-1])
                                if self._folder_stack else [])

    def enter_folder(self, path):
        """在软件内进入文件夹（双击文件夹图标 / 右键「打开文件夹」）。"""
        path = os.path.normpath(path) if path else ""
        if not path or not os.path.isdir(path):
            return
        if self._folder_stack and os.path.normcase(path) == \
                os.path.normcase(self._folder_stack[-1]):
            return
        self._folder_stack.append(path)
        self._reload_folder()
        self.refresh_grid(animate=True)
        self.grid.scrollToTop()

    def folder_back(self):
        """返回上一层；已在最外层时回到分类根视图。"""
        if not self._folder_stack:
            return
        self._folder_stack.pop()
        self._reload_folder()
        self.refresh_grid(animate=True)
        self.grid.scrollToTop()

    def exit_folder_view(self):
        """丢弃文件夹钻取状态，回到当前分类根视图。"""
        if not self._folder_stack:
            return False
        self._folder_stack = []
        self._folder_listing = []
        return True

    def activate_item(self, item):
        """双击 / 右键「打开」：文件夹进入软件内二级视图，其余照旧启动。"""
        if item is None:
            return
        if item.type == "folder":
            self.enter_folder(item.path)
        else:
            self.launch(item)

    def _search_items(self, pool, query):
        """按匹配度过滤 + 排序（原文 / 全拼 / 首拼），同分按使用频率。"""
        scored = []
        for it in pool:
            s = search_index.score(query, it.name)
            if s > 0:
                scored.append((s, it))
        scored.sort(key=lambda p: (-p[0],
                                   -self.cfg.usage_count(p[1].key),
                                   p[1].name.lower()))
        return [it for _, it in scored]

    def refresh_grid(self, animate=False):
        cur = self._current_cat
        q = self.search.text().strip()
        in_folder = bool(self._folder_stack)
        crumb = ""
        if in_folder:
            items = list(self._folder_listing)
            if q:
                items = self._search_items(items, q)
                empty_tip = f"这个文件夹里没有匹配「{q}」的项目\n支持拼音首字母，如 wyyyy"
            else:
                empty_tip = "这个文件夹是空的\n双击文件夹可再往里进一层"
            title = self._folder_name()
            crumb = self._folder_crumb_html()
        elif q:
            items = self._search_items(self.all_items, q)
            title = "搜索结果"
            empty_tip = (f"没有匹配「{q}」的应用\n"
                         "支持拼音首字母，例如 wyyyy → 网易云音乐")
        elif cur == PSEUDO_DESKTOP:
            items = [it for it in self.all_items if getattr(it, "level", 0) == 0]
            title, empty_tip = "桌面", "桌面上还没有任何图标"
        elif cur == PSEUDO_ALL:
            items = list(self.all_items)
            title, empty_tip = "全部", ""
        else:
            items = [it for it in self.all_items if it.category == cur]
            title = cur
            empty_tip = "这里空空如也\n在图标上右键即可归类到这里"
        # 文件夹视图保持「文件夹在前 + 名称」的资源管理器顺序，不按使用频率打乱；
        # 搜索结果已由 _search_items 按匹配度排好，不能再被使用频率覆盖
        if not in_folder and not q:
            # 收藏（置顶）最前，其次按启动次数、名称
            items.sort(key=lambda it: (
                0 if self.cfg.is_pinned(it.key) else 1,
                self.cfg.pinned_rank(it.key),
                -self.cfg.usage_count(it.key),
                it.name.lower()))

        shown = crumb or title
        self._section_base_text = shown
        title_changed = shown != self.section_title.text()
        self.section_title.setTextFormat(
            Qt.RichText if crumb else Qt.PlainText)
        self.section_title.setText(shown)
        self._update_selection_hint()
        self.section_icon.setPixmap(
            self._section_pixmap(title, q, "文件夹" if in_folder else cur))
        self.btn_back.setVisible(in_folder)
        self.section_title.setToolTip(
            self._folder_stack[-1] if in_folder else "")
        if title_changed:
            self._animate_section()

        # sig 带上顺序，使用频率变化后必须按新顺序重建
        sig = (cur, tuple(self._folder_stack), q, len(items),
               tuple(it.key for it in items))
        if sig == self._grid_sig:
            return
        self._grid_sig = sig
        self._grid_delegate.clear_hover()   # 内容重建时重置悬停态

        # 复用已有 item（含图标）：先从视图摘下放进常驻池，再按需取回
        while self.grid.count():
            lw = self.grid.takeItem(0)
            key = lw.data(Qt.ItemDataRole.UserRole + 1)
            if key:
                self._item_pool[key] = lw
        self._grid_items.clear()

        self.grid.setUpdatesEnabled(False)
        self._update_empty_state(title, empty_tip, bool(items))
        for it in items:
            lw = self._item_pool.get(it.key)
            if lw is None:
                lw = QListWidgetItem(it.name)
                lw.setData(Qt.ItemDataRole.UserRole, it)
                lw.setData(Qt.ItemDataRole.UserRole + 1, it.key)
                lw.setSizeHint(QSize(getattr(self, "_cell_w",
                                             GridDelegate.CARD_W),
                                     self._card_h()))
                lw.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            else:
                lw.setData(Qt.UserRole, it)
                if lw.text() != it.name:
                    lw.setText(it.name)
            lw.setData(Qt.ItemDataRole.UserRole + 2, it.category)
            thumb = self._thumb_icons.get(it.key)
            cached = thumb or self.icon_cache.get(it.key)
            if cached is None and it.type == "folder":
                cached = self.icon_for(it)   # 文件夹图标是矢量绘制，直接给
            # 委托据此给封面描一道极淡的边（纯白截图否则看不出边界）
            lw.setData(Qt.ItemDataRole.UserRole + 3, thumb is not None)
            # 收藏（置顶）标记：委托在卡片右上角画一颗星
            lw.setData(Qt.ItemDataRole.UserRole + 4,
                       self.cfg.is_pinned(it.key))
            if cached is not None:
                lw.setIcon(cached)
            else:
                lw.setIcon(icons.placeholder_icon(self._tokens["TEXT2"]))
                self._enqueue_icon(it)
            self._request_thumb(it)
            lw.setForeground(QBrush(qcolor(self._tokens["GRID_TEXT"])))
            self.grid.addItem(lw)
            self._grid_items[it.key] = lw
        # 池中不再属于当前视图的条目直接丢弃，避免长期运行后累积
        valid = {it.key for it in self.all_items}
        valid.update(it.key for it in self._folder_listing)
        for stale in [k for k in self._item_pool if k not in valid]:
            del self._item_pool[stale]
        self.grid.setUpdatesEnabled(True)
        self._apply_grid_metrics()
        if animate:
            self._fade_in_grid()

    def _update_selection_hint(self):
        """多选时在区块标题后追加「已选 N」，让批量操作有明确反馈。"""
        base = getattr(self, "_section_base_text", "")
        if not base or self._folder_stack:
            return
        n = len(self.grid.selectedItems())
        text = f"{base}  ·  已选 {n}" if n > 1 else base
        if self.section_title.text() != text:
            self.section_title.setText(text)

    def _selected_items(self):
        out = []
        for lw in self.grid.selectedItems():
            it = lw.data(Qt.UserRole)
            if it is not None:
                out.append(it)
        return out

    def _update_empty_state(self, title, tip, has_items):
        """空态：大号分类图标 + 标题 + 提示文字，整体视口居中。"""
        host = self.empty_host
        host.setGeometry(self.grid.viewport().rect())
        visible = bool(tip) and not has_items
        host.setVisible(visible)
        if visible:
            host.raise_()
            self.empty_title.setText(title)
            self.empty_label.setText(tip)
            color = self._tokens["NAV_TEXT"]
            ic = icons.cat_icon(title, color) or icons.folder_icon(color)
            pm = ic.pixmap(128, 128)
            pm.setDevicePixelRatio(2.0)
            self.empty_icon.setPixmap(pm)

    def _section_pixmap(self, title, query, cat):
        color = self._tokens["NAV_TEXT"]
        if query:
            ic = line_icon("search", color, 18)
        else:
            key = {PSEUDO_ALL: "全部", PSEUDO_DESKTOP: "桌面"}.get(cat, cat)
            ic = icons.cat_icon(key, color) or icons.folder_icon(color)
        pm = ic.pixmap(48, 48)
        pm.setDevicePixelRatio(2.0)
        return pm

    def _animate_section(self):
        """区块标题切换：淡入 + 轻微上移，结束时立刻摘除特效。"""
        if not self.isVisible():
            return
        old = getattr(self, "_section_anim", None)
        if old is not None:
            stop_anim(old)
            self.section_head.setGraphicsEffect(None)
        eff = QGraphicsOpacityEffect(self.section_head)
        eff.setOpacity(0.15)
        self.section_head.setGraphicsEffect(eff)
        base_y = self.section_head.y()

        def _set(v):
            eff.setOpacity(v)
            self.section_head.move(self.section_head.x(),
                                   base_y + int(round((1.0 - v) * 8)))

        def _done():
            if getattr(self, "_section_anim", None) is anim:
                self.section_head.setGraphicsEffect(None)
                self.section_head.move(self.section_head.x(), base_y)
                self._section_anim = None
        anim = animate_value(self, 0.15, 1.0, 200, _set, on_end=_done)
        self._section_anim = anim

    def _fade_in_grid(self):
        """页面切换淡入：仅在可见且条目不多时执行，结束后立刻移除特效。"""
        if not self.isVisible() or self.grid.count() > 150:
            return
        old = getattr(self, "_grid_anim", None)
        if old is not None:
            stop_anim(old)
            self.grid.setGraphicsEffect(None)
            self._grid_anim = None
        eff = QGraphicsOpacityEffect(self.grid)
        eff.setOpacity(0.30)
        self.grid.setGraphicsEffect(eff)

        def _done():
            if self._grid_anim is anim:
                self.grid.setGraphicsEffect(None)
                self._grid_anim = None
        anim = animate_value(self, 0.30, 1.0, 180, eff.setOpacity,
                             on_end=_done)
        self._grid_anim = anim

    # ---------------- 图标：异步分批加载 ----------------
    def _enqueue_icon(self, item):
        if item.key in self._icon_pending:
            return
        self._icon_pending.add(item.key)
        self._icon_queue.append(item)
        if not self._icon_timer.isActive():
            self._icon_timer.start()

    def _drain_icons(self):
        if not self._icon_queue:
            self._icon_timer.stop()
            return
        batch = self._icon_queue[:6]
        del self._icon_queue[:6]
        for it in batch:
            self._icon_pending.discard(it.key)
            ic = self.icon_for(it)
            lw = self._grid_items.get(it.key)
            if lw is not None and lw.listWidget() is self.grid:
                lw.setData(Qt.ItemDataRole.UserRole + 3,
                           it.key in self._thumb_icons)
                lw.setIcon(ic)

    def icon_for(self, item):
        if item.type == "folder":
            return icons.folder_icon(self._tokens["GRID_TEXT"])
        thumb = self._thumb_icons.get(item.key)
        if thumb is not None:
            return thumb
        return icons.icon_for_item(item, self.icon_cache)

    # ---------------- 图片 / 视频封面 ----------------
    def _request_thumb(self, item):
        """媒体文件排队生成封面（磁盘缓存命中时 <10ms，未命中在后台线程解码）。"""
        if thumbnails.media_kind(item.path) is None:
            return
        if item.key in self._thumb_icons or item.key in self._thumb_pending:
            return
        if item.key in self._thumb_failed:
            return
        if self._thumb_worker is None:
            # 不挂到窗口下：退出时窗口销毁子对象，运行中的 QThread 会被强行删除
            self._thumb_worker = thumbnails.ThumbWorker()
            self._thumb_worker.ready.connect(self._on_thumb_ready)
        self._thumb_pending.add(item.key)
        self._thumb_worker.request(item.key, item.path, thumbnails.THUMB_PX)

    def _on_thumb_ready(self, key, img):
        self._thumb_pending.discard(key)
        if img is None or img.isNull():
            self._thumb_failed.add(key)     # 保留系统文件图标，不再重试
            return
        px = self._thumb_px or thumbnails.THUMB_PX
        if img.width() > px:                # 缓存是 320px，进内存前先缩到显示尺寸
            img = img.scaled(px, px, Qt.KeepAspectRatio,
                             Qt.SmoothTransformation)
        icon = QIcon(QPixmap.fromImage(img))
        self._thumb_icons[key] = icon
        self._thumb_icons.move_to_end(key)
        while len(self._thumb_icons) > self._thumb_cap:
            self._thumb_icons.popitem(last=False)
        lw = self._grid_items.get(key)
        if lw is not None and lw.listWidget() is self.grid:
            lw.setData(Qt.ItemDataRole.UserRole + 3, True)
            lw.setIcon(icon)       # 委托纹理缓存带 cacheKey，会自动重画

    def _thumb_need_px(self):
        """封面在界面上真正需要的像素（GPU 纹理 1.05×DPR 与普通路径 2× 取大）。"""
        dpr = 1.0
        try:
            dpr = float(self.grid.viewport().devicePixelRatioF() or 1.0)
        except Exception:
            pass
        need = int(round(self._icon_size * max(2.0, 1.05 * dpr)))
        return max(96, min(thumbnails.THUMB_PX, need))

    def _drop_thumbs_for_resize(self, new_need):
        """图标调大后旧封面不够清晰：清掉缓存的 QIcon，按新尺寸重取。

        磁盘缓存里仍是 320px 原图，重取几乎是纯 IO，不会重新解码视频。
        """
        if new_need <= self._thumb_px + 8:
            return False
        self._thumb_px = new_need
        if not self._thumb_icons and not self._thumb_pending:
            return False
        self._thumb_icons.clear()
        self._thumb_pending.clear()
        self._grid_sig = None
        return True

    # ---------------- 操作 ----------------
    def launch(self, item):
        if item:
            QDesktopServices.openUrl(QUrl.fromLocalFile(item.path))
            self._note_usage(item)

    # ---------------- 使用频率 ----------------
    def _note_usage(self, item):
        """启动一次 → 使用次数 +1（用于「按使用频率排序」）。"""
        self.cfg.bump_usage(item.key)
        self._grid_dirty = True            # 下次面板激活/重开时按新频率重排

    def _resort_if_dirty(self):
        """使用频率变化后按新顺序重排（不打断当前交互，等面板重新激活）。"""
        if not getattr(self, "_grid_dirty", False):
            return
        self._grid_dirty = False
        self._grid_sig = None
        self.refresh_grid(animate=False)

    def _assign(self, item, category):
        self.cfg.set_manual(item.key, category)
        classifier.classify(item, self.cfg)
        self._grid_sig = None
        self.rebuild_nav()
        self.refresh_grid(animate=True)
        self.toast.show_message("「%s」已归类到 %s" % (item.name[:12], category))

    def _restore_auto(self, item):
        self.cfg.clear_manual(item.key)
        classifier.classify(item, self.cfg)
        self._grid_sig = None
        self.rebuild_nav()
        self.refresh_grid(animate=True)
        self.toast.show_message("已恢复自动分类")

    # ---------------- 批量整理 ----------------
    def _after_bulk_change(self):
        self._grid_sig = None
        self.rebuild_nav()
        self.refresh_grid(animate=True)

    def _assign_many(self, items, category):
        """批量归到同一分类（右键菜单 / 拖到侧栏共用），只写配置不碰文件。"""
        items = [it for it in items if it is not None]
        if not items:
            return
        if category not in self.cfg.categories():
            self.cfg.add_category(category)
        self.cfg.set_manual_many({it.key: category for it in items})
        for it in items:
            classifier.classify(it, self.cfg)
        self._after_bulk_change()
        if len(items) == 1:
            self.toast.show_message(
                "「%s」已归类到 %s" % (items[0].name[:12], category))
        else:
            self.toast.show_message(
                "已将 %d 项归类到 %s" % (len(items), category), 2200)

    def _restore_auto_many(self, items):
        items = [it for it in items if it is not None]
        if not items:
            return
        n = self.cfg.clear_manual_many([it.key for it in items])
        for it in items:
            classifier.classify(it, self.cfg)
        self._after_bulk_change()
        self.toast.show_message(
            ("已恢复 %d 项的自动分类" % n) if n else "这些项目本来就是自动分类",
            2200)

    def _on_nav_drop_items(self, category, keys):
        """把网格选中项拖到侧栏分类上松手。"""
        wanted = set(keys or [])
        items = [it for it in self.all_items if it.key in wanted]
        if not items:
            self.toast.show_message("这些项目不在桌面范围内，无法归类", 2200)
            return
        if category == PSEUDO_ALL:
            self._restore_auto_many(items)
        else:
            self._assign_many(items, category)

    def _toggle_pin(self, items):
        """收藏（置顶）/ 取消收藏：批量时按「只要有一个未收藏就全部收藏」。"""
        items = [it for it in items if it is not None]
        if not items:
            return
        keys = [it.key for it in items]
        pin = any(not self.cfg.is_pinned(k) for k in keys)
        self.cfg.set_pinned_many(keys, pin)
        self._grid_sig = None
        self.refresh_grid(animate=False)
        # 重排后保持这批复选，方便继续操作
        for k in keys:
            lw = self._grid_items.get(k)
            if lw is not None:
                lw.setSelected(True)
        if pin:
            self.toast.show_message(
                ("已收藏「%s」" % items[0].name[:12]) if len(items) == 1
                else ("已收藏 %d 项，置顶显示" % len(items)), 2000)
        else:
            self.toast.show_message(
                ("已取消收藏「%s」" % items[0].name[:12]) if len(items) == 1
                else ("已取消收藏 %d 项" % len(items)), 2000)

    # ---------------- 右键菜单 ----------------
    def _style_menu(self, menu):
        """圆角菜单去黑角的兜底：QSS 圆角外的四个角必须靠「无边框 +
        半透明背景」透出去。生产路径上的菜单已是 RoundedMenu（构造即设好），
        这里负责覆盖「日后新增但忘了用 RoundedMenu」的子菜单。
        子菜单是独立顶层窗口，必须递归处理。"""
        menu.setWindowFlags(menu.windowFlags()
                            | Qt.FramelessWindowHint
                            | Qt.NoDropShadowWindowHint)
        menu.setAttribute(Qt.WA_TranslucentBackground)
        subs = []
        for a in menu.actions():
            s = a.menu()
            if s is not None:
                subs.append(s)
                self._style_menu(s)
        # 持有子菜单包装引用：PySide 偶发包装失效/GC 会连带删 C++ 对象
        menu._styledSubs = subs

    def _menu_exec(self, menu, pos):
        """弹出菜单（不做窗口级淡入）。

        窗口级淡入靠 setWindowOpacity 动画实现，而圆角菜单是「分层 + 逐像素
        透明」窗口：一旦叠加 windowOpacity 动画（Qt 自带的 UI_FadeMenu 与
        本函数原来各挂了一个），Windows 会退回常量 alpha 合成，丢失逐像素
        透明——四个圆角在淡入过程中发黑，子菜单还会卡在中途半透明（实测
        卡在 0.60）。菜单容器已改为瞬时显示，淡入整体取消。"""
        self._style_menu(menu)
        return menu.exec(pos)

    def _grid_menu(self, pos):
        lw = self.grid.itemAt(pos)
        if not lw or not (lw.flags() & Qt.ItemIsEnabled):
            return self._blank_menu(pos)
        it = lw.data(Qt.UserRole)
        # 右键落在多选范围外：先切成只选它，避免「删除」误伤其他选中项
        if not lw.isSelected():
            self.grid.clearSelection()
            lw.setSelected(True)
            self.grid.setCurrentItem(lw)
        selected = self._selected_items()
        if len(selected) > 1:
            return self._batch_menu(pos, selected)

        menu = RoundedMenu("", self)
        is_folder = it.type == "folder"
        in_folder = bool(self._folder_stack)

        act_open = menu.addAction("打开文件夹" if is_folder else "启动")
        menu.addSeparator()
        act_loc = menu.addAction("在资源管理器中打开" if is_folder
                                 else "打开文件位置")
        cat_menu = act_newcat = act_auto = act_pin = None
        if not in_folder:
            # 文件夹内部条目没有分类归属，归类/恢复自动分类不适用
            menu.addSeparator()
            # 显式构造器带父对象：addMenu(str) 的返回值存在 PySide 所有权
            # 缺陷（包装被 GC 时会连带删掉 C++ 子菜单）
            cat_menu = RoundedMenu("归类到…", menu)
            menu.addMenu(cat_menu)
            for cat in self._nav_visible_categories():
                if cat == "未分类":
                    continue
                a = cat_menu.addAction(
                    ("✓  " if cat == it.category else "") + cat)
                a.triggered.connect(
                    lambda checked=False, c=cat: self._assign(it, c))
            cat_menu.addSeparator()
            act_newcat = cat_menu.addAction("新建分类并归入…")
            act_auto = menu.addAction("恢复自动分类")
            act_pin = menu.addAction(
                "取消收藏（置顶）" if self.cfg.is_pinned(it.key)
                else "收藏（置顶）")

        menu.addSeparator()
        act_del = menu.addAction("删除")

        chosen = self._menu_exec(menu, self.grid.viewport().mapToGlobal(pos))
        if chosen == act_open:
            self.activate_item(it)
        elif chosen == act_loc:
            if is_folder:
                QDesktopServices.openUrl(QUrl.fromLocalFile(it.path))
            else:
                self._open_location(it)
        elif act_newcat is not None and chosen == act_newcat:
            name, ok = QInputDialog.getText(self, "新建分类", "分类名称：")
            if ok and name.strip() and self.cfg.add_category(name):
                self._assign(it, name.strip())
        elif act_auto is not None and chosen == act_auto \
                and self.cfg.manual_of(it.key):
            self._restore_auto(it)
        elif act_pin is not None and chosen == act_pin:
            self._toggle_pin([it])
        elif chosen == act_del:
            self._delete_item(it)

    def _batch_menu(self, pos, items):
        """多选右键：归类 / 收藏 / 删除 N 项。"""
        menu = RoundedMenu("", self)
        head = menu.addAction("已选 %d 项" % len(items))
        head.setEnabled(False)
        in_folder = bool(self._folder_stack)
        cat_menu = act_newcat = act_auto = act_pin = None
        if not in_folder:
            menu.addSeparator()
            cat_menu = RoundedMenu("归类到…", menu)
            menu.addMenu(cat_menu)
            for cat in self._nav_visible_categories():
                if cat == "未分类":
                    continue
                a = cat_menu.addAction(cat)
                a.triggered.connect(
                    lambda checked=False, c=cat: self._assign_many(items, c))
            cat_menu.addSeparator()
            act_newcat = cat_menu.addAction("新建分类并归入…")
            act_auto = menu.addAction("恢复自动分类")
            all_pinned = all(self.cfg.is_pinned(it.key) for it in items)
            act_pin = menu.addAction("取消收藏（置顶）" if all_pinned
                                     else "收藏（置顶）")
        menu.addSeparator()
        act_del = menu.addAction("删除 %d 项" % len(items))

        chosen = self._menu_exec(menu, self.grid.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if act_newcat is not None and chosen == act_newcat:
            name, ok = QInputDialog.getText(self, "新建分类", "分类名称：")
            if ok and name.strip() and self.cfg.add_category(name):
                self._assign_many(items, name.strip())
        elif act_auto is not None and chosen == act_auto:
            self._restore_auto_many(items)
        elif act_pin is not None and chosen == act_pin:
            self._toggle_pin(items)
        elif chosen == act_del:
            self._delete_items(items)

    def _new_root_dir(self):
        """根视图下新建的目标目录：用户桌面（desktop_dirs 第一项）。"""
        dirs = scanner.desktop_dirs()
        return dirs[0] if dirs else os.path.expanduser("~")

    def _blank_menu(self, pos):
        """网格空白处右键：新建文件夹 / 文本文档 / Word / Excel + 刷新。

        根视图建在用户桌面，文件夹浏览视图建在当前目录。"""
        menu = RoundedMenu("", self)
        new_menu = RoundedMenu("新建", menu)   # 显式带父，规避 addMenu(str) 所有权缺陷
        menu.addMenu(new_menu)
        acts = {}
        for kind, label in scanner.NEW_KINDS:
            acts[kind] = new_menu.addAction(label)
        menu.addSeparator()
        act_select = menu.addAction("全选（Ctrl+A）")
        act_refresh = menu.addAction("刷新")
        target = self._folder_stack[-1] if self._folder_stack \
            else self._new_root_dir()
        chosen = self._menu_exec(menu, self.grid.viewport().mapToGlobal(pos))
        kind = next((k for k, a in acts.items() if a == chosen), None)
        if kind:
            self._create_new(target, kind)
        elif chosen == act_select:
            self.grid.selectAll()
            self._update_selection_hint()
        elif chosen == act_refresh:
            self.rescan(silent=False, force=True)
            if self._folder_stack:
                self._reload_folder()
                self._grid_sig = None
                self.refresh_grid()
            self.toast.show_message("已刷新")

    def _create_new(self, directory, kind):
        """执行新建并同步视图：文件夹视图重读当前层，桌面交给重扫。"""
        try:
            path = scanner.create_new_item(directory, kind)
        except Exception as e:
            self.toast.show_message("新建失败：目录可能不可写（%s）" % e,
                                    2600)
            return
        self.toast.show_message("已新建「%s」" % os.path.basename(path))
        if self._folder_stack:
            self._reload_folder()
            self._grid_sig = None
            self.refresh_grid()
        self.rescan(silent=True, force=False)

    def _open_location(self, it):
        try:
            if it.type == "shortcut" and it.target and os.path.exists(it.target):
                QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(it.target)))
            else:
                subprocess.Popen(["explorer", "/select,", os.path.normpath(it.path)])
        except Exception:
            pass

    def _delete_item(self, it):
        """右键「删除」：把条目对应的真实文件/文件夹移入回收站并同步界面。

        快捷方式(.lnk/.url)只删快捷方式本身，不动其指向的目标——
        与资源管理器行为一致。"""
        return self._delete_items([it])

    def _delete_items(self, items):
        """批量删除（多选 / 体检共用）：一次确认、一次回收站调用。"""
        items = [it for it in (items or []) if it is not None]
        if not items:
            return False
        gone = [it for it in items
                if not os.path.exists(it.path) and not os.path.islink(it.path)]
        if gone:
            self.toast.show_message(
                ("「%s」已不存在，已跳过" % gone[0].name) if len(gone) == 1
                else ("有 %d 个文件已不存在，已跳过" % len(gone)), 2400)
            items = [it for it in items if it not in gone]
        blocked = [it for it in items if scanner.path_is_protected(it.path)]
        if blocked:
            self.toast.show_message(
                ("「%s」受保护，不能删除" % blocked[0].name)
                if len(blocked) == 1
                else ("有 %d 个系统路径受保护，已跳过" % len(blocked)), 2400)
            items = [it for it in items if it not in blocked]
        if not items:
            return False

        if len(items) == 1:
            it = items[0]
            if it.type == "folder":
                msg = (f"确定删除文件夹「{it.name}」吗？\n"
                       "整个文件夹（含全部内容）将移入回收站，可在回收站还原。")
            else:
                msg = f"确定删除「{it.name}」吗？\n文件将移入回收站，可在回收站还原。"
        else:
            folders = sum(1 for it in items if it.type == "folder")
            msg = f"确定删除选中的 {len(items)} 项吗？\n"
            if folders:
                msg += f"其中 {folders} 个文件夹会连同内部内容一起删除。\n"
            msg += "全部移入回收站，可在回收站还原。"
        if QMessageBox.question(self, "删除", msg,
                                QMessageBox.Yes | QMessageBox.No) \
                != QMessageBox.Yes:
            return False
        try:
            hwnd = int(self.winId())
        except Exception:
            hwnd = 0
        if not scanner.recycle_to_bin([it.path for it in items], hwnd):
            self.toast.show_message("删除失败：文件可能被占用或被系统拦截",
                                    2600)
            return False
        # 配置同步：清掉这些条目的手动归类、使用计数与收藏
        self.cfg.forget_items([it.key for it in items])
        # 界面即时同步：先从列表摘除，不等指纹检测
        for it in items:
            try:
                self.all_items.remove(it)
            except ValueError:
                pass
            self._item_pool.pop(it.key, None)
            self._grid_items.pop(it.key, None)
        self.rebuild_nav()
        self._grid_sig = None
        if self._folder_stack:
            # 正在文件夹视图：目录内容变了，重读当前层
            self._reload_folder()
        self.refresh_grid()
        self.toast.show_message(
            ("已删除「%s」" % items[0].name) if len(items) == 1
            else ("已将 %d 项移入回收站" % len(items)), 2200)
        # 桌面顶层兜底（指纹变化才重建；面板里删的文件也会触发系统监听）
        self.rescan(silent=True, force=False)
        return True

    def _nav_visible_categories(self):
        return [c for c in self.cfg.categories()
                if c not in icons.HIDDEN_CATEGORIES]

    def _cat_menu_at(self, cat, global_pos):
        if cat in (PSEUDO_ALL, PSEUDO_DESKTOP, "__section__"):
            return
        menu = RoundedMenu("", self)
        if cat in SPECIAL_CATEGORIES:
            info = menu.addAction("内置分类，不可修改")
            info.setEnabled(False)
            self._menu_exec(menu, global_pos)
            return
        act_open = menu.addAction("查看该分类")
        menu.addSeparator()
        act_ren = menu.addAction("重命名分类")
        act_up = menu.addAction("上移")
        act_down = menu.addAction("下移")
        menu.addSeparator()
        act_del = menu.addAction("删除分类")

        chosen = self._menu_exec(menu, global_pos)
        if chosen == act_ren:
            name, ok = QInputDialog.getText(self, "重命名分类", "新名称：", text=cat)
            if ok and name.strip() and self.cfg.rename_category(cat, name.strip()):
                self._reclassify_all()
                self.toast.show_message("已重命名为「%s」" % name.strip())
        elif chosen == act_up or chosen == act_down:
            delta = -1 if chosen == act_up else 1
            if self.cfg.reorder_category(cat, delta):
                self._reclassify_all()
        elif chosen == act_open:
            self._select_category(cat)
        elif chosen == act_del:
            ret = QMessageBox.question(
                self, "删除分类",
                f"确定删除分类「{cat}」吗？\n属于它的图标将回到自动分类结果（关键词规则一并删除）。",
                QMessageBox.Yes | QMessageBox.No)
            if ret == QMessageBox.Yes:
                self.cfg.delete_category(cat)
                self._reclassify_all()
                self.toast.show_message("已删除分类「%s」" % cat)

    def _reclassify_all(self):
        for it in self.all_items:
            classifier.classify(it, self.cfg)
        # 当前分类被重命名/删除后回落到「全部」，避免停留在空视图
        if self._current_cat not in (PSEUDO_ALL, PSEUDO_DESKTOP) \
                and self._current_cat not in self.cfg.categories():
            self._current_cat = PSEUDO_ALL
        self._grid_sig = None
        self.rebuild_nav()
        self.refresh_grid(animate=True)

    def _open_rules(self):
        RulesDialog(self.cfg, self, on_saved=self._on_rules_saved).exec()

    def _on_rules_saved(self):
        self._reclassify_all()
        self.toast.show_message("分类规则已保存")

    # ---------------- 设置 ----------------
    def _open_settings(self):
        if self._settings_dialog is None:
            self._settings_dialog = SettingsDialog(self, self.cfg)
        else:
            self._settings_dialog.refresh()
        self._settings_dialog.exec()

    # ---------------- 桌面体检 ----------------
    def _open_health(self):
        HealthDialog(self).exec()

    def build_health_report(self):
        """体检数据：只看桌面第一层（文件夹里的东西由用户自己管理）。

        - 失效：快捷方式有解析出的目标，但目标已不存在
        - 久未使用：从未通过 Tidy 启动过时回退到快捷方式文件的修改时间
        - 重复：多个条目解析到同一个目标路径
        """
        root = [it for it in self.all_items
                if getattr(it, "level", 0) == 0]
        invalid = [it for it in root
                   if it.type == "shortcut" and it.target
                   and not os.path.exists(it.target)]
        invalid_ids = {id(it) for it in invalid}

        now = time.time()
        unused = []
        for it in root:
            if id(it) in invalid_ids or it.type == "folder":
                continue
            if self.cfg.is_pinned(it.key):   # 收藏的不建议清理
                continue
            last = self.cfg.last_used(it.key)
            if last is None:
                try:
                    last = os.path.getmtime(it.path)
                except OSError:
                    continue
            days = int((now - last) // 86400)
            if days >= HEALTH_UNUSED_DAYS:
                unused.append((it, days))
        unused.sort(key=lambda pair: -pair[1])

        groups = {}
        for it in root:
            if it.type == "folder" or id(it) in invalid_ids:
                continue
            target = (it.target or "").strip().lower()
            if target:
                groups.setdefault(target, []).append(it)
        duplicates = []
        for members in groups.values():
            if len(members) < 2:
                continue
            members.sort(key=lambda it: it.name.lower())
            for it in members[1:]:
                duplicates.append((it, len(members) - 1))
        return {"invalid": invalid, "unused": unused,
                "duplicates": duplicates}

    def _card_h(self):
        return self._icon_size + GridDelegate.BASE_H + self._row_gap

    def _apply_icon_size(self, px, persist=True):
        """图标尺寸：卡片高度、网格单元与纹理缓存一起更新。"""
        px = self.cfg.set_icon_size(px) if persist else \
            Config.clamp_icon(px)
        if px == self._icon_size:
            return
        self._icon_size = px
        self.grid.setIconSize(QSize(px, px))
        self._grid_delegate.set_icon_size(px)
        # 调大图标后旧封面分辨率不够：清掉并按新尺寸重取（磁盘缓存仍在）
        dropped = self._drop_thumbs_for_resize(self._thumb_need_px())
        self._relayout_cards()
        if dropped:
            self.refresh_grid()

    def _apply_row_gap(self, px, persist=True):
        """行间距：只改卡片高度，不动图标尺寸与纹理缓存。"""
        px = self.cfg.set_row_gap(px) if persist else Config.clamp_gap(px)
        if px == self._row_gap:
            return
        self._row_gap = px
        self._grid_delegate.set_row_gap(px)
        self._relayout_cards()

    def _apply_col_gap(self, px, persist=True):
        """左右间距：重算列数与列宽（卡片随间距自适应）。"""
        px = self.cfg.set_col_gap(px) if persist else \
            Config.clamp_col_gap(px)
        if px == self._col_gap:
            return
        self._col_gap = px
        self._relayout_cards()

    def _relayout_cards(self):
        # 单元格尺寸变化：清掉尺寸缓存后强制重排一次
        self._cell_w = None
        self._cell_h = None
        self._grid_sig = None
        self._apply_grid_metrics()
        self.grid.doItemsLayout()
        self.empty_host.setGeometry(self.grid.viewport().rect())

    def _set_gpu(self, on):
        on = bool(on)
        self._gpu_accel = on
        self.cfg.set_gpu_accel(on)
        self._grid_delegate.set_gpu(on)
        if on:
            info = render.gpu_info()
            tail = ("（%s）" % info["renderer"]) if info["available"] else ""
            self.toast.show_message("GPU 渲染加速已开启" + tail, 2200)
        else:
            self.toast.show_message("GPU 渲染加速已关闭", 1800)

    def _set_pause_in_game(self, on):
        on = bool(on)
        self.cfg.set_pause_in_game(on)
        if getattr(self, "trigger", None) is not None:
            self.trigger.set_pause_in_game(on)
        self.toast.show_message(
            "游戏 / 全屏视频时暂停边缘按钮已%s" % ("开启" if on else "关闭"),
            2200)
        if self._settings_dialog is not None:
            self._settings_dialog.refresh()

    # ---------------- 自动更新 ----------------
    def _stop_update_workers(self):
        """退出时给检查/下载线程一点收尾时间（它们不持有窗口对象）。"""
        for attr in ("_update_worker", "_download_worker"):
            w = getattr(self, attr, None)
            if w is None:
                continue
            try:
                if w.isRunning():
                    w.wait(2000)
            except RuntimeError:
                pass

    def _auto_check_update(self):
        """启动后台检查：默认每 12 小时最多一次，同一版本「稍后」后 3 天内不再弹。"""
        if os.environ.get("TIDY_NO_UPDATE"):
            return
        if not bool(self.cfg.data.get("auto_update", True)):
            return
        try:
            last = float(self.cfg.data.get("last_update_check") or 0)
        except (TypeError, ValueError):
            last = 0.0
        if time.time() - last < 12 * 3600:
            return
        self._check_updates(manual=False)

    def _check_updates(self, manual=True):
        """检查 GitHub 是否有新版本（后台线程，界面不卡）。"""
        w = self._update_worker
        if w is not None and w.isRunning():
            if manual:
                self.toast.show_message("正在检查更新，请稍候…", 1600)
            return
        if manual:
            self.toast.show_message("正在检查更新…", 2200)
        worker = _UpdateWorker()
        worker.done.connect(
            lambda info, err, m=manual: self._on_update_result(info, err, m))
        self._update_worker = worker
        worker.start()

    def _on_update_result(self, info, error, manual):
        worker, self._update_worker = self._update_worker, None
        if worker is not None:
            worker.deleteLater()
        if error:
            if manual:
                self.toast.show_message("检查更新失败：%s" % error, 3600)
            return
        now = int(time.time())
        self.cfg.data["last_update_check"] = now
        self.cfg.save()
        if info is None:
            if manual:
                self.toast.show_message(
                    "已是最新版本 %s" % version.version_text(), 2200)
            return
        if not manual:
            # 自动检查：用户点过「稍后」的同一个版本，3 天内不再打扰
            skip = self.cfg.data.get("update_skip") or {}
            try:
                skipped_at = int(skip.get("at") or 0)
            except (TypeError, ValueError):
                skipped_at = 0
            if skip.get("version") == info.version \
                    and now - skipped_at < 3 * 86400:
                return
        self._show_update_dialog(info)

    def _dismiss_update(self, info):
        self.cfg.data["update_skip"] = {"version": info.version,
                                        "at": int(time.time())}
        self.cfg.save()

    def _open_update_page(self, info):
        QDesktopServices.openUrl(QUrl(info.url or updater.RELEASES_URL))
        self._dismiss_update(info)
        self.toast.show_message("已在浏览器打开下载页面", 2200)

    def _show_update_dialog(self, info):
        if self._update_dialog is not None:
            try:
                self._update_dialog.close()
            except Exception:
                pass
        dlg = UpdateDialog(self, info)
        self._update_dialog = dlg
        dlg.finished.connect(lambda _=0: setattr(self, "_update_dialog", None))
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _can_auto_install(self, info):
        """自动更新只在「打包成 exe + Release 带 exe 资产」时可用。"""
        return bool(getattr(sys, "frozen", False) and info.asset_url)

    def _install_update(self, info):
        """下载更新包 → 交给 PowerShell 脚本等待退出后替换并重启。"""
        if not self._can_auto_install(info):
            self._open_update_page(info)
            return
        if self._download_worker is not None and self._download_worker.isRunning():
            return
        name = info.asset_name or "Tidy.exe"
        dest = os.path.join(tempfile.gettempdir(), "TidyUpdate",
                            os.path.basename(name))
        dlg = self._update_dialog
        if dlg is not None:
            dlg.set_busy(True, "正在下载更新包…")
        worker = _DownloadWorker(info.asset_url, dest)
        worker.progress.connect(
            lambda d, t: dlg and dlg.set_progress(d, t))
        worker.finished_ok.connect(
            lambda path: self._on_update_downloaded(path, info))
        worker.failed.connect(lambda msg: self._on_update_failed(msg))
        self._download_worker = worker
        worker.start()

    def _on_update_failed(self, msg):
        worker, self._download_worker = self._download_worker, None
        if worker is not None:
            worker.deleteLater()
        dlg = self._update_dialog
        if dlg is not None:
            dlg.set_busy(False, "下载失败：%s" % msg)
        self.toast.show_message("更新包下载失败：%s" % msg, 4000)

    def _on_update_downloaded(self, path, info):
        worker, self._download_worker = self._download_worker, None
        if worker is not None:
            worker.deleteLater()
        try:
            if os.path.getsize(path) < 1024 * 1024:
                raise updater.UpdateError("更新包不完整（文件过小）")
            updater.install_and_restart(path, sys.executable, os.getpid())
        except Exception as e:
            dlg = self._update_dialog
            if dlg is not None:
                dlg.set_busy(False, "自动更新失败：%s，请手动下载" % e)
            self.toast.show_message("自动更新失败：%s" % e, 4200)
            return
        dlg = self._update_dialog
        if dlg is not None:
            dlg.set_busy(True, "正在重启完成更新…")
        self._dismiss_update(info)
        QTimer.singleShot(600, QApplication.quit)

    # ---------------- 语音唤醒 ----------------
    def _start_wake(self):
        """后台常驻唤醒监听：面板隐藏/最小化时仍然工作。"""
        if not self.cfg.wake_enabled():
            return
        import voice as voice_mod
        if self._wake_worker is not None and self._wake_worker.isRunning():
            return
        if not voice_mod.wake_supported():
            return
        w = voice_mod.WakeWorker(self.cfg.wake_word(), cfg=self.cfg,
                                 parent=self)
        w.woke.connect(self._on_wake)
        w.state.connect(self._on_wake_state)
        self._wake_worker = w
        w.start()

    def _stop_wake(self, wait_ms=1500):
        w, self._wake_worker = self._wake_worker, None
        if w is None:
            return
        try:
            w.requestInterruption()
            w.wait(wait_ms)
            w.release()            # 丢掉识别器，模型才能真的被卸载
        except RuntimeError:
            pass
        w.deleteLater()
        # 唤醒被关闭时顺手卸载 Vosk 模型（约 40MB）；临时让出麦克风不卸
        if not self.cfg.wake_enabled():
            try:
                import voice as voice_mod
                voice_mod.release_wake_model()
            except Exception:
                pass

    def _on_wake_state(self, state):
        if state in ("listening", "stopped"):
            return
        if self.isVisible():
            self.toast.show_message("语音唤醒不可用：%s" % state, 3600)

    def _set_wake_enabled(self, on):
        on = bool(on)
        import voice as voice_mod
        if on and not voice_mod.wake_supported():
            self.cfg.set_wake_enabled(False)
            self.toast.show_message(
                "语音唤醒需要 vosk、pyaudio 与中文识别模型", 3600)
            return False
        self.cfg.set_wake_enabled(on)
        if on:
            self.toast.show_message(
                "语音唤醒已开启：说「%s」" % self.cfg.wake_word(), 2400)
            self._start_wake()
        else:
            self._stop_wake()
            self.toast.show_message("语音唤醒已关闭", 1800)
        return True

    def _set_wake_word(self, word):
        word = self.cfg.set_wake_word(word)
        if self._wake_worker is not None:
            self._wake_worker.set_wake_word(word)
        return word

    def _wake_match(self, text):
        import voice as voice_mod
        names = [it.name for it in self.all_items]
        score, name = voice_mod.best_match(text, "", names,
                                           aliases=self._voice_aliases())
        if name and score >= voice_mod.MATCH_THRESHOLD:
            return name, score
        return None, 0.0

    def _launch_by_name(self, name):
        for it in self.all_items:
            if it.name == name:
                self.launch(it)
                return

    def _show_wake_card(self, title, text):
        if self._wake_card is None:
            self._wake_card = WakeCard(self)
            self._wake_card.opened.connect(self._show_from_tray)
        self._wake_card.show_wake(title, text)

    def _on_wake(self, wake_word, command):
        """唤醒命中：面板在后台 → 顶部 mini 卡片；在前台 → 轻提示。"""
        cmd = (command or "").strip()
        target = self._wake_match(cmd)[0] if cmd else None
        foreground = self.isVisible() and not self.isMinimized()
        if foreground:
            if target:
                self.toast.show_message("正在打开 %s" % target, 2200)
                QTimer.singleShot(120, lambda n=target: self._launch_by_name(n))
            else:
                self.toast.show_message("已唤醒「%s」" % wake_word, 2000)
            return
        if target:
            self._show_wake_card("正在打开 %s" % target, cmd or "点击打开面板")
            QTimer.singleShot(260, lambda n=target: self._launch_by_name(n))
        else:
            title = "没找到「%s」" % cmd if cmd else "已唤醒「%s」" % wake_word
            self._show_wake_card(title, "点击打开面板")

    # ---------------- 自启 ----------------
    def _toggle_autostart(self, checked):
        """返回是否写入成功（设置页据此回滚开关状态）。"""
        ok = bool(autostart.set_enabled(checked))
        if ok:
            self.toast.show_message(
                "开机自启已%s" % ("开启" if checked else "关闭"))
        else:
            self.toast.show_message("开机自启设置失败，可能被系统策略拦截",
                                    2600)
        return ok

    # ---------------- 主题 ----------------
    def _set_theme(self, name):
        if name not in THEMES:
            return
        self._theme_name = name
        self._tokens = theme_tokens(name)
        self.cfg.data["theme"] = name
        self.cfg.save()
        QApplication.instance().setStyleSheet(
            build_qss(name, self._font_stack))
        self._apply_tokens_to_widgets()
        self._grid_sig = None
        self.refresh_grid()
        if self._settings_dialog is not None:
            self._settings_dialog.refresh()
        self.toast.show_message("主题已切换：%s" % name)

    # ---------------- 显示 / 托盘 ----------------
    def _show_from_tray(self):
        if self._restore_if_minimized():
            return
        if self.isVisible():
            self.raise_()
            self.activateWindow()
        else:
            self.show_animated()

    def closeEvent(self, event):
        self._save_geometry()
        if self.tray.isVisible():
            event.ignore()
            self.hide()
            self.trigger.set_active(False)   # 面板关闭 → 边缘箭头恢复待命
            if not self._tray_tip_shown:
                self._tray_tip_shown = True
            self.tray.showMessage(
                "Tidy", "面板已关闭，鼠标靠近屏幕%s可再次唤出。" %
                TRIGGER_EDGES[self.cfg.trigger_edge()],
                QSystemTrayIcon.Information, 3000)
        else:
            self._stop_thumb_worker()
            event.accept()
