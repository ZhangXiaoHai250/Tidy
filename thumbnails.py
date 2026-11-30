# -*- coding: utf-8 -*-
"""图片 / 视频封面（缩略图）。

- 图片：QImageReader 直接解码（EXIF 自动转正；大图按目标尺寸解码，省内存）
- 视频：Media Foundation Source Reader 抓 ~1s 处一帧（RGB32，中英路径均可）
- 统一输出 px×px 方形：cover 裁切 + 圆角，与网格的方形图标位一致
  （网格把 pixmap 拉伸进正方形，非方形会变形，所以必须在这里裁好）
- QImage 在后台线程产出；QPixmap / QIcon 只在主线程构造
- 磁盘缓存：%LOCALAPPDATA%\\Tidy\\thumbs，键 = 路径+修改时间+大小+尺寸
"""
import ctypes
import hashlib
import os
import queue
import uuid
from ctypes import wintypes

from PySide6.QtCore import QRectF, Qt, QThread, Signal
from PySide6.QtGui import QImage, QImageReader, QPainter, QPainterPath

import classifier

THUMB_PX = 320          # 缓存边长：图标最大 152 × 2 倍屏 ≈ 304
CACHE_MAX = 400         # 磁盘缓存文件数上限
_CACHE_VER = 2          # 裁切/选帧算法改了要 +1，让旧缓存自然失效

# ---------------- Media Foundation ----------------
_mfplat = ctypes.windll.mfplat
_mfreadwrite = ctypes.windll.mfreadwrite
_ole32 = ctypes.windll.ole32

HRESULT = ctypes.c_long
MF_VERSION = 0x00020070
MFSTARTUP_LITE = 1
FIRST_VIDEO = 0xFFFFFFFC


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]


def _G(s):
    return _GUID.from_buffer_copy(uuid.UUID(s).bytes_le)


class _PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort),
                ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                ("hVal", ctypes.c_longlong)]


def _vtbl(ptr):
    return ctypes.cast(
        ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]


def _method(ptr, idx, *args):
    """按虚表下标取 COM 方法（CTypes 无接口声明时的通用写法）。"""
    proto = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, *args)
    return proto(_vtbl(ptr)[idx])


def _release(ptr):
    if ptr:
        _method(ptr, 2)(ptr)


_MF_MT_MAJOR_TYPE = _G("{48eba18e-f8c9-4687-bf11-0a74c9f96a8f}")
_MF_MT_SUBTYPE = _G("{f7e34c9a-42e8-4714-b74b-cb29d72c35e5}")
_MF_MT_FRAME_SIZE = _G("{1652c33d-d6b2-4012-b834-72030849a37d}")
_MF_MT_DEFAULT_STRIDE = _G("{644b4e48-1e02-4516-b0eb-c01ca9d49ac6}")
_MEDIA_VIDEO = _G("{73646976-0000-0010-8000-00AA00389B71}")
_FMT_RGB32 = _G("{00000016-0000-0010-8000-00AA00389B71}")
_GUID_NULL = _G("{00000000-0000-0000-0000-000000000000}")
# source reader 打开软件 YUV→RGB32 转换（官方示例给视频截图用的就是这条）
_SR_VIDEO_PROC = _G("{fb394f3d-ccf1-42ee-bbb3-f9b845d5681d}")

_mf_ready = False


def _mf_startup():
    global _mf_ready
    if _mf_ready:
        return True
    try:
        _mf_ready = _mfplat.MFStartup(MF_VERSION, MFSTARTUP_LITE) == 0
    except Exception:
        _mf_ready = False
    return _mf_ready


def mf_shutdown():
    global _mf_ready
    if _mf_ready:
        try:
            _mfplat.MFShutdown()
        except Exception:
            pass
        _mf_ready = False


