# -*- coding: utf-8 -*-
"""桌面扫描：枚举桌面上的快捷方式(.lnk/.url)、文件夹和其它文件，不移动任何文件。

性能要点：
- .lnk 目标解析是启动耗时的大头（每条要过一遍 COM）。这里改为
  「COM 实例按线程复用 + 目标缓存到 lnk_cache.json」：缓存键是 lnk 路径，
  校验修改时间与大小，文件没变就直接命中，冷启动 2.5s → 几十毫秒。
- 桌面指纹 fingerprint() 只 stat 目录项，供「桌面是否变化」的快速判断。
"""
import ctypes
import json
import os
import re
import threading
import time
from dataclasses import dataclass
from functools import cmp_to_key

_SHORTCUT_SUFFIX = re.compile(r"\s*[-–—]\s*(快捷方式|Shortcut)\s*$", re.I)

try:      # Windows：与资源管理器完全一致的排序（数字按数值、中文按系统区域）
    _StrCmpLogicalW = ctypes.windll.shlwapi.StrCmpLogicalW
    _StrCmpLogicalW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    _StrCmpLogicalW.restype = ctypes.c_int
except Exception:      # 非 Windows / 取不到 shlwapi
    _StrCmpLogicalW = None


def _name_cmp(a, b):
    if _StrCmpLogicalW is not None:
        return _StrCmpLogicalW(a, b)
    la, lb = a.lower(), b.lower()
    return (la > lb) - (la < lb)

_SHORTCUT_SUFFIX = re.compile(r"\s*[-–—]\s*(快捷方式|Shortcut)\s*$", re.I)


def _strip_suffix(name):
    """去掉 Windows 自动加的「- 快捷方式」尾巴，减少视觉噪音。"""
    return _SHORTCUT_SUFFIX.sub("", name).strip()


@dataclass
class DesktopItem:
    name: str        # 显示名（去扩展名）
    path: str        # 桌面上的实际路径
    target: str = "" # .lnk 指向的真实目标路径
    type: str = "file"   # shortcut / url / folder / file
    url: str = ""    # .url 的网址
    icon_file: str = ""  # .url 自带的图标文件
    key: str = ""    # 唯一标识（用于手动归类持久化）
    category: str = "未分类"
    level: int = 0   # 0 = 直接摆在桌面上；1 = 从桌面文件夹里探出来的


SKIP_NAMES = {"desktop.ini", "dumpstack.log", "dumpstack.log.tmp"}

# ---------- 回收站删除（右键菜单「删除」用） ----------
_FO_DELETE = 3
_FOF_ALLOWUNDO = 0x40        # 移入回收站而非永久删除
_FOF_NOCONFIRMATION = 0x10   # 不弹系统确认框（确认由应用内对话框负责）
_FOF_SILENT = 0x4            # 不显示系统进度对话框


def path_is_protected(path):
    """拒绝删除危险目标：盘符根目录 / 桌面根目录本身 / 空路径。"""
    try:
        p = os.path.normpath(os.path.abspath(path)).rstrip("\\").lower()
    except Exception:
        return True
    if not p:
        return True
    drive, tail = os.path.splitdrive(p)
    if tail in ("", "\\"):
        return True
    for d in _desktop_dirs():
        if p == os.path.normpath(d).rstrip("\\").lower():
            return True
    return False


