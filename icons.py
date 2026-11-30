# -*- coding: utf-8 -*-
"""图标系统：Windows 256px 高清图标提取 + Material 线条风界面图标。

设计规范（参考 YouTube / Material Design）：
- 分类图标 = 单色线条，描边圆头圆角，随主题着色
- 激活态由调用方换色重取（缓存的 key 是 类别+颜色）
- 品牌标识 = 深色圆角方块 + 白色字母 T + 三条递减短条（Tidy）
"""
import ctypes
import math
import os

from PySide6.QtCore import QPointF, QRectF, Qt, QFileInfo
from PySide6.QtGui import (QBrush, QColor, QFont, QIcon,
                           QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap)
from PySide6.QtWidgets import QFileIconProvider

import config

_shell32 = ctypes.windll.shell32
_shell32.SHDefExtractIconW.argtypes = [
    ctypes.c_wchar_p, ctypes.c_int, ctypes.c_uint,
    ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint]
_shell32.SHDefExtractIconW.restype = ctypes.HRESULT

_provider = None


def _file_provider():
    """QFileIconProvider 必须在 QApplication 之后创建，否则取不到系统图标。"""
    global _provider
    if _provider is None:
        _provider = QFileIconProvider()
    return _provider


_painted_cache = {}   # (kind, color) -> QIcon

# 品牌深色（Logo / 托盘专用，不随主题变）——与 Tidy.ico 底板同色
BRAND_DARK = "#17232b"
BRAND = "#10a37f"
BRAND_RED = "#ff2d2d"   # 旧品牌色（保留兼容，勿用于新界面）

# 图标提取尺寸：网格显示 58px，二倍屏约 116px，128 足够清晰且比 256 快
ICON_PX = 128


def extract_big_icon(path, px=ICON_PX):
    """提取指定尺寸高清图标（默认 128px，失败回退 256px）；失败返回 None。"""
    if not path or not os.path.exists(path):
        return None
    for size_px in ((px, 256) if px != 256 else (256,)):
        try:
            hicon = ctypes.c_void_p()
            size = (size_px << 16) | size_px   # 高字=大图标尺寸
            rc = _shell32.SHDefExtractIconW(path, 0, 0, ctypes.byref(hicon), None, size)
            if rc != 0 or not hicon.value:
                continue
            from PySide6.QtGui import QImage
            img = QImage.fromHICON(int(hicon.value))
            ctypes.windll.user32.DestroyIcon(hicon)
            if img.isNull():
                continue
            return QIcon(QPixmap.fromImage(img))
        except Exception:
            continue
    return None


def generic_app_icon(color="#8a8a90"):
    """通用应用图标兜底：避免目标已卸载的快捷方式出现空白格子。"""
    key = ("__generic_app", color)
    ic = _painted_cache.get(key)
    if ic is not None:
        return ic
    pm = QPixmap(128, 128)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(2.0)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    c = QColor(color)
    c.setAlpha(38)
    p.setPen(Qt.NoPen)
    p.setBrush(c)
    p.drawRoundedRect(QRectF(8, 8, 48, 48), 13, 13)
    p.setBrush(Qt.NoBrush)
    p.setPen(_pen(color, 3.0))
    p.drawRoundedRect(QRectF(17, 19, 30, 26), 6, 6)
    p.drawLine(QPointF(17, 27), QPointF(47, 27))
    p.end()
    ic = QIcon(pm)
    _painted_cache[key] = ic
    return ic


def icon_for_item(item, jumbo_cache):
    """条目图标：高清提取 → 系统图标兜底 → 通用图标兜底，结果缓存。"""
    key = item.key
    ic = jumbo_cache.get(key)
    if ic is not None:
        return ic

    sources = []
    if item.type == "shortcut" and item.target and os.path.exists(item.target):
        sources.append(item.target)
    if item.type == "url" and item.icon_file and os.path.exists(item.icon_file):
        sources.append(item.icon_file)
    sources.append(item.path)   # 目标失效时仍尝试解析 .lnk 自身的图标

    ic = None
    for src in sources:
        ic = extract_big_icon(src)
        if ic is not None:
            break
    if ic is None:
        provider = _file_provider()
        for src in sources:
            if not src or not os.path.exists(src):
                continue
            guess = provider.icon(QFileInfo(src))
            if not guess.isNull():
                ic = guess
                break
    if ic is None:
        ic = generic_app_icon()
    jumbo_cache[key] = ic
    return ic


