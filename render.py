# -*- coding: utf-8 -*-
"""渲染/显卡能力探测，供设置里的「GPU 渲染加速」显示真实状态。

背景（为什么不做 QOpenGLWidget 视口）：
本应用是「无框 + 半透明 + 圆角」窗口，实测把网格视口换成 QOpenGLWidget
后，GL 表面无法与半透明顶层窗口做透明合成（区域会被清成不透明黑底），
因此 GPU 加速不通过替换视口实现，而是降低每帧提交给合成器的绘制量：

- 图标按设备像素预缩放为纹理并复用，悬停帧不再重复缩放；
- 悬停动画只重绘发生变化的卡片矩形（局部重绘）；
- 动画 tick 间隔对齐主屏刷新率（见 ui_main._anim_interval）。

窗口本体的合成由 Windows 桌面窗口管理器（DWM）在显卡上完成，
本模块只负责探测并展示这块显卡的信息与 OpenGL 支持情况。
"""
import ctypes
import sys

from PySide6.QtGui import QOffscreenSurface, QOpenGLContext

_GL_VENDOR = 0x1F00
_GL_RENDERER = 0x1F01
_GL_VERSION = 0x1F02

_INFO_CACHE = {}


def _gl_string(gl, name):
    try:
        b = gl.glGetString(name)
    except Exception:
        return ""
    if not b:
        return ""
    try:
        return b.decode("utf-8", "ignore")
    except Exception:
        return ""


def gpu_info():
    """探测显卡：返回 {available, vendor, renderer, version}，结果进程内缓存。

    需要 QGuiApplication 已创建（探测要初始化平台插件）。
    只创建一次离屏上下文，失败即判定不可用，不抛异常、不影响主窗口绘制。
    """
    if _INFO_CACHE:
        return _INFO_CACHE
    info = {"available": False, "vendor": "", "renderer": "", "version": ""}
    # 离屏/最小平台（自检、无头环境）没有 GL 实现，直接判定不可用，
    # 避免创建上下文时在日志里留下驱动告警。
    try:
        from PySide6.QtGui import QGuiApplication
        plat = QGuiApplication.platformName() or ""
        if plat in ("offscreen", "minimal"):
            _INFO_CACHE.update(info)
            return _INFO_CACHE
    except Exception:
        pass
    ctx = None
    surf = None
    try:
        ctx = QOpenGLContext()
        if ctx.create() and ctx.isValid():
            surf = QOffscreenSurface()
            surf.setFormat(ctx.format())
            surf.create()
            if surf.isValid() and ctx.makeCurrent(surf):
                if sys.platform == "win32":
                    gl = ctypes.windll.opengl32
                    gl.glGetString.restype = ctypes.c_char_p
                    info["vendor"] = _gl_string(gl, _GL_VENDOR)
                    info["renderer"] = _gl_string(gl, _GL_RENDERER)
                    info["version"] = _gl_string(gl, _GL_VERSION)
                info["available"] = bool(info["renderer"])
                ctx.doneCurrent()
    except Exception:
        info["available"] = False
    finally:
        try:
            if surf is not None:
                surf.destroy()
        except Exception:
            pass
    _INFO_CACHE.update(info)
    return _INFO_CACHE


def clear_info_cache():
    _INFO_CACHE.clear()


def gpu_summary():
    """设置面板用的一行显卡状态文案。"""
    info = gpu_info()
    if not info["available"]:
        return "未检测到可用的 OpenGL 设备（纹理缓存与局部重绘仍然生效）"
    name = info["renderer"] or "未知显卡"
    ver = info["version"].split(" ")[0] if info["version"] else ""
    return "显卡：%s%s" % (name, "（OpenGL %s）" % ver if ver else "")
