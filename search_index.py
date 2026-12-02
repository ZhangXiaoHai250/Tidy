# -*- coding: utf-8 -*-
"""搜索匹配：原文子串 + 全拼 + 拼音首字母（首拼）。

搜索框需要支持中文软件名的首字母缩写，而不只是原文子串：
    wyyyy → 网易云音乐（网 w / 易 y / 云 y / 音 y / 乐 y）
    qqyy  → QQ音乐
    vsc   → Visual Studio Code（按词取首字母）
    wangyiyunyinyue → 网易云音乐（全拼）

性能约定：拼音只在软件名首次出现时计算一次并进缓存，搜索路径上只做
字符串比较（输入防抖之外，几百个图标的过滤必须在毫秒级完成）。
"""
import re

try:
    from pypinyin import Style, lazy_pinyin
    _PINYIN_OK = True
except Exception:          # 缺依赖时退化为原文匹配，不影响主流程
    _PINYIN_OK = False


_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
# 只保留小写字母、数字与汉字：空格、连字符、括号、小数点一律视为分隔
_DROP_RE = re.compile(r"[^0-9a-z\u4e00-\u9fff]+")
# 词边界：与 _DROP_RE 互补，用来保留 "Visual Studio Code" 的分词信息
_WORD_RE = re.compile(r"[0-9A-Za-z]+|[\u3400-\u4dbf\u4e00-\u9fff]+")

_CACHE = {}
_CACHE_LIMIT = 20000


def normalize(text):
    """小写并去掉空格标点，只留下字母/数字/汉字。"""
    return _DROP_RE.sub("", str(text).lower())


def _char_letters(word):
    """一个词 → 逐字拼音列表。

    整词交给 pypinyin，多音字才按词组消歧（"音乐" → yin/yue，
    而不是单字默认的 le）。英文块按字符拆开，保持与原名等长。
    """
    if not _PINYIN_OK:
        return list(word.lower())
    toks = lazy_pinyin(word, style=Style.NORMAL,
                       errors=lambda chunk: [c.lower() for c in chunk])
    return [t for t in toks if t]


def _profile(name):
    """→ (原文规范串, 全拼串, 逐字首字母串, 按词首字母串)，带缓存。"""
    hit = _CACHE.get(name)
    if hit is not None:
        return hit
    norm = normalize(name)
    if not norm:
        prof = ("", "", "", "")
    elif not _PINYIN_OK:
        prof = (norm, norm, norm, norm)
    else:
        full_parts = []
        per_char = []
        per_word = []
        for word in _WORD_RE.findall(name):
            letters = _char_letters(word)
            if not letters:
                continue
            full_parts.extend(letters)
            # 逐个汉字 / 逐个英文字符取首字母：QQ音乐 → qqyy
            per_char.extend(t[0] for t in letters if t[0].isalnum())
            # 每个词只贡献一个首字母：Visual Studio Code → vsc
            if letters[0][0].isalnum():
                per_word.append(letters[0][0])
        full = "".join(t for t in full_parts if t.isalnum())
        prof = (norm, full or norm,
                "".join(per_char) or norm, "".join(per_word) or norm)
    if len(_CACHE) > _CACHE_LIMIT:
        _CACHE.clear()
    _CACHE[name] = prof
    return prof


def _subsequence(needle, hay):
    """needle 是否为 hay 的子序列；是则返回紧凑度 1~100，否则 0。"""
    if not needle or not hay:
        return 0
    i = 0
    start = last = 0
    for idx, ch in enumerate(hay):
        if ch == needle[i]:
            if i == 0:
                start = idx
            i += 1
            last = idx
            if i == len(needle):
                span = last - start + 1
                return max(1, 100 - (span - len(needle)) * 8 - start * 2)
    return 0


def score(query, name):
    """匹配度：0 表示不匹配，越大越相关（1000 为完全相等）。

    分级思路：原文 > 首字母 > 全拼 > 子序列。原文永远是强证据，
    拼音只作为补充，避免首拼把明显同名的结果压到后面。
    """
    q = normalize(query)
    if not q:
        raw = str(query).strip().lower()
        return 700 if raw and raw in str(name).lower() else 0
    norm, full, per_char, per_word = _profile(name)
    if not norm:
        return 0

    if q == norm:
        return 1000
    if norm.startswith(q):
        return 900
    pos = norm.find(q)
    if pos >= 0:
        return 860 - min(pos, 40)

    # 单字符拼音查询只认前缀：输入 "w" 时列出 w 开头的应用是直觉行为，
    # 但 "w" 出现在任意位置（微信里的 echat）不应把结果冲垮
    if len(q) == 1:
        if per_word.startswith(q) or per_char.startswith(q):
            return 640
        return 0

    best = 0
    for cand, exact, prefix, contain in (
            (per_word, 830, 800, 730),      # vsc / qyy
            (per_char, 815, 780, 710),      # wyyyy / qqyy
            (full, 690, 660, 620)):         # wangyiyunyinyue
        if not cand:
            continue
        if q == cand:
            best = max(best, exact)
        elif cand.startswith(q):
            best = max(best, prefix)
        else:
            p = cand.find(q)
            if p >= 0:
                best = max(best, contain - min(p, 40))
    if best:
        return best

    # 模糊兜底：允许漏字（"wyyl" → 网易云音乐）。分数明显低于连续匹配，
    # 只在连续命中为空时启用，避免把噪音结果混进正常搜索
    sub = _subsequence(q, per_char) or _subsequence(q, per_word)
    if sub:
        return 400 + sub // 5
    if len(q) >= 3:
        sub = _subsequence(q, full)
        if sub:
            return 300 + sub // 6
    return 0
