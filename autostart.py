# -*- coding: utf-8 -*-
"""开机自启：写入 HKCU\\...\\Run 注册表项，仅当前用户生效，无需管理员。"""
import os
import sys
import winreg

KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "Tidy"
LEGACY_NAMES = ("DesktopIconPanel",)   # 旧名称，读到即迁移/清理


def _command():
    if getattr(sys, "frozen", False):
        # exe 模式：直接指向 exe 本身
        return f'"{sys.executable}" --autostart'
    main_py = os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.py")
    exe = _find_pythonw()
    return f'"{exe}" "{main_py}" --autostart'


def _find_pythonw():
    """找到真实存在的 pythonw.exe（venv 里可能在 Scripts 子目录）。"""
    d = os.path.dirname(sys.executable)
    cands = [
        os.path.join(d, "pythonw.exe"),
        os.path.join(d, "Scripts", "pythonw.exe"),
        sys.executable.replace("python.exe", "pythonw.exe"),
        # venv 根目录的上一级兜底
        os.path.join(os.path.dirname(d), "pythonw.exe"),
    ]
    for c in cands:
        if os.path.isfile(c):
            return c
    return sys.executable  # 兜底：有黑窗总比启动不了强


def is_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY_PATH) as k:
            winreg.QueryValueEx(k, VALUE_NAME)
            return True
    except OSError:
        pass
    # 旧品牌写入的值也算「已开启」，下次 set_enabled(True) 会迁移成新名
    for name in LEGACY_NAMES:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY_PATH) as k:
                winreg.QueryValueEx(k, name)
                return True
        except OSError:
            continue
    return False


def _delete(k, name):
    try:
        winreg.DeleteValue(k, name)
    except OSError:
        pass


def set_enabled(on):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY_PATH, 0,
                            winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, VALUE_NAME, 0, winreg.REG_SZ, _command())
            else:
                _delete(k, VALUE_NAME)
            for name in LEGACY_NAMES:      # 无论开关都清掉旧值，避免重复启动
                _delete(k, name)
        return True
    except OSError as e:
        print("自启设置失败:", e)
        return False
