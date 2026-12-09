# -*- coding: utf-8 -*-
"""前台「游戏 / 全屏视频」检测。

以前只要前台窗口铺满整块屏幕就隐藏边缘按钮，浏览器 F11、IDE 全屏、
PPT 放映等普通全屏也会被误伤。这里只在这两类场景返回 active=True：

- 游戏：已知游戏进程 / 引擎窗口类 / 游戏安装目录，或 Windows 明确报告
  前台正在运行 D3D 全屏程序；
- 全屏视频：已知播放器进程，或浏览器全屏且标题指向视频网站 / 本地视频。

普通全屏（浏览器普通页面、资源管理器、Office、IDE、图片查看器等）
一律返回 False，边缘按钮保持可用。
"""
from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes
from dataclasses import dataclass

# ---------------------------------------------------------------- Win32 常量
GWL_STYLE = -16
WS_CAPTION = 0x00C00000
WS_POPUP = 0x80000000
MONITOR_DEFAULTTONEAREST = 2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# SHQueryUserNotificationState：前台正在运行 D3D 全屏程序
QUNS_RUNNING_D3D_FULL_SCREEN = 3

SHELL_CLASSES = {
    "progman", "workerw", "shell_traywnd", "shell_secondarytraywnd",
    "dv2controlhost", "windows.ui.core.corewindow",
}
SHELL_EXES = {"explorer.exe"}

# 已知视频播放器：全屏即视为「全屏视频」，不再看标题
VIDEO_EXES = {
    "vlc.exe", "vlc64.exe",
    "potplayer.exe", "potplayer64.exe", "potplayermini.exe",
    "potplayermini64.exe",
    "mpv.exe", "mpc-hc.exe", "mpc-hc64.exe", "mpc-be.exe", "mpc-be64.exe",
    "kmplayer.exe", "kmplayer64.exe", "gom.exe", "gomplayer.exe",
    "qqplayer.exe", "qqlive.exe", "iqiyi.exe", "youku.exe", "mgtv.exe",
    "qyclient.exe", "youkuclient.exe", "mangotv.exe",
    "bilibili.exe", "douyin.exe", "douyinlive.exe",
    "storm.exe", "xmp.exe", "thunderplayer.exe", "pplive.exe", "pptv.exe",
    "video.ui.exe", "microsoft.media.player.exe", "zunevideo.exe",
    "wmplayer.exe",
}

BROWSER_EXES = {
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe",
    "vivaldi.exe", "360se.exe", "360chrome.exe", "qqbrowser.exe",
    "sogouexplorer.exe", "maxthon.exe", "liebao.exe", "ucbrowser.exe",
}

# 浏览器全屏时，用标题判断是不是视频页（覆盖常见站点与本地文件）
VIDEO_TITLE_MARKERS = (
    "youtube", "bilibili", "哔哩哔哩", "netflix", "腾讯视频", "爱奇艺",
    "优酷", "芒果tv", "抖音", "douyin", "tiktok", "disney+", "hulu",
    "prime video", "hbo max", "hbomax", "twitch", "vimeo", "dailymotion",
    "搜狐视频", "乐视", "pptv", "虎牙", "斗鱼", "快手", "西瓜视频",
    "好看视频", "acfun", "a站",
)
VIDEO_EXTS = (
    ".mp4", ".mkv", ".webm", ".avi", ".mov", ".flv", ".wmv", ".m3u8",
    ".mpg", ".mpeg", ".rmvb", ".ts",
)

# 明确的游戏进程名（大小写不敏感；只列不会与普通软件重名的）
GAME_EXES = {
    "league of legends.exe", "valorant.exe", "cs2.exe", "csgo.exe",
    "dota2.exe", "pubg.exe", "tslgame.exe", "r5apex.exe",
    "apexlegends.exe", "overwatch.exe", "genshinimpact.exe", "yuanshen.exe",
    "starrail.exe", "zenlesszonezero.exe", "wow.exe", "diablo iv.exe",
    "minecraft.windows.exe", "eldenring.exe", "gta5.exe", "rdr2.exe",
    "cyberpunk2077.exe", "forzahorizon5.exe", "fh5.exe", "destiny2.exe",
    "warframe.x64.exe", "rainbowsix.exe", "r6siege.exe", "thefinals.exe",
    "deltaforce.exe", "narakabladepoint.exe", "blackmythwukong.exe",
    "b1-win64-shipping.exe",
}

# 游戏引擎 / 常见游戏的窗口类名（小写后做子串匹配）
GAME_CLASS_MARKERS = (
    "unitywndclass", "unrealwindow", "sdl_app", "valve001",
    "riotwindowclass", "rclient", "gamewindow", "d3dwindow",
    "tgawindow", "nwwindow",
)

# 游戏安装目录（路径统一转小写、反斜杠后做子串匹配）
GAME_PATH_MARKERS = (
    "\\steamapps\\common\\", "\\steamapps\\",
    "\\epic games\\", "\\gog games\\", "\\gog galaxy\\games\\",
    "\\riot games\\", "\\battle.net\\", "\\blizzard entertainment\\",
    "\\ubisoft game launcher\\games\\", "\\xboxgames\\",
    "\\wegameapps\\", "\\microsoft games\\", "\\itch.io\\",
    "\\\\.minecraft\\",
)

