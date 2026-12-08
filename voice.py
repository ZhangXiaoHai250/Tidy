# -*- coding: utf-8 -*-
"""语音搜索（离线识别 + 领域词表匹配）：

- 首选 sherpa-onnx + SenseVoice（int8，约 229MB）：中英混说一次建模，
  「打开 VS Code」「打开 steam」不再依赖双模型拼接，弱信号/噪声下更稳；
  模型走 hf-mirror 直连下载（实测 7MB/s），失败自动回落到 Vosk；
- 兜底 Vosk 离线识别：中文模型（主）+ 英文模型（并行），一次录音双路输出；
- 结果不直接当输入用：与全部软件名做匹配（覆盖度加权包含 + 拼音同音 +
  英文分词 + 少量同义词），取匹配度最高的软件名；
- 录音过程持续发出 level(0~1) 音量信号供 UI 反馈（音量条动画）；
- 全部识别在 QThread 内进行，绝不阻塞 UI。
"""
import array
import difflib
import json
import os
import re
import shutil
import struct
import tempfile
import time
import unicodedata
import zipfile

from PySide6.QtCore import QThread, Signal

import config

MODELS = {
    "cn": {
        "name": "vosk-model-small-cn-0.22",
        "url": ("https://alphacephei.com/vosk/models/"
                "vosk-model-small-cn-0.22.zip"),
        "mb": 45,
    },
    "en": {
        "name": "vosk-model-small-en-us-0.15",
        "url": ("https://alphacephei.com/vosk/models/"
                "vosk-model-small-en-us-0.15.zip"),
        "mb": 40,
    },
}

_models = {}            # key -> Vosk Model 全局缓存


# ---------------- 高精度模型（sherpa-onnx / SenseVoice） ----------------
SENSEVOICE = {
    "dir": "sensevoice",
    "files": (("model.int8.onnx", 239233841), ("tokens.txt", 315894)),
    "mirrors": (
        "https://hf-mirror.com/csukuangfj/"
        "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main/",
        "https://huggingface.co/csukuangfj/"
        "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main/",
    ),
    "mb": 229,
}

_sense_engine = None     # 懒加载的识别引擎（约 300MB 常驻，空闲释放）


# ---------------- 模型目录 ----------------
MODEL_ROOT_NAME = "TidyVoice"
MODEL_ROOT_LEGACY = "ShiXiaVoice"   # 旧品牌目录，首次运行时自动改名


def _migrate_model_root():
    """%LOCALAPPDATA%\\ShiXiaVoice → TidyVoice（避免重新下载 ~66MB 模型）。"""
    local = os.environ.get("LOCALAPPDATA", "")
    if not local:
        return
    new = os.path.join(local, MODEL_ROOT_NAME)
    old = os.path.join(local, MODEL_ROOT_LEGACY)
    if not os.path.isdir(new) and os.path.isdir(old):
        try:
            os.rename(old, new)
        except OSError:
            pass


def _model_root_candidates():
    _migrate_model_root()
    return [
        os.path.join(os.environ.get("LOCALAPPDATA", ""), MODEL_ROOT_NAME),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), MODEL_ROOT_LEGACY),
        os.path.join(tempfile.gettempdir(), MODEL_ROOT_NAME),
        os.path.join(config.config_dir(), "models"),
    ]


def model_dir(key):
    """模型目录。Kaldi 底层 DLL 打不开含非 ASCII 字符的路径，
    因此优先 ASCII 候选目录（%LOCALAPPDATA%\\TidyVoice → temp → 数据目录）。"""
    cands = [os.path.join(root, MODELS[key]["name"])
             for root in _model_root_candidates()]
    for c in cands:
        if c.isascii() and os.path.isdir(c):
            return c
    for c in cands:
        if c.isascii():
            return c
    return cands[-1]


def vosk_lib_available():
    try:
        import vosk  # noqa: F401
        return True
    except Exception:
        return False


def pyaudio_available():
    try:
        import pyaudio  # noqa: F401
        return True
    except Exception:
        return False


def model_ready(key="cn"):
    d = model_dir(key)
    return os.path.isdir(d) and \
        os.path.isfile(os.path.join(d, "am", "final.mdl"))


def google_available():
    try:
        import speech_recognition  # noqa: F401
        import pyaudio  # noqa: F401
        return True
    except Exception:
        return False


# ---------------- 高精度模型：SenseVoice ----------------
def sense_available():
    """sherpa-onnx 运行库是否可用（模型另算）。"""
    try:
        import sherpa_onnx  # noqa: F401
        return True
    except Exception:
        return False


def sense_dir():
    """模型目录，强制 ASCII 路径（C 运行时对非 ASCII 路径不稳）。"""
    for root in _model_root_candidates():
        if root.isascii():
            return os.path.join(root, SENSEVOICE["dir"])
    return os.path.join(tempfile.gettempdir(), MODEL_ROOT_NAME,
                        SENSEVOICE["dir"])


def _file_ok(path, size):
    try:
        return os.path.getsize(path) == size
    except OSError:
        return False


def sense_ready():
    d = sense_dir()
    return all(_file_ok(os.path.join(d, n), s)
               for n, s in SENSEVOICE["files"])