def recycle_to_bin(paths, hwnd=0):
    """把一批文件/文件夹移入 Windows 回收站（可在回收站还原）。

    paths: 绝对路径列表；hwnd: 父窗口句柄（系统对话框居中用，可为 0）。
    返回 True = 全部成功；非 Windows / 被占用 / 用户中止返回 False。
    """
    paths = [os.path.abspath(p) for p in (paths or []) if p]
    if not paths or os.name != "nt":
        return False
    if any(path_is_protected(p) for p in paths):
        return False

    class _SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", ctypes.c_void_p),
            ("wFunc", ctypes.c_uint),
            ("pFrom", ctypes.c_wchar_p),
            ("pTo", ctypes.c_wchar_p),
            ("fFlags", ctypes.c_ushort),
            ("fAnyOperationsAborted", ctypes.c_int),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", ctypes.c_wchar_p),
        ]

    try:
        op = _SHFILEOPSTRUCTW()
        op.hwnd = hwnd or None
        op.wFunc = _FO_DELETE
        # SHFileOperationW 要求以双 NUL 结尾的多路径列表；
        # c_wchar_p 赋值时 ctypes 会补最后一个 NUL，字符串里自带一个 → 拼出 "\0\0"
        op.pFrom = "\0".join(paths) + "\0"
        op.fFlags = (_FOF_ALLOWUNDO | _FOF_NOCONFIRMATION | _FOF_SILENT)
        rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        return rc == 0 and not op.fAnyOperationsAborted
    except Exception:
        return False

# 文件夹内扫描：跳过这些目录，跳过这些明显不是"软件"的 exe
JUNK_DIRS = {"node_modules", ".git", "__pycache__", "venv", ".venv",
             "env", "library", "temp", "logs", "obj", "packages",
             "logs", "$recycle.bin", "system volume information"}
JUNK_EXE_HINTS = ("unins", "crash", "vc_redist", "dxsetup", "helper",
                  "reporter", "eula")
APP_EXTS = {".exe", ".bat", ".cmd"}

FOLDER_SCAN_DEPTH = 2     # 文件夹最多往下探 2 层
FOLDER_SCAN_CAP = 60      # 每个桌面文件夹最多识别 60 个可启动项

# 目录浏览时给条目加的副标题（卡片第二行以下的小字）
DISPLAY_CATEGORY = {"folder": "文件夹", "shortcut": "快捷方式",
                    "url": "网址", "app": "应用", "file": "文件"}
DIR_LIST_CAP = 400        # 单层目录最多列出的条目数

# ---------- 右键空白新建（文件夹 / 文本文档 / Word / Excel） ----------
NEW_KINDS = (
    ("folder", "文件夹"),
    ("txt", "文本文档"),
    ("docx", "Word 文档"),
    ("xlsx", "Excel 表格"),
)

# 最小合法 OOXML 骨架：零字节的 .docx/.xlsx 会被 Office 判为损坏文件，
# 这里写入手工构造的最小包结构（无任何依赖）。
_MINI_DOCX_PARTS = {
    "[Content_Types].xml":
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '</Types>',
    "_rels/.rels":
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '</Relationships>',
    "word/document.xml":
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:body><w:p/></w:body></w:document>',
}
_MINI_XLSX_PARTS = {
    "[Content_Types].xml":
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '</Types>',
    "_rels/.rels":
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>',
    "xl/workbook.xml":
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<x:workbook xmlns:x="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<x:sheets><x:sheet name="Sheet1" sheetId="1" r:id="rId1"/></x:sheets>'
        '</x:workbook>',
    "xl/_rels/workbook.xml.rels":
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '</Relationships>',
    "xl/worksheets/sheet1.xml":
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<x:worksheet xmlns:x="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<x:sheetData/></x:worksheet>',
}


def unique_new_path(directory, stem, suffix=""):
    """Windows 风格的命名去重：新建文件夹 / 新建文件夹 (2) / (3)…"""
    p = os.path.join(directory, stem + suffix)
    if not os.path.exists(p):
        return p
    i = 2
    while True:
        cand = os.path.join(directory, "%s (%d)%s" % (stem, i, suffix))
        if not os.path.exists(cand):
            return cand
        i += 1


def create_new_item(directory, kind):
    """在 directory 下新建空白项，返回创建的绝对路径。

    kind: folder / txt / docx / xlsx（见 NEW_KINDS）。
    目录不可写或类型未知时抛异常，由调用方兜底提示。
    """
    directory = os.path.abspath(directory)
    if not os.path.isdir(directory):
        raise OSError("目录不存在: %s" % directory)
    if kind == "folder":
        p = unique_new_path(directory, "新建文件夹")
        os.makedirs(p)
        return p
    if kind == "txt":
        p = unique_new_path(directory, "新建文本文档", ".txt")
        with open(p, "w", encoding="utf-8"):
            pass    # 零字节空文档，与资源管理器行为一致
        return p
    if kind in ("docx", "xlsx"):
        p = unique_new_path(directory,
                            "新建 Word 文档" if kind == "docx"
                            else "新建 Excel 表格", "." + kind)
        import zipfile
        parts = _MINI_DOCX_PARTS if kind == "docx" else _MINI_XLSX_PARTS
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            for name, content in parts.items():
                z.writestr(name, content)
        return p
    raise ValueError("未知的新建类型: %s" % kind)