# 已知普通全屏程序：避免把无边框全屏误判成游戏
NON_GAME_EXES = {
    "explorer.exe", "applicationframehost.exe", "searchhost.exe",
    "shellexperiencehost.exe", "startmenuexperiencehost.exe",
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe",
    "vivaldi.exe", "360se.exe", "360chrome.exe", "qqbrowser.exe",
    "sogouexplorer.exe", "maxthon.exe", "liebao.exe", "ucbrowser.exe",
    "winword.exe", "excel.exe", "powerpnt.exe", "wps.exe", "et.exe",
    "wpp.exe", "acrobat.exe", "acrord32.exe", "foxitreader.exe",
    "sumatrapdf.exe", "photos.exe", "microsoft.photos.exe",
    "code.exe", "code - insiders.exe", "devenv.exe", "idea64.exe",
    "pycharm64.exe", "webstorm64.exe", "goland64.exe", "clion64.exe",
    "rider64.exe", "androidstudio64.exe", "notepad.exe", "notepad++.exe",
    "sublime_text.exe", "mstsc.exe", "teamviewer.exe", "anydesk.exe",
    "rustdesk.exe", "zoom.exe", "teams.exe", "ms-teams.exe",
    "wemeetapp.exe", "dingtalk.exe", "feishu.exe", "lark.exe", "skype.exe",
    "obs64.exe", "obs32.exe", "obs.exe", "vmware-vmx.exe",
    "virtualboxvm.exe", "virtualbox.exe", "qemu-system-x86_64.exe",
    "python.exe", "pythonw.exe", "tidy.exe", "gamebar.exe",
    "xboxgamebar.exe",
    # 游戏平台客户端本身不是游戏，避免全屏启动器被目录规则误判
    "steam.exe", "steamwebhelper.exe", "epicgameslauncher.exe",
    "battle.net.exe", "riotclientservices.exe", "wegame.exe",
    "galaxyclient.exe", "ubisoftconnect.exe", "xboxapp.exe",
}

NON_GAME_CLASSES = {
    "applicationframewindow", "screenclass", "pptview",
    "progman", "workerw",
}


@dataclass(frozen=True)
class WindowInfo:
    """前台窗口的最小快照（纯数据，便于单独测试分类逻辑）。"""

    hwnd: int = 0
    pid: int = 0
    exe: str = ""
    path: str = ""
    cls: str = ""
    title: str = ""
    rect: tuple = (0, 0, 0, 0)
    monitor: tuple = (0, 0, 0, 0)
    style: int = 0
    visible: bool = False
    minimized: bool = False
    maximized: bool = False
    quns: int = 0


@dataclass(frozen=True)
class ModeInfo:
    active: bool = False
    kind: str = ""          # "game" / "video" / ""
    reason: str = ""        # 调试用：命中原因


if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.GetWindowRect.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.GetClientRect.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetClientRect.restype = wintypes.BOOL
    _user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.GetWindowLongW.restype = ctypes.c_long
    _user32.GetClassNameW.argtypes = [
        wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [
        wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.IsZoomed.argtypes = [wintypes.HWND]
    _user32.IsZoomed.restype = wintypes.BOOL
    _user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.MonitorFromWindow.restype = wintypes.HANDLE
    _user32.GetMonitorInfoW.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p]
    _user32.GetMonitorInfoW.restype = wintypes.BOOL

    _shell32.SHQueryUserNotificationState.argtypes = [
        ctypes.POINTER(ctypes.c_int)]
    _shell32.SHQueryUserNotificationState.restype = ctypes.c_long

    _kernel32.OpenProcess.argtypes = [
        wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD)]
    _kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
else:
    _user32 = _shell32 = _kernel32 = None


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def _query_notification_state():
    """Windows 对「前台全屏程序」的判断；失败返回 0。"""
    if _shell32 is None:
        return 0
    state = ctypes.c_int(0)
    try:
        hr = _shell32.SHQueryUserNotificationState(ctypes.byref(state))
        return int(state.value) if hr == 0 else 0
    except Exception:
        return 0


def _process_path(pid):
    """用 QueryFullProcessImageNameW 取进程完整路径，避免额外依赖。"""
    if _kernel32 is None or pid <= 0:
        return ""
    handle = _kernel32.OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if _kernel32.QueryFullProcessImageNameW(
                handle, 0, buf, ctypes.byref(size)):
            return buf.value
    except Exception:
        pass
    finally:
        try:
            _kernel32.CloseHandle(handle)
        except Exception:
            pass
    return ""