def _fetch(url, path, on_bytes=None):
    """下载到 .part 再原子改名；on_bytes(已下载字节) 供进度汇总。"""
    import urllib.request
    # hf-mirror 对 Python 默认 UA 会返回 403，必须伪装成普通客户端
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/124.0 Safari/537.36",
        "Accept": "*/*",
    })
    tmp = path + ".part"
    got = 0
    with urllib.request.urlopen(req, timeout=60) as r, \
            open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        while True:
            blk = r.read(262144)
            if not blk:
                break
            f.write(blk)
            got += len(blk)
            if on_bytes:
                on_bytes(got, total)
    if total and got != total:
        raise IOError("下载不完整：%d/%d" % (got, total))
    os.replace(tmp, path)


def download_sensevoice(progress=None):
    """下载 SenseVoice 模型（约 229MB）。progress(0-100) 可选。失败返回 False。"""
    if sense_ready():
        return True
    d = sense_dir()
    os.makedirs(d, exist_ok=True)
    sizes = dict(SENSEVOICE["files"])
    total = float(sum(sizes.values()))
    done_base = [sum(s for n, s in SENSEVOICE["files"]
                      if _file_ok(os.path.join(d, n), s))]

    def report(cur):
        if progress:
            progress(max(0, min(99, int((done_base[0] + cur) * 100 / total))))

    for base in SENSEVOICE["mirrors"]:
        try:
            for name, size in SENSEVOICE["files"]:
                path = os.path.join(d, name)
                if _file_ok(path, size):
                    continue
                _fetch(base + name, path,
                       on_bytes=lambda got, _t, b=done_base[0]: report(got))
                done_base[0] += size
            if sense_ready():
                if progress:
                    progress(100)
                return True
        except Exception:
            continue
    return False


class _SenseEngine:
    """SenseVoice 离线识别封装（非流式：整段音频一次解码）。"""

    def __init__(self):
        import sherpa_onnx
        d = sense_dir()
        self._rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=os.path.join(d, "model.int8.onnx"),
            tokens=os.path.join(d, "tokens.txt"),
            num_threads=2, use_itn=True, language="zh", debug=False)

    def text(self, pcm16):
        """PCM16@16k → 文本（带标点，中英混排）。"""
        n = len(pcm16) // 2
        if n <= 0:
            return ""
        wave_f = array.array("f", [v / 32768.0 for v in
                                   struct.unpack("%dh" % n, pcm16[:n * 2])])
        stream = self._rec.create_stream()
        stream.accept_waveform(16000, wave_f)
        self._rec.decode_stream(stream)
        return (stream.result.text or "").strip()


def sense_engine():
    global _sense_engine
    if _sense_engine is None:
        _sense_engine = _SenseEngine()
    return _sense_engine


def release_engine():
    """释放常驻模型（空闲时调用，回收约 300MB）。"""
    global _sense_engine
    _sense_engine = None


def release_wake_model(key="cn"):
    """卸载 Vosk 唤醒模型（约 40MB）。

    唤醒关闭后模型原本会一直躺在 _models 里，属于纯浪费；
    关闭唤醒 / 退出时调用，下次开启会从磁盘重新加载（约 0.5s）。
    """
    model = _models.pop(key, None)
    if model is not None:
        del model
    return True


def available():
    if pyaudio_available() and (sense_available() or vosk_lib_available()):
        return True
    return google_available()


def download_model(key="cn", progress=None):
    """下载并解压指定模型；progress(0-100) 可选回调。返回是否成功。"""
    import urllib.request
    if model_ready(key):
        return True
    spec = MODELS[key]
    d = model_dir(key)
    base = os.path.dirname(d)
    os.makedirs(base, exist_ok=True)
    zip_path = os.path.join(base, spec["name"] + ".zip")
    try:
        urllib.request.urlretrieve(
            spec["url"], zip_path,
            reporthook=lambda n, bs, total:
                progress(int(n * bs * 100 / (total or spec["mb"] << 20)))
                if progress and total else None)
        if progress:
            progress(99)
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(base)
        if os.path.isfile(zip_path):
            os.remove(zip_path)
        return model_ready(key)
    except Exception:
        if os.path.isdir(d):
            shutil.rmtree(d, ignore_errors=True)
        return False


# ---------------- 领域匹配 ----------------
# 识别结果不是最终答案：与桌面上的真实软件名比对，取最可信的一个。
# 四条证据线：字面包含（按覆盖度衰减）、拼音同音、英文分词、常见同义词。
MATCH_THRESHOLD = 0.55     # 命中阈值：>= 即填入该软件名

# 口语指令词（识别结果常带「打开/帮我」等，需剔除后再比对实体名）
_CN_COMMANDS = ("请帮我", "帮我", "帮忙", "请", "我要", "我想", "麻烦", "打开",
                "启动", "运行", "搜索", "查找", "找一下", "找找", "一下",
                "这个", "那个", "应用", "软件", "程序", "桌面", "图标",
                "谢谢")