def placeholder_icon(color="#8a8a90", size=64):
    """异步加载图标时的骨架占位：半透明圆角方块 + 内层描边。"""
    key = ("__placeholder", color, size)
    ic = _painted_cache.get(key)
    if ic is not None:
        return ic
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(2.0)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    c = QColor(color)
    c.setAlpha(28)
    p.setPen(Qt.NoPen)
    p.setBrush(c)
    p.drawRoundedRect(QRectF(4, 4, size - 8, size - 8), size * 0.26, size * 0.26)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(color), 2.0))
    p.drawRoundedRect(QRectF(size * 0.3, size * 0.3, size * 0.4, size * 0.4),
                      size * 0.09, size * 0.09)
    p.end()
    ic = QIcon(pm)
    _painted_cache[key] = ic
    return ic


# ================= 界面图标：Lucide（ISC 开源许可，可商用） =================
# 所有界面/分类图标统一取自 Lucide 图标库（24px 网格、2px 圆角笔画），
# 本地 assets/ui/icons/*.svg，运行时按主题色替换 currentColor 后渲染，
# 不依赖网络，也便于打包。缺失时回落到下方的手绘线条实现。

def ui_icon_dir():
    return os.path.join(config.resource_dir(), "assets", "ui", "icons")


_svg_src = {}        # name -> svg 源码（None = 不存在）
_svg_pix = {}        # (name, color, px) -> QPixmap


def svg_source(name):
    if not name:
        return None
    if name not in _svg_src:
        path = os.path.join(ui_icon_dir(), name + ".svg")
        try:
            with open(path, "r", encoding="utf-8") as fh:
                _svg_src[name] = fh.read()
        except OSError:
            _svg_src[name] = None
    return _svg_src[name]


def svg_pixmap(name, color, px=128):
    """把 svg 的 currentColor 换成主题色并渲染为 px×px 位图（缓存）。"""
    if not name:
        return None
    key = (name, color, px)
    if key in _svg_pix:
        return _svg_pix[key]
    src = svg_source(name)
    pm = None
    if src:
        try:
            from PySide6.QtCore import QByteArray
            from PySide6.QtSvg import QSvgRenderer
            data = QByteArray(src.replace("currentColor", color)
                              .encode("utf-8"))
            renderer = QSvgRenderer(data)
            if renderer.isValid():
                pm = QPixmap(px, px)
                pm.fill(Qt.transparent)
                p = QPainter(pm)
                p.setRenderHint(QPainter.Antialiasing)
                renderer.render(p, QRectF(0, 0, px, px))
                p.end()
        except Exception:
            pm = None
    _svg_pix[key] = pm
    return pm


def svg_icon(name, color, px=128):
    pm = svg_pixmap(name, color, px)
    return None if pm is None else QIcon(pm)


# 分类 → Lucide 图标名
CAT_SVG = {
    "全部": "layout-grid",
    "桌面": "monitor",
    "游戏": "gamepad-2",
    "社交聊天": "message-circle",
    "浏览器": "globe",
    "开发工具": "square-terminal",
    "办公学习": "book-open",
    "影音娱乐": "music",
    "系统工具": "settings",
    "其他工具": "package",
    "视频": "monitor",
    "图片": "image",
    "特殊文件": "file-text",
    "未分类": "circle-help",
    "文件夹": "folder",
}


# ================= 线条图标绘制（手绘回落） =================

def _canvas(size=48):
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(2.0)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    return pm, p


def _pen(color, width=3.2):
    pen = QPen(QColor(color), width)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    return pen