def _video_frame(path, at_ms=1000):
    """Media Foundation 抓一帧 RGB32 → QImage；失败返回 None。"""
    if not _mf_startup():
        return None
    attrs = ctypes.c_void_p()
    _mfplat.MFCreateAttributes(ctypes.byref(attrs), 1)
    _method(attrs, 21, ctypes.POINTER(_GUID), ctypes.c_uint32)(
        attrs, ctypes.byref(_SR_VIDEO_PROC), 1)
    reader = ctypes.c_void_p()
    hr = _mfreadwrite.MFCreateSourceReaderFromURL(
        ctypes.c_wchar_p(path), attrs, ctypes.byref(reader))
    _release(attrs)
    if hr != 0 or not reader:
        return None
    try:
        ptype = ctypes.c_void_p()
        _mfplat.MFCreateMediaType(ctypes.byref(ptype))
        setg = _method(ptype, 24, ctypes.POINTER(_GUID),
                       ctypes.POINTER(_GUID))
        setg(ptype, ctypes.byref(_MF_MT_MAJOR_TYPE),
             ctypes.byref(_MEDIA_VIDEO))
        setg(ptype, ctypes.byref(_MF_MT_SUBTYPE), ctypes.byref(_FMT_RGB32))
        hr = _method(reader, 7, ctypes.c_uint32, ctypes.c_void_p,
                     ctypes.c_void_p)(reader, FIRST_VIDEO, None, ptype)
        _release(ptype)
        if hr != 0:
            return None

        pos = _PROPVARIANT()
        pos.vt = 20                      # VT_I8，单位 100ns
        pos.hVal = int(at_ms) * 10000
        _method(reader, 8, ctypes.POINTER(_GUID),
                ctypes.POINTER(_PROPVARIANT))(
            reader, ctypes.byref(_GUID_NULL), ctypes.byref(pos))

        read = _method(reader, 9, ctypes.c_uint32, ctypes.c_uint32,
                       ctypes.POINTER(ctypes.c_uint32),
                       ctypes.POINTER(ctypes.c_uint32),
                       ctypes.POINTER(ctypes.c_longlong),
                       ctypes.POINTER(ctypes.c_void_p))
        sample = None
        for _ in range(120):             # 开头会有 stream tick，最多等 120 帧
            flags = ctypes.c_uint32()
            ts = ctypes.c_longlong()
            smp = ctypes.c_void_p()
            read(reader, FIRST_VIDEO, 0, None, ctypes.byref(flags),
                 ctypes.byref(ts), ctypes.byref(smp))
            if flags.value & 0x2:        # MF_SOURCE_READERF_ENDOFSTREAM
                break
            if not smp:
                continue
            cnt = ctypes.c_uint32()
            _method(smp, 39, ctypes.POINTER(ctypes.c_uint32))(
                smp, ctypes.byref(cnt))
            if cnt.value:
                sample = smp
                break
            _release(smp)
        if not sample:
            return None

        buf = ctypes.c_void_p()
        _method(sample, 40, ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_void_p))(sample, 0,
                                                ctypes.byref(buf))
        data = ctypes.c_void_p()
        length = ctypes.c_uint32()
        _method(buf, 3, ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(ctypes.c_uint32),
                ctypes.POINTER(ctypes.c_uint32))(
            buf, ctypes.byref(data), None, ctypes.byref(length))
        raw = ctypes.string_at(data, length.value)
        _method(buf, 4)(buf)             # Unlock
        _release(buf)
        _release(sample)

        width = height = stride = 0
        cur = ctypes.c_void_p()
        if _method(reader, 6, ctypes.c_uint32,
                   ctypes.POINTER(ctypes.c_void_p))(
                reader, FIRST_VIDEO, ctypes.byref(cur)) == 0 and cur:
            v = ctypes.c_ulonglong()
            if _method(cur, 8, ctypes.POINTER(_GUID),
                       ctypes.POINTER(ctypes.c_ulonglong))(
                    cur, ctypes.byref(_MF_MT_FRAME_SIZE),
                    ctypes.byref(v)) == 0:
                width, height = v.value >> 32, v.value & 0xffffffff
            sv = ctypes.c_uint32()
            if _method(cur, 7, ctypes.POINTER(_GUID),
                       ctypes.POINTER(ctypes.c_uint32))(
                    cur, ctypes.byref(_MF_MT_DEFAULT_STRIDE),
                    ctypes.byref(sv)) == 0:
                stride = ctypes.c_long(sv.value).value
            _release(cur)
        if not width or not height:
            return None
        stride = stride or width * 4
        img = QImage(raw, abs(stride) // 4, height, abs(stride),
                     QImage.Format_RGB32).copy()
        if stride < 0:                       # 自下而上的缓冲
            if hasattr(img, "flipped"):      # Qt >= 6.9
                img = img.flipped(Qt.Orientation.Vertical)
            else:
                img = img.mirrored(False, True)
        return img
    except Exception:
        return None
    finally:
        _release(reader)


# ---------------- 解码 / 裁切 ----------------
def media_kind(path):
    """扩展名 → 'image' / 'video' / None。"""
    ext = os.path.splitext(path or "")[1].lower()
    if ext in classifier.VIDEO_EXTS:
        return "video"
    if ext in classifier.IMAGE_EXTS:
        return "image"
    return None


def _square(img, px):
    """居中裁成正方形 + 圆角（透明底），网格按方形拉伸绘制才不会变形。"""
    if img is None or img.isNull():
        return None
    w, h = img.width(), img.height()
    side = min(w, h)
    if side <= 0:
        return None
    # 竖图（手机照片 / 9:16 截图）居中裁会切掉标题栏和人脸，往上偏一点更"有信息"
    bias = 0.10 if h > w * 1.5 else 0.5
    img = img.copy((w - side) // 2,
                   int((h - side) * bias), side, side)
    if side != px:
        img = img.scaled(px, px, Qt.IgnoreAspectRatio,
                         Qt.SmoothTransformation)
    out = QImage(px, px, QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, px, px), px * 0.16, px * 0.16)
    p.setClipPath(path)
    p.drawImage(0, 0, img)
    p.end()
    return out