_EN_STOP = {"open", "launch", "start", "run", "search", "find", "please",
            "the", "app", "apps", "application", "program", "for", "me",
            "a", "an", "my", "i", "want", "to"}

# 口语别名 → 名字里的英文片段（「达芬奇」这类音译，任何 ASR 都听不出来）
_SYNONYMS = {
    "达芬奇": "davinci",
    "谷歌浏览器": "chrome",
    "谷哥浏览器": "chrome",
    "谷歌": "chrome",
    "文件管理器": "资源管理器",
    "电脑": "此电脑",
}

_norm_cache = {}
_pinyin_cache = {}


def _norm(s):
    """NFKC + 去标点空格：识别结果常带「。」「，」与全角字符。"""
    s = unicodedata.normalize("NFKC", str(s)).lower()
    return "".join(ch for ch in s if ch.isalnum())


def _has_cjk(s):
    return any("\u4e00" <= ch <= "\u9fff" for ch in str(s))


def clean_query(q):
    """去掉口语指令词，只留实体词：帮我打开微信。→ 微信。"""
    s = _norm(q)
    changed = True
    while changed:
        changed = False
        for w in _CN_COMMANDS:
            if w in s:
                s = s.replace(w, "")
                changed = True
    return s


def _tokens(raw):
    """英文/数字分词（中文不吃空格，整段当一个 token）。"""
    s = unicodedata.normalize("NFKC", str(raw)).lower()
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", s)
    toks = [t for t in s.split() if t]
    kept = [t for t in toks if t not in _EN_STOP]
    return kept or toks


_pinyin_fn = None
_pinyin_checked = False


def _pinyin(s):
    """中文转无声调拼音（pypinyin 可用时）；失败返回 None。"""
    global _pinyin_fn, _pinyin_checked
    key = str(s)
    if key in _pinyin_cache:
        return _pinyin_cache[key]
    if not _pinyin_checked:
        _pinyin_checked = True
        try:
            from pypinyin import lazy_pinyin
            _pinyin_fn = lazy_pinyin
        except Exception:
            _pinyin_fn = None
    if _pinyin_fn is None or not s:
        return None
    try:
        out = "".join(_pinyin_fn(key)).lower()
    except Exception:
        return None
    _pinyin_cache[key] = out
    return out


def _queries(cn_q, en_q):
    """识别文本 → 查询变体集合（原文 / 去指令词 / 同义词替换 / 英文拼接）。"""
    out = set()
    for text in (cn_q, en_q):
        if not text:
            continue
        base = _norm(text)
        stripped = clean_query(text)
        out.update((base, stripped))
        for k, v in _SYNONYMS.items():
            if k in base:
                out.add(base.replace(k, v))
            if k in stripped:
                out.add(stripped.replace(k, v))
        toks = _tokens(text)
        if toks:
            out.add("".join(toks))
    return {q for q in out if q}


def _ratio(a, b):
    return difflib.SequenceMatcher(None, a, b).ratio()


def _contain(inner, outer):
    """inner 出现在 outer 里的得分：覆盖越少分越低。

    避免「微信」命中「微信开发者工具」——语音说后者时必须选后者。
    """
    if not inner or not outer or inner not in outer:
        return 0.0
    cov = len(inner) / float(len(outer))
    if outer.startswith(inner) or outer.endswith(inner):
        return 0.55 + 0.40 * cov
    return 0.45 + 0.40 * cov


def _words(raw):
    """名字按非字母数字边界切词（Unity Hub → unity/hub，UI-张航基 → ui/张航基）。"""
    s = unicodedata.normalize("NFKC", str(raw)).lower()
    return [w for w in re.split(r"[^0-9a-z\u4e00-\u9fff]+", s) if w]