def _g_game(p, c):
    """游戏手柄：轮廓机身 + 十字键 + 双按钮点。"""
    p.setPen(_pen(c))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(6, 15, 36, 19), 9, 9)
    p.drawLine(QPointF(14, 21.5), QPointF(14, 28.5))
    p.drawLine(QPointF(10.5, 25), QPointF(17.5, 25))
    p.setBrush(QColor(c))
    p.setPen(Qt.NoPen)
    p.drawEllipse(QPointF(31, 22), 1.7, 1.7)
    p.drawEllipse(QPointF(36, 26.5), 1.7, 1.7)


def _g_chat(p, c):
    """聊天气泡：圆角气泡 + 尾巴 + 三点。"""
    p.setPen(_pen(c))
    p.setBrush(Qt.NoBrush)
    path = QPainterPath()
    path.addRoundedRect(QRectF(6, 9, 36, 24), 10, 10)
    path.moveTo(16, 33)
    path.lineTo(11, 40)
    path.lineTo(23, 33)
    p.drawPath(path)
    p.setBrush(QColor(c))
    p.setPen(Qt.NoPen)
    for x in (16, 24, 32):
        p.drawEllipse(QPointF(x, 21), 1.8, 1.8)


def _g_globe(p, c):
    """地球：外圆 + 赤道线 + 经线椭圆。"""
    p.setPen(_pen(c))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QPointF(24, 24), 17, 17)
    p.drawLine(QPointF(7, 24), QPointF(41, 24))
    p.drawEllipse(QPointF(24, 24), 8, 17)


def _g_terminal(p, c):
    """终端：圆角窗口 + >_ 提示符。"""
    p.setPen(_pen(c))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(5, 8, 38, 32), 7, 7)
    path = QPainterPath()
    path.moveTo(13, 18)
    path.lineTo(20, 24)
    path.lineTo(13, 30)
    p.drawPath(path)
    p.drawLine(QPointF(25, 30), QPointF(34, 30))


def _g_book(p, c):
    """书本：封面轮廓 + 书脊 + 书签。"""
    p.setPen(_pen(c))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(8, 7, 32, 34), 5, 5)
    p.drawLine(QPointF(15, 7), QPointF(15, 41))
    path = QPainterPath()
    path.moveTo(29, 7)
    path.lineTo(29, 17)
    path.lineTo(33, 14)
    path.lineTo(37, 17)
    path.lineTo(37, 7)
    p.drawPath(path)


def _g_gear(p, c):
    """齿轮：外圆 + 内孔 + 八向短齿。"""
    p.setPen(_pen(c))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QPointF(24, 24), 11, 11)
    p.drawEllipse(QPointF(24, 24), 4.5, 4.5)
    for i in range(8):
        a = math.radians(i * 45)
        p.drawLine(QPointF(24 + 14 * math.cos(a), 24 + 14 * math.sin(a)),
                   QPointF(24 + 18.5 * math.cos(a), 24 + 18.5 * math.sin(a)))


def _g_box(p, c):
    """工具箱：箱体 + 提手 + 中缝。"""
    p.setPen(_pen(c))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(5, 16, 38, 24), 5, 5)
    p.drawLine(QPointF(5, 24), QPointF(43, 24))
    path = QPainterPath()
    path.moveTo(18, 16)
    path.lineTo(18, 10)
    path.lineTo(30, 10)
    path.lineTo(30, 16)
    p.drawPath(path)


def _g_music(p, c):
    """影音娱乐：音符（非视频主题）。"""
    p.setPen(_pen(c))
    p.setBrush(Qt.NoBrush)
    p.drawLine(QPointF(15, 11), QPointF(15, 32))
    p.drawLine(QPointF(35, 7), QPointF(35, 28))
    p.drawLine(QPointF(15, 11), QPointF(35, 7))
    p.setBrush(QColor(c))
    p.setPen(Qt.NoPen)
    p.drawEllipse(QPointF(11.5, 32), 4.2, 3.2)
    p.drawEllipse(QPointF(31.5, 28), 4.2, 3.2)