def list_dir(path, cap=DIR_LIST_CAP):
    """列出一层目录内容（软件内文件夹浏览用）。

    与 scan() 的差别：这里保持文件管理器语义——子文件夹和各类文件都列，
    不做「只认可启动项」的过滤；仅跳过 desktop.ini / 点开头项 / 系统目录，
    以及常见的卸载器、崩溃报告 exe（避免在面板里误启动）。
    """
    out = []
    try:
        entries = os.listdir(path)
    except OSError:
        return out
    for fn in entries:
        if len(out) >= cap:
            break
        lower = fn.lower()
        if lower in SKIP_NAMES or fn.startswith(".") or fn.startswith("$"):
            continue
        p = os.path.join(path, fn)
        try:
            is_dir = os.path.isdir(p)
        except OSError:
            continue
        if is_dir:
            if lower in JUNK_DIRS:
                continue
            itype, target = "folder", ""
        else:
            ext = os.path.splitext(lower)[1]
            if ext in APP_EXTS:
                if any(h in lower for h in JUNK_EXE_HINTS):
                    continue
                itype, target = "app", p
            elif ext == ".lnk":
                itype, target = "shortcut", _resolve_lnk(p)
            elif ext == ".url":
                itype, target = "url", ""
            else:
                itype, target = "file", ""
        url, icon_file = "", ""
        if itype == "url":
            url, icon_file = _parse_url(p)
            target = url or target
        out.append(DesktopItem(
            name=_display_name(fn, itype),
            path=p,
            target=target,
            type=itype,
            url=url,
            icon_file=icon_file,
            key=p.lower(),
            category=DISPLAY_CATEGORY.get(itype, "文件"),
        ))
    # 文件夹在前，其余按资源管理器规则（数字按数值、中文按系统区域）排序
    key = cmp_to_key(lambda x, y: _name_cmp(x.name, y.name))
    out = (sorted([it for it in out if it.type == "folder"], key=key)
           + sorted([it for it in out if it.type != "folder"], key=key))
    return out


def _scan_folder_apps(folder_path):
    """识别文件夹里的软件：exe/bat/cmd（type=app）和 lnk/url（type=shortcut/url）。
    递归深度 2，跳过常见垃圾目录和卸载器。"""
    found = []

    def walk(d, level):
        if len(found) >= FOLDER_SCAN_CAP:
            return
        try:
            entries = os.listdir(d)
        except Exception:
            return
        for fn in entries:
            if len(found) >= FOLDER_SCAN_CAP:
                return
            p = os.path.join(d, fn)
            lower = fn.lower()
            if os.path.isdir(p):
                if (level < FOLDER_SCAN_DEPTH and lower not in JUNK_DIRS
                        and not fn.startswith((".", "$"))):
                    walk(p, level + 1)
                continue
            stem, ext = os.path.splitext(lower)
            if ext in APP_EXTS:
                if any(h in lower for h in JUNK_EXE_HINTS):
                    continue
                found.append((p, "app"))
            elif ext == ".lnk":
                found.append((p, "shortcut"))
            elif ext == ".url":
                found.append((p, "url"))

    walk(folder_path, 0)
    return found


def _desktop_dirs():
    """用户桌面 + 公共桌面 + OneDrive 桌面（存在才加），去重。"""
    dirs = []
    home = os.path.expanduser("~")
    dirs.append(os.path.join(home, "Desktop"))
    dirs.append(os.path.join(home, "OneDrive", "Desktop"))
    dirs.append(os.path.join(home, "OneDrive", "桌面"))
    dirs.append(os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "Desktop"))
    seen, out = set(), []
    for d in dirs:
        d2 = os.path.normpath(d)
        if d2.lower() not in seen and os.path.isdir(d2):
            seen.add(d2.lower())
            out.append(d2)
    return out