def _target_score(target, qs, toks):
    """单个名称（或别名）与全部查询变体的最高匹配度 0~1。"""
    t = _norm_cache.get(target)
    if t is None:
        t = _norm(target)
        if len(_norm_cache) > 512:
            _norm_cache.clear()
        _norm_cache[target] = t
    if not t:
        return 0.0
    cjk_t = _has_cjk(t)
    tp = _pinyin(t) if cjk_t else t
    best = 0.0
    for q in qs:
        if q == t:
            return 1.0
        if not _has_cjk(q) and not cjk_t:
            # 纯拉丁：品牌前缀（chrome ⊂ googlechrome）也算强证据
            cov = len(min((q, t), key=len)) / float(max(len(q), len(t)))
            if len(q) >= 2 and q in t:
                best = max(best, 0.80 + 0.15 * cov)
            elif len(t) >= 2 and t in q:
                best = max(best, 0.78 + 0.15 * cov)
            else:
                best = max(best, _ratio(q, t) * 0.95)
            continue
        qp = _pinyin(q) if _has_cjk(q) else q
        if qp and tp:
            if qp == tp:
                best = max(best, 0.96)          # 同音字：夸客 → 夸克
            elif len(qp) >= 4 and qp in tp:
                best = max(best, 0.88)
            elif len(tp) >= 4 and tp in qp:
                best = max(best, _contain(tp, qp))
            else:
                best = max(best, _ratio(qp, tp) * 0.93)
                # 长名字（剪映专业版 / 向日葵远程控制）按前缀窗口比，
                # 否则「检验」→ jianyan 会被超长目标拼音稀释；
                # 短查询（「听」= ting）不参与，避免 ting → tiny-glade
                if len(qp) >= 5 and len(tp) > len(qp):
                    best = max(best, _ratio(qp, tp[:len(qp)]) * 0.95)
        if _has_cjk(q) and cjk_t:
            if len(t) >= 2 and t in q:
                best = max(best, _contain(t, q))
            elif len(q) >= 2 and q in t:
                best = max(best, _contain(q, t))
        elif len(t) >= 2 and t in q:
            best = max(best, _contain(t, q))
        elif len(q) >= 2 and q in t:
            best = max(best, _contain(q, t))
    # 英文分词：photo sh / v as cold / da vinci / qq / hub
    words = _words(target)
    for tok in toks:
        tt = tp or t
        if tok == tt or tok == t:
            best = max(best, 1.0)
            continue
        # 名字里以完整单词出现的英文（QQ音乐 的 qq、Unity Hub 的 hub）；
        # 必须整词/词首，否则 hub ⊂ githubdesktop 会误命中 GitHub Desktop
        if tok.isascii() and len(tok) >= 2 and \
                any(w == tok or (w.startswith(tok) and len(w) > len(tok))
                    for w in words):
            best = max(best, 0.92)
            continue
        if len(tok) < 4:
            continue
        if cjk_t:
            # 拼音目标只认够长的英文串，避免 you ⊂ ziyou 这类误命中
            if tok in tt:
                best = max(best, 0.88 if len(tok) / len(tt) > 0.6 else 0.0)
            else:
                best = max(best, _ratio(tok, tt) * 0.93)
        else:
            if tt.startswith(tok):
                best = max(best, 0.92)
            elif tok in tt:
                best = max(best, 0.90)
            else:
                best = max(best, _ratio(tok, tt) * 0.95)
    return min(1.0, best)


def score_name(name, cn_q, en_q, aliases=None):
    """软件名（含别名）与识别文本的综合匹配度 0~1。

    别名用于覆盖「名字是中文、可执行文件是英文」的情况
    （如 微信 / WeChat.exe），别名同样参与拼音与分词比对。
    """
    qs = _queries(cn_q, en_q)
    if not qs:
        return 0.0
    toks = _tokens(cn_q) + _tokens(en_q)
    best = _target_score(name, qs, toks)
    for a in (aliases or ()):
        best = max(best, _target_score(a, qs, toks))
    return best


def best_match(cn_text, en_text, names, aliases=None):
    """遍历全部软件名，返回 (最高分, 名称)。aliases: {名称: [别名]}。"""
    aliases = aliases or {}
    best_s, best_n = 0.0, None
    for n in names:
        s = score_name(n, cn_text, en_text, aliases.get(n))
        if s > best_s:
            best_s, best_n = s, n
    return best_s, best_n