def _g_screen(p, c):
    """视频：显示器轮廓（非视频主题）。"""
    p.setPen(_pen(c))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(5, 8, 38, 26), 6, 6)
    p.drawLine(QPointF(24, 34), QPointF(24, 39))
    p.drawLine(QPointF(15, 39), QPointF(33, 39))


def _g_image(p, c):
    """图片：相框 + 太阳点 + 山形折线。"""
    p.setPen(_pen(c))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(5, 8, 38, 32), 7, 7)
    p.setBrush(QColor(c))
    p.setPen(Qt.NoPen)
    p.drawEllipse(QPointF(33, 17), 2.6, 2.6)
    p.setPen(_pen(c))
    path = QPainterPath()
    path.moveTo(11, 33)
    path.lineTo(20, 23)
    path.lineTo(26, 29)
    path.lineTo(31, 24)
    path.lineTo(37, 30)
    p.drawPath(path)


def _g_doc(p, c):
    """文档：折角纸 + 文字行。"""
    p.setPen(_pen(c))
    p.setBrush(Qt.NoBrush)
    path = QPainterPath()
    path.moveTo(12, 6)
    path.lineTo(28, 6)
    path.lineTo(37, 15)
    path.lineTo(37, 42)
    path.lineTo(12, 42)
    path.closeSubpath()
    p.drawPath(path)
    path2 = QPainterPath()
    path2.moveTo(28, 6)
    path2.lineTo(28, 15)
    path2.lineTo(37, 15)
    p.drawPath(path2)
    p.drawLine(QPointF(18, 25), QPointF(31, 25))
    p.drawLine(QPointF(18, 31), QPointF(31, 31))


def _g_question(p, c):
    """问号圆牌。"""
    p.setPen(_pen(c))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QPointF(24, 24), 17, 17)
    f = QFont("Microsoft YaHei UI", 17, QFont.DemiBold)
    p.setFont(f)
    p.drawText(QRectF(0, 1, 48, 48), Qt.AlignCenter, "?")


def _g_grid(p, c):
    """网格视图（全部）：四个圆角小方块。"""
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(c))
    for x in (7, 26):
        for y in (7, 26):
            p.drawRoundedRect(QRectF(x, y, 15, 15), 4.5, 4.5)


_DRAWERS = {
    "全部": _g_grid,
    "桌面": _g_screen,
    "游戏": _g_game, "社交聊天": _g_chat, "浏览器": _g_globe,
    "开发工具": _g_terminal, "办公学习": _g_book,
    "影音娱乐": _g_music, "系统工具": _g_gear, "其他工具": _g_box,
    "视频": _g_screen, "图片": _g_image,
    "特殊文件": _g_doc, "未分类": _g_question,
}

# 导航栏标签（参考图为通栏全名：Music / Gaming 等，不再缩写）
RAIL_LABEL = {
    "全部": "全部", "桌面": "桌面", "游戏": "游戏", "社交聊天": "社交聊天",
    "浏览器": "浏览器", "开发工具": "开发工具", "办公学习": "办公学习",
    "影音娱乐": "影音娱乐", "系统工具": "系统工具", "其他工具": "其他工具",
    "视频": "视频", "图片": "图片", "文件夹": "文件夹",
    "特殊文件": "特殊文件", "未分类": "未分类",
}

# 隐藏的分类（当前为空；视频类仅改用非视频主题图标，分类照常展示）
HIDDEN_CATEGORIES = set()


def cat_icon(category, color="#f1f1f1"):
    """分类图标：优先 Lucide SVG（随主题着色），缺失时回落到手绘线条。"""
    key = ("__cat_svg", category, color)
    ic = _painted_cache.get(key)
    if ic is not None:
        return ic
    svg_name = CAT_SVG.get(category)
    if svg_name:
        ic = svg_icon(svg_name, color, 128)
        if ic is not None:
            _painted_cache[key] = ic
            return ic
    drawer = _DRAWERS.get(category)
    if drawer is None:
        return None  # 自定义分类由调用方按主题色绘制文件夹图标
    pm, p = _canvas()
    drawer(p, color)
    p.end()
    ic = QIcon(pm)
    _painted_cache[(category, color)] = ic
    return ic