def desktop_dirs():
    """对外暴露桌面目录列表（供文件监听使用）。"""
    return _desktop_dirs()


def fingerprint():
    """桌面顶层内容的轻量指纹（名称 + 修改时间 + 大小）。

    只读目录项，不解析 .lnk，毫秒级完成；用于判断「桌面是否变了」，
    避免每次激活面板都做一次完整扫描。
    """
    parts = []
    for d in _desktop_dirs():
        try:
            entries = os.listdir(d)
        except OSError:
            continue
        for fn in entries:
            if fn.lower() in SKIP_NAMES or fn.startswith("."):
                continue
            p = os.path.join(d, fn)
            try:
                st = os.stat(p)
                parts.append((p.lower(), int(st.st_mtime), st.st_size,
                              os.path.isdir(p)))
            except OSError:
                parts.append((p.lower(), 0, 0, False))
    parts.sort()
    return hash(tuple(parts))


# ---------- .lnk 目标解析缓存 ----------
# {lnk 小写路径: [mtime, size, target]}；落盘到可写目录，冷启动直接命中
_LNK_CACHE_MAX = 1500        # 条目上限，超出按最久未用淘汰
_lnk_cache = None
_lnk_dirty = False
_lnk_flushed_at = 0.0
_lnk_lock = threading.Lock()
_com_local = threading.local()


def _lnk_cache_path():
    try:
        from config import config_dir
        return os.path.join(config_dir(), "lnk_cache.json")
    except Exception:
        return ""


def _load_lnk_cache():
    global _lnk_cache
    if _lnk_cache is not None:
        return _lnk_cache
    data = {}
    path = _lnk_cache_path()
    if path and os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                for k, v in raw.items():
                    # 兼容旧格式：必须 [mtime, size, target]
                    if isinstance(v, list) and len(v) == 3 \
                            and isinstance(v[2], str):
                        data[k] = v
        except Exception:
            data = {}        # 缓存损坏 = 没有缓存，重建即可
    _lnk_cache = data
    return data


def _remember_lnk(key, stamp, target):
    global _lnk_dirty
    cache = _load_lnk_cache()
    cache[key] = [stamp[0], stamp[1], target]
    _lnk_dirty = True
    if len(cache) > _LNK_CACHE_MAX:
        # dict 保持插入顺序：一次砍掉最旧的一批，避免频繁触发
        for old in list(cache)[:_LNK_CACHE_MAX // 4]:
            cache.pop(old, None)


def flush_lnk_cache(force=False):
    """把 lnk 缓存落盘。

    重扫很频繁（桌面变动 / 窗口激活都会触发），只写有变化的缓存，
    并且 5s 内最多落盘一次——写 20KB JSON 只要几毫秒，但没必要每帧都写。
    """
    global _lnk_dirty, _lnk_flushed_at
    if not _lnk_dirty and not force:
        return
    now = time.monotonic()
    if not force and now - _lnk_flushed_at < 5.0:
        return
    path = _lnk_cache_path()
    if not path:
        return
    with _lnk_lock:
        data = _load_lnk_cache()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, path)
            _lnk_dirty = False
            _lnk_flushed_at = now
        except Exception:
            pass


def _shell_app():
    """当前线程复用的 WScript.Shell（COM 实例创建一次即可）。

    以前每条 lnk 都 Dispatch + CoInitialize/CoUninitialize 一遍，
    79 个快捷方式就要 2.5s；复用后同一批只要几十毫秒。
    """
    sh = getattr(_com_local, "shell", None)
    if sh is None:
        import pythoncom
        import win32com.client
        try:
            pythoncom.CoInitialize()
        except Exception:
            pass
        sh = win32com.client.Dispatch("WScript.Shell")
        _com_local.shell = sh
    return sh