def _decode_image(path, px):
    reader = QImageReader(path)
    reader.setAutoTransform(True)        # 手机照片的 EXIF 旋转
    sz = reader.size()
    if sz.isValid() and sz.width() > 0 and sz.height() > 0:
        if max(sz.width(), sz.height()) > px * 2:
            reader.setScaledSize(
                sz.scaled(px * 2, px * 2, Qt.KeepAspectRatioByExpanding))
    if not reader.canRead():
        return None
    return reader.read()


def _frame_is_dark(img):
    """黑场判断：片头常有几秒纯黑，直接拿来当封面等于没封面。"""
    small = img.scaled(16, 16, Qt.IgnoreAspectRatio,
                       Qt.FastTransformation).convertToFormat(
                           QImage.Format_RGB32)
    total = 0
    for y in range(small.height()):
        for x in range(small.width()):
            c = small.pixelColor(x, y)
            total += (c.red() * 299 + c.green() * 587 + c.blue() * 114) // 1000
    return total / max(1, small.width() * small.height()) < 16


def _decode_video(path, px):
    """抓一帧当封面：1s → 3s → 6s，跳过片头黑场；都不行退回第一帧。

    注意 6s 对短片是越界的：seek 超出末尾会拿到一帧黑场而不是报错，
    所以"抓到图"不等于"图可用"，必须逐帧判黑。
    """
    first = None
    for at in (1000, 3000, 6000):
        img = _video_frame(path, at)
        if img is None or img.isNull():
            continue
        if first is None:
            first = img
        if not _frame_is_dark(img):
            return img
    zero = _video_frame(path, 0)         # 片头就亮的短片
    if zero is not None and not zero.isNull() and not _frame_is_dark(zero):
        return zero
    return first or zero


# ---------------- 磁盘缓存 ----------------
def _cache_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Tidy", "thumbs")


def _cache_path(path, px):
    try:
        st = os.stat(path)
        stamp = "%d:%d" % (int(st.st_mtime), st.st_size)
    except OSError:
        stamp = "0:0"
    raw = ("v%d|%s|%s|%d" % (_CACHE_VER, os.path.abspath(path).lower(),
                             stamp, px))
    name = hashlib.sha1(raw.encode("utf-8", "ignore")).hexdigest()[:20]
    return os.path.join(_cache_dir(), name + ".png")


def prune_cache(max_files=CACHE_MAX):
    """磁盘缓存超过上限时按修改时间删最旧的。"""
    d = _cache_dir()
    try:
        files = [os.path.join(d, f) for f in os.listdir(d) if f.endswith(".png")]
        if len(files) <= max_files:
            return
        files.sort(key=lambda p: os.path.getmtime(p))
        for p in files[:len(files) - max_files]:
            try:
                os.remove(p)
            except OSError:
                pass
    except OSError:
        pass


def load(path, px=THUMB_PX):
    """生成封面（先查磁盘缓存）。返回 QImage 或 None。"""
    if not path or not os.path.isfile(path):
        return None
    kind = media_kind(path)
    if kind is None:
        return None
    cached = _cache_path(path, px)
    if os.path.isfile(cached):
        img = QImage(cached)
        if not img.isNull():
            return img
    img = _decode_image(path, px) if kind == "image" else \
        _decode_video(path, px)
    out = _square(img, px)
    if out is None:
        return None
    try:
        os.makedirs(_cache_dir(), exist_ok=True)
        out.save(cached, "PNG")
    except Exception:
        pass
    return out


# ---------------- 后台线程 ----------------
class ThumbWorker(QThread):
    """串行生成封面：图片解码 + 视频抓帧都可能有几十到几百毫秒。"""

    ready = Signal(str, QImage)     # (item.key, 封面)
    _orphans = []                   # 退出时仍未结束的线程：留住引用，禁止销毁

    def __init__(self, parent=None):
        super().__init__(parent)
        self._q = queue.Queue()
        self._stop = False

    def request(self, key, path, px=THUMB_PX):
        self._q.put((key, path, px))
        if not self.isRunning():
            self.start()

    def stop(self, wait_ms=3000):
        self._stop = True
        self._q.put(None)
        if not self.wait(wait_ms):
            # 仍卡在 MF 同步解码：绝不能销毁运行中的 QThread（会 abort），
            # 交给进程退出时回收
            ThumbWorker._orphans.append(self)

    def run(self):
        try:
            _ole32.CoInitializeEx(None, 0x2)    # STA
        except Exception:
            pass
        try:
            prune_cache()
            while not self._stop:
                try:
                    job = self._q.get(timeout=0.5)
                except queue.Empty:
                    continue
                if job is None:
                    break
                key, path, px = job
                try:
                    img = load(path, px)
                except Exception:
                    img = None
                if self._stop:
                    break
                if img is None or img.isNull():
                    self.ready.emit(key, QImage())   # 失败也上报：前端记住别再重试
                else:
                    self.ready.emit(key, img)
        finally:
            mf_shutdown()
            try:
                _ole32.CoUninitialize()
            except Exception:
                pass