def folder_icon(color="#f1f1f1"):
    """文件夹图标：Lucide folder（线条，随主题色）。"""
    key = ("__folder_svg", color)
    ic = _painted_cache.get(key)
    if ic is not None:
        return ic
    ic = svg_icon("folder", color, 128)
    if ic is not None:
        _painted_cache[key] = ic
        return ic
    # 回落：扁平实心文件夹
    pm, p = _canvas()
    c = QColor(color)
    p.setPen(Qt.NoPen)
    p.setBrush(c)
    tab = QPainterPath()
    tab.addRoundedRect(QRectF(5, 10, 22, 12), 4, 4)
    body = QPainterPath()
    body.addRoundedRect(QRectF(5, 14, 38, 28), 5, 5)
    p.drawPath(body.united(tab))
    # 前板：明度错开一层，制造层次
    front = QColor(color)
    if c.lightnessF() > 0.5:
        front.setHslF(front.hslHueF(), front.hslSaturationF(),
                      max(0.0, front.lightnessF() - 0.13))
    else:
        front.setHslF(front.hslHueF(), front.hslSaturationF(),
                      min(1.0, front.lightnessF() + 0.10))
    p.setBrush(front)
    p.drawRoundedRect(QRectF(5, 19, 38, 23), 5, 5)
    p.end()
    ic = QIcon(pm)
    _painted_cache[key] = ic
    return ic


_app_icon_cache = None
# 应用图标（深色 squircle + 白色 T + 三条递减短条）：assets/Tidy.ico
# 兼容回退：旧「收纳软件图标.ico」→ 自绘品牌标识
APP_ICON_FILE = os.path.join(config.resource_dir(), "assets", "Tidy.ico")
APP_ICON_FILE_LEGACY = os.path.join(config.resource_dir(),
                                    "收纳软件图标.ico")


def _resolve_app_icon_file():
    if os.path.isfile(APP_ICON_FILE):
        return APP_ICON_FILE
    return APP_ICON_FILE_LEGACY


def app_icon():
    """应用图标：加载 Tidy ICO；缺失/损坏时回退自绘品牌标识。"""
    global _app_icon_cache
    if _app_icon_cache is None:
        ic = QIcon(_resolve_app_icon_file())
        if ic.isNull():
            ic = logo_icon(64, BRAND_DARK)
        _app_icon_cache = ic
    return _app_icon_cache


def logo_icon(size=48, accent=BRAND_DARK):
    """品牌标识「Tidy」：深色圆角方块 + 白色字母 T + 右侧三条递减短条。

    与 assets/Tidy.ico 同一造型与配色，仅作 ICO 缺失时的回退；
    母版直接按比例绘制，任意尺寸复用（16px 下短条仍可辨认）。
    """
    key = ("__logo", size, accent)
    ic = _painted_cache.get(key)
    if ic is not None:
        return ic
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(2.0)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    s = size
    p.setPen(Qt.NoPen)
    # 深色底板（与 Tidy.ico 同色 #17232b）
    p.setBrush(QColor(accent))
    p.drawRoundedRect(QRectF(2, 2, s - 4, s - 4), s * 0.26, s * 0.26)
    white = QColor("#ffffff")
    # 字母 T：横杠 + 竖笔
    p.setBrush(white)
    p.drawRoundedRect(QRectF(s * 0.26, s * 0.28, s * 0.36, s * 0.11),
                      s * 0.055, s * 0.055)
    p.drawRoundedRect(QRectF(s * 0.385, s * 0.28, s * 0.11, s * 0.44),
                      s * 0.05, s * 0.05)
    # 右侧三条递减短条（表达「整理 / 清单」）
    for i, w in enumerate((0.15, 0.115, 0.08)):
        p.drawRoundedRect(
            QRectF(s * 0.63, s * (0.455 + i * 0.105), s * w, s * 0.065),
            s * 0.033, s * 0.033)
    p.end()
    ic = QIcon(pm)
    _painted_cache[key] = ic
    return ic