def read_foreground():
    """读取当前前台窗口。任何一步失败都返回空快照，调用方按“非游戏”处理。"""
    if _user32 is None:
        return WindowInfo()
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return WindowInfo()

    pid = wintypes.DWORD(0)
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

    cls_buf = ctypes.create_unicode_buffer(256)
    _user32.GetClassNameW(hwnd, cls_buf, 256)
    title_len = max(0, min(511, int(_user32.GetWindowTextLengthW(hwnd))))
    title_buf = ctypes.create_unicode_buffer(title_len + 1)
    if title_len:
        _user32.GetWindowTextW(hwnd, title_buf, title_len + 1)

    rect = wintypes.RECT()
    _user32.GetWindowRect(hwnd, ctypes.byref(rect))

    monitor = (0, 0, 0, 0)
    try:
        hmon = _user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        if hmon:
            mi = _MONITORINFO()
            mi.cbSize = ctypes.sizeof(_MONITORINFO)
            if _user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                mr = mi.rcMonitor
                monitor = (mr.left, mr.top, mr.right, mr.bottom)
    except Exception:
        pass

    style = int(_user32.GetWindowLongW(hwnd, GWL_STYLE)) & 0xFFFFFFFF
    path = _process_path(pid.value)
    return WindowInfo(
        hwnd=int(hwnd),
        pid=int(pid.value),
        exe=os.path.basename(path).lower() if path else "",
        path=path,
        cls=cls_buf.value,
        title=title_buf.value,
        rect=(rect.left, rect.top, rect.right, rect.bottom),
        monitor=monitor,
        style=style,
        visible=bool(_user32.IsWindowVisible(hwnd)),
        minimized=bool(_user32.IsIconic(hwnd)),
        maximized=bool(_user32.IsZoomed(hwnd)),
        quns=_query_notification_state(),
    )


def is_fullscreen(info):
    """窗口是否覆盖所在显示器（不判断它是不是普通最大化窗口）。"""
    if not info.visible or info.minimized:
        return False
    ml, mt, mr, mb = info.monitor
    if mr <= ml or mb <= mt:
        return False
    left, top, right, bottom = info.rect
    if right <= left or bottom <= top:
        return False

    overlap_w = max(0, min(right, mr) - max(left, ml))
    overlap_h = max(0, min(bottom, mb) - max(top, mt))
    if overlap_w < (mr - ml) * 0.985:
        return False
    if overlap_h < (mb - mt) * 0.985:
        return False
    return True


def _video_reason(info):
    """命中全屏视频时返回原因，否则返回空串。"""
    exe = info.exe.lower()
    if exe in VIDEO_EXES:
        return "video-player:%s" % exe
    if exe in BROWSER_EXES:
        title = info.title.lower()
        for marker in VIDEO_TITLE_MARKERS:
            if marker in title:
                return "browser-video:%s" % marker
        if any(ext in title for ext in VIDEO_EXTS):
            return "browser-video-file"
    return ""


def _game_reason(info):
    """命中游戏时返回原因，否则返回空串。"""
    exe = info.exe.lower()
    cls = info.cls.lower()
    path = info.path.lower().replace("/", "\\")

    if exe in GAME_EXES:
        return "game-exe:%s" % exe
    for marker in GAME_CLASS_MARKERS:
        if marker in cls:
            return "game-class:%s" % marker
    for marker in GAME_PATH_MARKERS:
        if marker in path:
            return "game-path:%s" % marker
    if info.quns == QUNS_RUNNING_D3D_FULL_SCREEN:
        return "quns-d3d-fullscreen"
    return ""


def classify(info):
    """把窗口快照分类为游戏 / 视频 / 普通全屏。纯函数，便于测试。"""
    if not is_fullscreen(info):
        return ModeInfo(False, "", "not-fullscreen")

    cls = info.cls.lower()
    exe = info.exe.lower()
    if cls in SHELL_CLASSES or exe in SHELL_EXES:
        return ModeInfo(False, "", "shell")
    if info.pid and info.pid == os.getpid():
        return ModeInfo(False, "", "self")

    # 带标题栏且处于最大化状态的普通窗口，即使正好盖住显示器，也不算全屏。
    # 有 WS_POPUP 的窗口（浏览器 F11 / 放映 / 游戏）不在此列；
    # 仅当进程/路径/窗口类能明确证明是游戏时，才允许盖过这个限制。
    if (info.style & WS_CAPTION) and not (info.style & WS_POPUP) \
            and info.maximized:
        game = _game_reason(info)
        if game:
            return ModeInfo(True, "game", game)
        return ModeInfo(False, "", "windowed")

    video = _video_reason(info)
    if video:
        return ModeInfo(True, "video", video)

    # 浏览器普通全屏不是视频：不进入游戏模式，边缘按钮继续可用
    if exe in BROWSER_EXES:
        return ModeInfo(False, "", "browser-fullscreen")

    if exe in NON_GAME_EXES or cls in NON_GAME_CLASSES:
        return ModeInfo(False, "", "non-game")

    game = _game_reason(info)
    if game:
        return ModeInfo(True, "game", game)
    return ModeInfo(False, "", "non-game-fullscreen")


def detect():
    """检测当前前台是否处于游戏 / 全屏视频模式。异常时一律按非游戏处理。"""
    if sys.platform != "win32":
        return ModeInfo(False, "", "non-windows")
    try:
        return classify(read_foreground())
    except Exception:
        return ModeInfo(False, "", "error")