# ---------------- 语音唤醒 ----------------
def _plain(s):
    """只保留字母/数字/汉字，便于唤醒词比较（去空格与标点）。"""
    return "".join(ch for ch in str(s).lower()
                   if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")


def match_wake(text, wake):
    """识别文本里是否出现唤醒词 → (命中, 指令文本)。

    三级判定：直配子串 → 拼音子串（同音字）→ 同长度滑窗近似（阈值 0.75）。
    指令文本 = 唤醒词之后的内容；定位不到位置时返回整句。
    """
    t = _plain(text)
    w = _plain(wake)
    if not t or not w:
        return False, ""
    if w in t:
        return True, t[t.index(w) + len(w):]
    py_w, py_t = _pinyin(w), _pinyin(t)
    if py_w and py_t and py_w in py_t:
        return True, t
    if len(t) >= len(w):
        best, end = 0.0, -1
        for i in range(len(t) - len(w) + 1):
            r = difflib.SequenceMatcher(None, w, t[i:i + len(w)]).ratio()
            if r > best:
                best, end = r, i + len(w)
        if best >= 0.75:
            return True, t[end:]
    return False, ""


def wake_supported():
    """唤醒监听可用的前提：vosk + pyaudio + 中文模型已就绪。"""
    return vosk_lib_available() and pyaudio_available() and model_ready("cn")


class WakeWorker(QThread):
    """后台常驻的语音唤醒线程。

    流式喂 PCM 给 Vosk（不落盘、不上传），每 250ms 读一次中间结果与唤醒词
    比对；命中后继续收集约 2.4s 的后续语句作为指令，随后重置识别器并冷却，
    避免同一句话重复触发。全程只做本地推理，线程可随时中断。
    """

    woke = Signal(str, str)     # (唤醒词, 指令文本)
    state = Signal(str)         # 运行状态 / 不可用原因

    def __init__(self, wake_word, cfg=None, parent=None):
        super().__init__(parent)
        self._wake = wake_word or config.WAKE_WORD_DEFAULT
        self._cfg = cfg
        self._rec = None

    def set_wake_word(self, word):
        self._wake = (word or "").strip() or config.WAKE_WORD_DEFAULT

    def release(self):
        """丢掉识别器引用；模型本身由 voice.release_wake_model 决定去留。"""
        self._rec = None

    # ---- 内部 ----
    def _new_rec(self):
        from vosk import KaldiRecognizer
        if "cn" not in _models:
            from vosk import Model
            _models["cn"] = Model(model_dir("cn"))
        self._rec = KaldiRecognizer(_models["cn"], 16000)
        return self._rec

    def _reset_rec(self):
        try:
            self._rec = None
            self._new_rec()
        except Exception:
            self._rec = None

    def run(self):
        if not (vosk_lib_available() and pyaudio_available()):
            self.state.emit("语音依赖未安装：pip install vosk pyaudio")
            return
        if not model_ready("cn"):
            self.state.emit("缺少中文识别模型，请先用搜索框的麦克风一次")
            return
        import pyaudio
        dev = pick_best_device(cfg=self._cfg)
        if dev is None:
            self.state.emit("未检测到可用麦克风")
            return
        idx, _name, rate = dev
        pa = pyaudio.PyAudio()
        stream = None
        try:
            stream = pa.open(format=pyaudio.paInt16, channels=1, rate=rate,
                             input=True, input_device_index=idx,
                             frames_per_buffer=rate // 10)
        except Exception:
            pa.terminate()
            self.state.emit("麦克风被占用或无法打开")
            return

        try:
            rec = self._new_rec()
        except Exception:
            stream.close()
            pa.terminate()
            self.state.emit("识别模型加载失败")
            return

        self.state.emit("listening")
        armed = False
        deadline = 0.0
        cooldown_until = 0.0
        last_partial = ""
        last_change = 0.0
        chunk = max(800, rate // 10)

        try:
            while not self.isInterruptionRequested():
                try:
                    data = stream.read(chunk, exception_on_overflow=False)
                except Exception:
                    break
                rec.AcceptWaveform(_resample_16k(data, rate))
                now = time.monotonic()
                if now < cooldown_until:
                    continue
                try:
                    part = json.loads(rec.PartialResult()).get("partial", "")
                except Exception:
                    part = ""
                part = "".join(str(part).split())
                if part and part != last_partial:
                    last_partial = part
                    last_change = now
                if not armed:
                    hit, _cmd = match_wake(part, self._wake)
                    if hit:
                        armed = True
                        deadline = now + 2.4
                        last_change = now
                    continue
                # 已命中：等后续语句说完（静音 1.0s 或到截止时间）
                if now >= deadline or (now - last_change > 1.0 and part):
                    try:
                        final = json.loads(rec.FinalResult()).get("text", "")
                    except Exception:
                        final = ""
                    text = "".join(final.split()) or part
                    hit2, cmd = match_wake(text, self._wake)
                    self.woke.emit(self._wake, cmd if hit2 else "")
                    armed = False
                    last_partial = ""
                    cooldown_until = now + 1.2
                    self._reset_rec()
                    rec = self._rec or rec
        finally:
            try:
                stream.stop_stream()
                stream.close()
            except Exception:
                pass
            pa.terminate()
            self.state.emit("stopped")


# ---------------- 识别线程 ----------------
def _friendly_error(e):
    try:
        import speech_recognition as sr
        if isinstance(e, sr.WaitTimeoutError):
            return "没有听到说话，再试一次吧"
        if isinstance(e, sr.UnknownValueError):
            return "没能听清，请靠近麦克风重试"
        if isinstance(e, sr.RequestError):
            return "语音服务暂不可用"
    except Exception:
        pass
    if isinstance(e, OSError):
        return "未检测到可用麦克风"
    return "语音识别失败：%s" % e


def _rms(data):
    n = len(data) // 2
    if n == 0:
        return 0.0
    vals = struct.unpack("%dh" % n, data[:n * 2])
    return (sum(v * v for v in vals) / n) ** 0.5


def _apply_gain(data, gain):
    """PCM16 线性增益（带限幅）。低增益麦克风（实测环境电平仅 ~70）
    直接送进 Vosk 识别率极低，先放大到正常语音量级。"""
    if gain <= 1.01:
        return data
    n = len(data) // 2
    if n == 0:
        return data
    vals = struct.unpack("%dh" % n, data[:n * 2])
    out = [32767 if v * gain > 32767 else
           (-32768 if v * gain < -32768 else int(v * gain)) for v in vals]
    return struct.pack("%dh" % len(out), *out)


def _noise_floor(stream, rate, secs=0.4, warmup=0.25, sink=None):
    """开录前 0.4s 的环境底噪（分块 RMS 的 25 分位），用于自适应阈值与增益。

    必须先丢弃 warmup 段：USB 麦克风（EWEADN VX30 实测）打开后的头 1s
    电平会从 ~380 衰减到 ~50（设备 AGC/降噪收敛）。把这段瞬态当中位数
    底噪，VAD 会被抬到上限 900，正常说话也进不来 —— 表现为「识别率 0」。
    取 25 分位而非中位数，进一步排除偶发敲击/风扇噪声。

    sink 不为 None 时把标定期间读到的原始 PCM 收进去，供调用方补喂给
    识别器 —— 否则用户点完麦克风立刻开口，前 0.65s 会被吞掉。
    """
    t0 = time.monotonic()
    while time.monotonic() - t0 < warmup:
        try:
            d = stream.read(rate // 10, exception_on_overflow=False)
        except Exception:
            break
        if sink is not None:
            sink.append(d)
    vals = []
    t1 = time.monotonic()
    while time.monotonic() - t1 < secs:
        try:
            d = stream.read(rate // 10, exception_on_overflow=False)
        except Exception:
            break
        if sink is not None:
            sink.append(d)
        vals.append(_rms(_resample_16k(d, rate)))
    if not vals:
        return 40.0
    vals.sort()
    return max(6.0, vals[int(len(vals) * 0.25)])


# ---------------- 麦克风设备 ----------------
def list_input_devices(pa=None):
    """枚举 WMME 输入设备 [(index, name, default_rate)]。"""
    own = pa is None
    if own:
        import pyaudio
        pa = pyaudio.PyAudio()
    out = []
    for i in range(pa.get_device_count()):
        try:
            info = pa.get_device_info_by_index(i)
        except Exception:
            continue
        if info.get("maxInputChannels", 0) > 0 and info.get("hostApi") == 0:
            out.append((i, info.get("name", ""),
                        int(info.get("defaultSampleRate") or 48000)))
    if own:
        pa.terminate()
    return out


def pick_best_device(status=None, cfg=None):
    """自动挑选真正能采到声音的输入设备。

    系统默认设备可能是被禁用/静音的端点（采集全 0）——对每个输入设备
    短暂采样 0.6s，选平均 RMS 最高者；全部静音时回退系统默认设备。
    结果按设备名缓存到 config（voice_device），下次直接命中免探测。
    """
    import pyaudio
    cfg = cfg or config.Config()
    want = cfg.data.get("voice_device")
    pa = pyaudio.PyAudio()
    try:
        devices = list_input_devices(pa)
        if want:
            for idx, name, rate in devices:
                if name == want:
                    return idx, name, rate
        if status:
            status.emit("正在检测可用麦克风…")
        best = None          # (mean_rms, index, name, rate)
        default_idx = None
        try:
            default_idx = pa.get_default_input_device_info()["index"]
        except Exception:
            pass
        for idx, name, rate in devices:
            try:
                s = pa.open(format=pyaudio.paInt16, channels=1, rate=rate,
                            input=True, input_device_index=idx,
                            frames_per_buffer=rate // 10)
                rms_list = []
                t0 = time.monotonic()
                while time.monotonic() - t0 < 0.6:
                    data = s.read(rate // 10,
                                  exception_on_overflow=False)
                    rms_list.append(_rms(data))
                s.stop_stream()
                s.close()
                mean = sum(rms_list) / len(rms_list)
                peak = max(rms_list)
            except Exception:
                continue
            if default_idx is not None and idx == default_idx:
                default_fallback = (mean, idx, name, rate)
            # 全 0 设备（被禁用端点）直接排除，其余取均值最高
            if peak > 100 and (best is None or mean > best[0]):
                best = (mean, idx, name, rate)
        chosen = best or locals().get("default_fallback")
        if chosen:
            _, idx, name, rate = chosen
            cfg.data["voice_device"] = name
            cfg.save()
            return idx, name, rate
        return None
    finally:
        pa.terminate()


def open_input_stream(pa, idx, rate):
    """优先以 16k 直接打开（交给 Windows 做高质量重采样），失败回退设备率。"""
    import pyaudio
    rates = [16000, rate] if rate != 16000 else [rate]
    last = None
    for r in rates:
        try:
            s = pa.open(format=pyaudio.paInt16, channels=1, rate=r,
                        input=True, input_device_index=idx,
                        frames_per_buffer=r // 10)
            return s, r
        except Exception as e:      # noqa: BLE001 - 交给上层统一报错
            last = e
    raise last


def _resample_16k(data, src_rate):
    """任意采样率 PCM16 → 16kHz（降采样取均值 / 线性插值）。"""
    if src_rate == 16000:
        return data
    n = len(data) // 2
    if n == 0:
        return data
    samples = struct.unpack("%dh" % n, data[:n * 2])
    if src_rate % 16000 == 0:
        k = src_rate // 16000
        out = [sum(samples[i:i + k]) // k
               for i in range(0, n - k + 1, k)]
    else:
        ratio = src_rate / 16000.0
        out_len = int(n / ratio)
        out = []
        for j in range(out_len):
            pos = j * ratio
            i0 = int(pos)
            frac = pos - i0
            a = samples[i0]
            b = samples[min(i0 + 1, n - 1)]
            out.append(int(a + (b - a) * frac))
    return struct.pack("%dh" % len(out), *out)


class VoiceWorker(QThread):
    """一次性录音识别线程：SenseVoice 单模型中英混识（Vosk 双模型兜底）。"""

    listening = Signal()            # 检测到人声开始
    status = Signal(str)            # 阶段提示（下载模型等）
    progress = Signal(int)          # 模型下载进度 0-100
    level = Signal(float)           # 实时音量 0~1（供 UI 音量条）
    partial = Signal(str)           # 中间识别结果（边听边回显）
    finished_ok = Signal(str, str)  # (中文文本, 英文文本)
    failed = Signal(str)

    def __init__(self, timeout=7.0, cfg=None, parent=None):
        super().__init__(parent)
        self._timeout = float(timeout)
        self._cfg = cfg

    def _pick_backend(self):
        if not pyaudio_available():
            return "google" if google_available() else None
        # 首选高精度模型：sherpa-onnx + SenseVoice（中英混说一个模型搞定）
        if sense_available():
            if sense_ready():
                return "sense"
            self.status.emit("首次使用：正在下载高精度语音模型"
                             "（约 %dMB，仅一次）…" % SENSEVOICE["mb"])
            if download_sensevoice(progress=self.progress.emit):
                return "sense"
            self.status.emit("高精度模型下载失败，改用离线备用模型…")
        if vosk_lib_available():
            for key, label in (("cn", "中文"), ("en", "英文")):
                if not model_ready(key):
                    self.status.emit("正在下载%s识别模型（约%dMB，仅一次）…"
                                     % (label, MODELS[key]["mb"]))
                    if not download_model(key, progress=self.progress.emit):
                        return None
            return "vosk"
        if google_available():
            return "google"
        return None

    def _load_model(self, key):
        if key not in _models:
            from vosk import Model
            _models[key] = Model(model_dir(key))
        return _models[key]

    def _run_sense(self):
        """SenseVoice 一次性识别：整段缓冲后解码，边录边给粗略回显。"""
        import pyaudio
        # 先加载模型再开麦克风：避免模型加载那 1s 里把设备缓冲灌满
        self.status.emit("正在加载识别模型…")
        try:
            engine = sense_engine()
        except Exception:
            self.failed.emit("识别模型加载失败")
            return
        dev = pick_best_device(status=self.status.emit, cfg=self._cfg)
        if dev is None:
            self.failed.emit("未检测到可用麦克风")
            return
        idx, _dev_name, rate = dev
        pa = pyaudio.PyAudio()
        try:
            stream, rec_rate = open_input_stream(pa, idx, rate)
        except Exception:
            pa.terminate()
            self.failed.emit("麦克风被占用或无法打开")
            return

        t0 = time.monotonic()
        last_voice = t0
        last_partial = 0.0
        last_text = ""
        voice_started = False
        frames = []            # 16k PCM16（不做增益，模型自带归一化）
        preroll = []
        noise = _noise_floor(stream, rec_rate, sink=preroll)
        # 标定期间的音频也计入：用户点完麦克风立刻说话不会丢字
        frames.extend(_resample_16k(d, rec_rate) for d in preroll)
        gain = max(1.0, min(8.0, 1100.0 / noise))   # 仅用于音量条
        vad = max(100.0, min(900.0, noise * 3.0))
        peak_rms = 0.0
        try:
            while not self.isInterruptionRequested():
                now = time.monotonic()
                if now - t0 > self._timeout + 3.0:
                    break
                try:
                    data = stream.read(rec_rate // 10,
                                       exception_on_overflow=False)
                except Exception:
                    break
                data16 = _resample_16k(data, rec_rate)
                rms = _rms(data16)
                peak_rms = max(peak_rms, rms)
                self.level.emit(min(1.0, rms * gain / 2600.0))
                frames.append(data16)
                if rms > vad:
                    if not voice_started:
                        voice_started = True
                        self.listening.emit()
                    last_voice = now
                elif voice_started and now - last_voice > 1.3:
                    break
                if now - t0 > self._timeout and not voice_started:
                    break
                # 每 0.7s 对已收音频解码一次，做「边听边回显」；
                # 只取最近 5s，避免长句反复解码拖慢采集
                if voice_started and now - last_partial > 0.7:
                    last_partial = now
                    try:
                        txt = engine.text(b"".join(frames[-50:])).strip()
                    except Exception:
                        txt = ""
                    txt = txt.rstrip("。.，,！!？?、")
                    if txt and txt != last_text:
                        last_text = txt
                        self.partial.emit(txt)
        finally:
            try:
                stream.stop_stream()
                stream.close()
            except Exception:
                pass
            pa.terminate()
        if self.isInterruptionRequested():
            return
        if not voice_started and peak_rms <= vad:
            if peak_rms < 120:
                self.failed.emit(
                    "麦克风信号过弱（峰值%d）：请检查系统输入音量或静音开关"
                    % int(peak_rms))
            else:
                self.failed.emit("没有听到说话，请靠近麦克风重试")
            return
        try:
            text = engine.text(b"".join(frames)).strip()
        except Exception:
            text = ""
        if text:
            self.finished_ok.emit(text, "")
        else:
            self.failed.emit("没有识别到内容，请靠近麦克风重试")

    def _run_vosk(self):
        from vosk import KaldiRecognizer
        import pyaudio
        recs = [KaldiRecognizer(self._load_model("cn"), 16000)]
        try:
            recs.append(KaldiRecognizer(self._load_model("en"), 16000))
        except Exception:
            pass   # 英文模型缺失/损坏时仅用中文路

        # 设备选择：系统默认设备可能采集全 0（被禁用端点），自动挑选
        dev = pick_best_device(status=self.status.emit, cfg=self._cfg)
        if dev is None:
            self.failed.emit("未检测到可用麦克风")
            return
        idx, dev_name, rate = dev
        pa = pyaudio.PyAudio()
        try:
            stream = pa.open(format=pyaudio.paInt16, channels=1, rate=rate,
                             input=True, input_device_index=idx,
                             frames_per_buffer=rate // 10)  # 100ms/块
        except OSError:
            pa.terminate()
            self.failed.emit("麦克风被占用或无法打开")
            return
        t0 = time.monotonic()
        last_voice = t0
        last_partial = 0.0
        last_text = ""
        voice_started = False

        # 环境标定：固定阈值在低增益麦克风上会「全程判定为静音」→ 识别率 0。
        # 阈值与增益按实测底噪自适应，噪声大时阈值抬高、增益降低。
        preroll = []
        noise = _noise_floor(stream, rate, sink=preroll)
        gain = max(1.0, min(8.0, 1100.0 / noise))
        vad = max(100.0, min(900.0, noise * 3.0))
        peak_rms = 0.0
        for d in preroll:                      # 标定期间的音频补喂，避免吞字
            blk = _apply_gain(_resample_16k(d, rate), gain)
            for r in recs:
                r.AcceptWaveform(blk)
        try:
            while not self.isInterruptionRequested():
                now = time.monotonic()
                if now - t0 > self._timeout + 3.0:
                    break
                data = stream.read(rate // 10, exception_on_overflow=False)
                data16 = _resample_16k(data, rate)
                rms = _rms(data16)
                peak_rms = max(peak_rms, rms)
                self.level.emit(min(1.0, rms * gain / 2600.0))
                voiced = _apply_gain(data16, gain)
                for r in recs:
                    r.AcceptWaveform(voiced)
                if rms > vad:
                    if not voice_started:
                        voice_started = True
                        self.listening.emit()
                    last_voice = now
                elif voice_started and now - last_voice > 1.3:
                    break
                if now - t0 > self._timeout and not voice_started:
                    break
                # 每 200ms 回显中间识别结果，让用户确认识别是否生效
                if voice_started and now - last_partial > 0.2:
                    last_partial = now
                    txt = ""
                    for r in recs:
                        try:
                            t = json.loads(r.PartialResult()).get("partial", "")
                        except Exception:
                            t = ""
                        if t:
                            txt = t
                            break
                    txt = "".join(txt.split()) if _has_cjk(txt) else \
                        " ".join(txt.split())
                    if txt and txt != last_text:
                        last_text = txt
                        self.partial.emit(txt)
            cn_t = json.loads(recs[0].FinalResult()).get("text", "")
            en_t = ""
            if len(recs) > 1:
                en_t = json.loads(recs[1].FinalResult()).get("text", "")
        finally:
            try:
                stream.stop_stream()
                stream.close()
            except Exception:
                pass
            pa.terminate()
        if self.isInterruptionRequested():     # 用户主动取消：静默退出
            return
        cn_t = "".join(cn_t.split())     # 中文模型输出带空格分隔
        en_t = " ".join(en_t.split())
        if cn_t or en_t:
            self.finished_ok.emit(cn_t, en_t)
        elif peak_rms <= vad:
            # 全程未越过语音阈值：区分「没说话」与「麦克风信号过弱」
            if peak_rms < 120:
                self.failed.emit(
                    "麦克风信号过弱（峰值%d）：请检查系统输入音量或静音开关"
                    % int(peak_rms))
            else:
                self.failed.emit("没有听到说话，请靠近麦克风重试")
        else:
            self.failed.emit("没有识别到内容，请靠近麦克风重试")

    def _run_google(self):
        import speech_recognition as sr
        recognizer = sr.Recognizer()
        recognizer.dynamic_energy_threshold = True
        dev = pick_best_device(status=self.status.emit, cfg=self._cfg)
        mic = sr.Microphone(device_index=dev[0], sample_rate=dev[2]) \
            if dev else sr.Microphone()
        with mic as source:
            self.listening.emit()
            recognizer.adjust_for_ambient_noise(source, duration=0.35)
            audio = recognizer.listen(source, timeout=self._timeout,
                                      phrase_time_limit=self._timeout)
        try:
            text = recognizer.recognize_google(audio, language="zh-CN")
            self.finished_ok.emit((text or "").strip(), "")
        except sr.UnknownValueError:
            self.failed.emit("没能听清，请靠近麦克风重试")
        except sr.RequestError:
            self.failed.emit("语音服务暂不可用")

    def run(self):
        try:
            backend = self._pick_backend()
            if backend is None:
                self.failed.emit("语音依赖未安装：pip install sherpa-onnx pyaudio")
                return
            if backend == "sense":
                self._run_sense()
            elif backend == "vosk":
                self._run_vosk()
            else:
                self._run_google()
        except OSError:
            self.failed.emit("未检测到可用麦克风")
        except Exception as e:
            self.failed.emit(_friendly_error(e))