def _resolve_lnk(path):
    """用 WScript.Shell 解析 .lnk 目标（带磁盘缓存）；失败返回空串。"""
    key = os.path.normcase(os.path.abspath(path))
    try:
        st = os.stat(path)
        stamp = (int(st.st_mtime), int(st.st_size))
    except OSError:
        stamp = None
    cache = _load_lnk_cache()
    if stamp is not None:
        hit = cache.get(key)
        if hit is not None and hit[0] == stamp[0] and hit[1] == stamp[1]:
            return hit[2]
    target = _resolve_lnk_raw(path)
    if stamp is not None:
        _remember_lnk(key, stamp, target)
    return target


def _resolve_lnk_raw(path):
    try:
        shell = _shell_app()
        sc = shell.CreateShortCut(path)
        target = sc.Targetpath or ""
        # 相对目标的补全
        if target and not os.path.isabs(target):
            cand = os.path.join(os.path.dirname(path), target)
            if os.path.exists(cand):
                target = cand
        return target
    except Exception:
        return ""


def _parse_url(path):
    """解析 .url 文件（InternetShortcut ini 格式），提取 URL 与图标。"""
    url, icon = "", ""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            section = ""
            for line in f:
                line = line.strip()
                if line.startswith("["):
                    section = line.strip("[]").lower()
                    continue
                if section == "internetshortcut" and "=" in line:
                    k, v = line.split("=", 1)
                    k = k.strip().lower()
                    if k == "url":
                        url = v.strip()
                    elif k == "iconfile":
                        icon = v.strip()
    except Exception:
        pass
    return url, icon


def _display_name(filename, itype):
    name = os.path.splitext(filename)[0] if itype in ("shortcut", "url") else filename
    return _strip_suffix(name)


def scan():
    """扫描所有桌面目录，返回 DesktopItem 列表。
    桌面上的文件夹会再往里探 2 层，识别其中的软件（exe/bat/lnk/url）。"""
    items, seen_keys = [], set()
    folder_paths = []

    for d in _desktop_dirs():
        try:
            entries = os.listdir(d)
        except Exception:
            continue
        for fn in entries:
            if fn.lower() in SKIP_NAMES or fn.startswith("."):
                continue
            path = os.path.join(d, fn)
            if not os.path.exists(path) and not os.path.islink(path):
                continue
            lower = fn.lower()
            if lower.endswith(".lnk"):
                itype, target = "shortcut", _resolve_lnk(path)
            elif lower.endswith(".url"):
                itype = "url"
                target = ""
            elif os.path.isdir(path):
                itype, target = "folder", ""
            else:
                itype, target = "file", ""

            key = (target or path).lower()
            if key in seen_keys:
                continue  # 用户桌面/公共桌面重复出现的去重
            seen_keys.add(key)

            url, icon_file = ("", "")
            if itype == "url":
                url, icon_file = _parse_url(path)
                if url and not target:
                    target = url

            items.append(DesktopItem(
                name=_display_name(fn, itype),
                path=path,
                target=target,
                type=itype,
                url=url,
                icon_file=icon_file,
                key=key,
            ))
            if itype == "folder":
                folder_paths.append(path)

    # ---- 文件夹内的软件识别 ----
    for fp in folder_paths:
        for p, itype in _scan_folder_apps(fp):
            key = p.lower()
            if key in seen_keys:
                continue
            seen_keys.add(key)
            itype2, target = itype, p
            url, icon_file = "", ""
            if itype == "shortcut":
                target = _resolve_lnk(p)
            elif itype == "url":
                url, icon_file = _parse_url(p)
            items.append(DesktopItem(
                name=_strip_suffix(os.path.splitext(os.path.basename(p))[0]),
                path=p,
                target=target,
                type=itype2,
                url=url,
                icon_file=icon_file,
                key=key,
                level=1,          # 来自桌面文件夹内部，不计入「桌面」分类
            ))

    # 按名称排序，后续分类计数与显示稳定
    items.sort(key=lambda it: (it.type != "folder", it.name.lower()))
    flush_lnk_cache()
    return items
