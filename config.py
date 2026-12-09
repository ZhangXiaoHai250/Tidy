# -*- coding: utf-8 -*-
"""配置管理：分类列表、关键词规则、手动归类记录，持久化为 config.json"""
import json
import os
import sys
import time


def app_dir():
    """应用目录：脚本模式 = 源码目录；exe 模式 = exe 所在目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def resource_dir():
    """只读资源（字体/图标）目录。

    exe 模式下 PyInstaller 的 datas 解包在 _MEIPASS 临时目录，
    而非 exe 所在目录——此前打包版因此找不到字体与图标。
    """
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", None) or \
            os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def config_dir():
    """可写数据目录（config/语音模型等）。

    exe 模式放 %LOCALAPPDATA%\\Tidy，脚本模式放源码目录。
    旧版本用过 %LOCALAPPDATA%\\桌面图标面板，首次运行时自动迁移。
    """
    if getattr(sys, "frozen", False):
        local = os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
        base = os.path.join(local, "Tidy")
        old = os.path.join(local, "桌面图标面板")
        if not os.path.isdir(base) and os.path.isdir(old):
            try:
                os.rename(old, base)
            except OSError:
                pass
    else:
        base = app_dir()
    os.makedirs(base, exist_ok=True)
    return base


def config_path():
    """exe 模式下配置放 %LOCALAPPDATA%，避免散落在桌面。"""
    return os.path.join(config_dir(), "config.json")


CONFIG_PATH = config_path()

# ---------- 界面设置项（设置菜单） ----------
ICON_SIZE_MIN = 36       # 最小图标尺寸（原 72 的一半）
ICON_SIZE_MAX = 152
ICON_SIZE_DEFAULT = 104

ROW_GAP_MIN = 0          # 卡片行间距（视觉留白，不含文字行高）
ROW_GAP_MAX = 40
ROW_GAP_DEFAULT = 4

COL_GAP_MIN = 0          # 卡片左右间距（列间距）
COL_GAP_MAX = 48
COL_GAP_DEFAULT = 10

WAKE_WORD_DEFAULT = "Tidy"
WAKE_WORD_LEGACY = ("拾匣",)   # 旧品牌默认唤醒词，加载时迁移为新默认

# 屏幕边缘弹出按钮的停靠边（设置 → 外观）
TRIGGER_EDGE_DEFAULT = "right"
TRIGGER_EDGES = {"right": "右缘", "left": "左缘",
                 "top": "上缘", "bottom": "下缘"}


# 内置分类（普通分类 + 3 个特殊分类，特殊分类不可删除/重命名）
DEFAULT_CATEGORIES = [
    "游戏", "社交聊天", "浏览器", "开发工具",
    "办公学习", "影音娱乐", "系统工具", "其他工具",
    "视频", "图片",
    "文件夹", "特殊文件", "未分类",
]
SPECIAL_CATEGORIES = {"文件夹", "特殊文件", "未分类"}
# 旧版本配置迁移时补齐的分类
MIGRATE_CATEGORIES = ("视频", "图片")

# 内置路径规则：目标路径包含 match 时优先命中（在关键词规则之前判断）
BUILTIN_PATH_RULES = [
    {"match": "steamapps", "category": "游戏"},
    {"match": "steam", "category": "游戏"},
    {"match": "epic games", "category": "游戏"},
    {"match": "windowsapps", "category": "系统工具"},
]

# 内置关键词规则（首次运行时写入 config.json，用户可在面板里增删）
DEFAULT_KEYWORD_RULES = [
    {"keyword": "steam", "category": "游戏"},
    {"keyword": "epic", "category": "游戏"},
    {"keyword": "game", "category": "游戏"},
    {"keyword": "游戏", "category": "游戏"},
    {"keyword": "原神", "category": "游戏"},
    {"keyword": "微信", "category": "社交聊天"},
    {"keyword": "wechat", "category": "社交聊天"},
    {"keyword": "qq", "category": "社交聊天"},
    {"keyword": "tim", "category": "社交聊天"},
    {"keyword": "钉钉", "category": "社交聊天"},
    {"keyword": "飞书", "category": "社交聊天"},
    {"keyword": "discord", "category": "社交聊天"},
    {"keyword": "chrome", "category": "浏览器"},
    {"keyword": "edge", "category": "浏览器"},
    {"keyword": "firefox", "category": "浏览器"},
    {"keyword": "浏览器", "category": "浏览器"},
    {"keyword": "夸克", "category": "浏览器"},
    {"keyword": "vscode", "category": "开发工具"},
    {"keyword": "visual studio", "category": "开发工具"},
    {"keyword": "pycharm", "category": "开发工具"},
    {"keyword": "unity", "category": "开发工具"},
    {"keyword": "git", "category": "开发工具"},
    {"keyword": "navicat", "category": "开发工具"},
    {"keyword": "postman", "category": "开发工具"},
    {"keyword": "word", "category": "办公学习"},
    {"keyword": "excel", "category": "办公学习"},
    {"keyword": "powerpoint", "category": "办公学习"},
    {"keyword": "wps", "category": "办公学习"},
    {"keyword": "office", "category": "办公学习"},
    {"keyword": "notion", "category": "办公学习"},
    {"keyword": "obsidian", "category": "办公学习"},
    {"keyword": "xmind", "category": "办公学习"},
    {"keyword": "pdf", "category": "办公学习"},
    {"keyword": "网易云", "category": "影音娱乐"},
    {"keyword": "qq音乐", "category": "影音娱乐"},
    {"keyword": "potplayer", "category": "影音娱乐"},
    {"keyword": "哔哩", "category": "影音娱乐"},
    {"keyword": "bilibili", "category": "影音娱乐"},
    {"keyword": "爱奇艺", "category": "影音娱乐"},
    {"keyword": "优酷", "category": "影音娱乐"},
    {"keyword": "腾讯视频", "category": "影音娱乐"},
    {"keyword": "7-zip", "category": "系统工具"},
    {"keyword": "winrar", "category": "系统工具"},
    {"keyword": "bandizip", "category": "系统工具"},
    {"keyword": "everything", "category": "系统工具"},
    {"keyword": "snipaste", "category": "系统工具"},
    {"keyword": "utools", "category": "系统工具"},
    {"keyword": "火绒", "category": "系统工具"},
    {"keyword": "驱动", "category": "系统工具"},
]


class Config:
    def __init__(self):
        self.data = {
            "categories": list(DEFAULT_CATEGORIES),
            "rules": [dict(r) for r in DEFAULT_KEYWORD_RULES],
            "manual": {},   # {item_key: 分类名}  手动归类记录（右键设置）
            "icon_size": ICON_SIZE_DEFAULT,
            "gpu_accel": True,
            "row_gap": ROW_GAP_DEFAULT,
            "col_gap": COL_GAP_DEFAULT,
            "wake_enabled": False,
            "wake_word": WAKE_WORD_DEFAULT,
            "usage": {},    # {item_key: 启动次数}  用于「按使用频率排序」
            "last_used": {},  # {item_key: unix 时间戳}  体检「久未使用」用
            "pinned": [],   # 收藏（置顶）的 item_key，按收藏先后排序
            # 自动更新：启动时后台查 GitHub，有新版本弹提示
            "auto_update": True,
            "last_update_check": 0,   # unix 时间戳，12 小时内不重复检查
            # 游戏 / 全屏视频时暂停边缘按钮（普通全屏不受影响）
            "pause_in_game": True,
        }
        self.load()
        # 旧配置缺项补齐（不覆盖用户已保存的值）
        self.data.setdefault("theme", "暗色")
        self.data.setdefault("icon_size", ICON_SIZE_DEFAULT)
        self.data.setdefault("gpu_accel", True)
        self.data.setdefault("row_gap", ROW_GAP_DEFAULT)
        self.data.setdefault("col_gap", COL_GAP_DEFAULT)
        self.data.setdefault("wake_enabled", False)
        self.data.setdefault("wake_word", WAKE_WORD_DEFAULT)
        self.data.setdefault("trigger_edge", TRIGGER_EDGE_DEFAULT)
        self.data.setdefault("usage", {})
        self.data.setdefault("last_used", {})
        self.data.setdefault("pinned", [])
        self.data.setdefault("auto_update", True)
        self.data.setdefault("last_update_check", 0)
        self.data.setdefault("pause_in_game", True)
        if not isinstance(self.data.get("usage"), dict):
            self.data["usage"] = {}
        if not isinstance(self.data.get("last_used"), dict):
            self.data["last_used"] = {}
        if not isinstance(self.data.get("pinned"), list):
            self.data["pinned"] = []
        # 去重并丢掉空 key，收藏顺序保持用户收藏先后
        self.data["pinned"] = [k for k in dict.fromkeys(self.data["pinned"])
                               if isinstance(k, str) and k]
        self.data["icon_size"] = self.clamp_icon(self.data["icon_size"])
        self.data["row_gap"] = self.clamp_gap(self.data["row_gap"])
        self.data["col_gap"] = self.clamp_col_gap(self.data["col_gap"])
        self.data["wake_word"] = str(self.data["wake_word"] or
                                     WAKE_WORD_DEFAULT).strip() or \
            WAKE_WORD_DEFAULT
        # 旧品牌默认唤醒词 → 新默认（用户自定义过的其它词保持原样）
        if self.data["wake_word"] in WAKE_WORD_LEGACY:
            self.data["wake_word"] = WAKE_WORD_DEFAULT
        self.data["gpu_accel"] = bool(self.data["gpu_accel"])
        self.data["wake_enabled"] = bool(self.data["wake_enabled"])

    # ---------- 持久化 ----------
    def load(self):
        if os.path.isfile(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                if isinstance(saved, dict):
                    self.data.update(saved)
            except Exception:
                pass  # 配置损坏时回退默认值
            # 保证特殊分类始终存在
            for c in SPECIAL_CATEGORIES:
                if c not in self.data["categories"]:
                    self.data["categories"].append(c)
            # 旧配置迁移：补齐后加的分类（插到「文件夹」前面保持顺序）
            for c in MIGRATE_CATEGORIES:
                if c not in self.data["categories"]:
                    idx = self.data["categories"].index("文件夹") \
                        if "文件夹" in self.data["categories"] \
                        else len(self.data["categories"])
                    self.data["categories"].insert(idx, c)

    def save(self):
        try:
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print("配置保存失败:", e)

    # ---------- 界面设置 ----------
    @staticmethod
    def clamp_icon(px):
        try:
            px = int(px)
        except (TypeError, ValueError):
            px = ICON_SIZE_DEFAULT
        return max(ICON_SIZE_MIN, min(ICON_SIZE_MAX, px))

    def icon_size(self):
        return self.clamp_icon(self.data.get("icon_size", ICON_SIZE_DEFAULT))

    def set_icon_size(self, px):
        px = self.clamp_icon(px)
        if px != self.data.get("icon_size"):
            self.data["icon_size"] = px
            self.save()
        return px

    def gpu_accel(self):
        return bool(self.data.get("gpu_accel", True))

    def set_gpu_accel(self, on):
        on = bool(on)
        if on != self.data.get("gpu_accel"):
            self.data["gpu_accel"] = on
            self.save()
        return on

    @staticmethod
    def clamp_gap(px):
        try:
            px = int(px)
        except (TypeError, ValueError):
            px = ROW_GAP_DEFAULT
        return max(ROW_GAP_MIN, min(ROW_GAP_MAX, px))

    def row_gap(self):
        return self.clamp_gap(self.data.get("row_gap", ROW_GAP_DEFAULT))

    def set_row_gap(self, px):
        px = self.clamp_gap(px)
        if px != self.data.get("row_gap"):
            self.data["row_gap"] = px
            self.save()
        return px

    @staticmethod
    def clamp_col_gap(px):
        try:
            px = int(px)
        except (TypeError, ValueError):
            px = COL_GAP_DEFAULT
        return max(COL_GAP_MIN, min(COL_GAP_MAX, px))

    def col_gap(self):
        return self.clamp_col_gap(self.data.get("col_gap", COL_GAP_DEFAULT))

    def set_col_gap(self, px):
        px = self.clamp_col_gap(px)
        if px != self.data.get("col_gap"):
            self.data["col_gap"] = px
            self.save()
        return px

    # ---------- 语音唤醒 ----------
    def wake_enabled(self):
        return bool(self.data.get("wake_enabled", False))

    def set_wake_enabled(self, on):
        on = bool(on)
        if on != self.data.get("wake_enabled"):
            self.data["wake_enabled"] = on
            self.save()
        return on

    def wake_word(self):
        w = str(self.data.get("wake_word") or WAKE_WORD_DEFAULT).strip()
        return w or WAKE_WORD_DEFAULT

    def set_wake_word(self, word):
        word = (word or "").strip() or WAKE_WORD_DEFAULT
        if word != self.data.get("wake_word"):
            self.data["wake_word"] = word
            self.save()
        return word

    # ---------- 边缘弹出按钮位置 ----------
    def trigger_edge(self):
        v = self.data.get("trigger_edge", TRIGGER_EDGE_DEFAULT)
        return v if v in TRIGGER_EDGES else TRIGGER_EDGE_DEFAULT

    def set_trigger_edge(self, edge):
        """边缘非法时回落默认；实际变化才落盘。返回生效的边。"""
        if edge not in TRIGGER_EDGES:
            edge = TRIGGER_EDGE_DEFAULT
        if edge != self.data.get("trigger_edge"):
            self.data["trigger_edge"] = edge
            self.save()
        return edge

    # ---------- 游戏 / 全屏视频模式 ----------
    def pause_in_game(self):
        return bool(self.data.get("pause_in_game", True))

    def set_pause_in_game(self, on):
        on = bool(on)
        if on != self.data.get("pause_in_game"):
            self.data["pause_in_game"] = on
            self.save()
        return on

    # ---------- 分类 ----------
    def categories(self):
        return list(self.data["categories"])

    def add_category(self, name):
        name = name.strip()
        if name and name not in self.data["categories"]:
            self.data["categories"].append(name)
            self.save()
            return True
        return False

    def rename_category(self, old, new):
        new = new.strip()
        if not new or old in SPECIAL_CATEGORIES or new in self.data["categories"]:
            return False
        idx = self.data["categories"].index(old)
        self.data["categories"][idx] = new
        for k, v in self.data["manual"].items():
            if v == old:
                self.data["manual"][k] = new
        for r in self.data["rules"]:
            if r["category"] == old:
                r["category"] = new
        self.save()
        return True

    def delete_category(self, name):
        if name in SPECIAL_CATEGORIES or name not in self.data["categories"]:
            return False
        self.data["categories"].remove(name)
        # 该分类的手动归类失效 → 回到自动判定；规则同步删除
        self.data["manual"] = {k: v for k, v in self.data["manual"].items() if v != name}
        self.data["rules"] = [r for r in self.data["rules"] if r["category"] != name]
        self.save()
        return True

    def set_category_order(self, names):
        """按给定顺序整体重排普通分类（侧栏拖动排序的落库入口）。

        只认普通分类：names 里未出现的分类保持原有相对顺序排在其后，
        特殊分类（文件夹 / 特殊文件 / 未分类）始终固定在末尾。
        """
        cats = list(self.data["categories"])
        specials = [c for c in cats if c in SPECIAL_CATEGORIES]
        normal = [c for c in cats if c not in SPECIAL_CATEGORIES]
        ordered, seen = [], set()
        for c in (names or []):
            if c in normal and c not in seen:
                seen.add(c)
                ordered.append(c)
        ordered.extend(c for c in normal if c not in seen)
        new = ordered + specials
        if new != cats:
            self.data["categories"] = new
            self.save()
            return True
        return False

    def reorder_category(self, name, offset):
        """上移/下移普通分类（offset=-1 上移，+1 下移）。

        仅允许在非特殊区段内移动；越界返回 False。
        """
        cats = self.data["categories"]
        if name in SPECIAL_CATEGORIES or name not in cats:
            return False
        try:
            offset = 1 if offset > 0 else -1
            i = cats.index(name)
            first_special = len(cats)
            for idx, c in enumerate(cats):
                if c in SPECIAL_CATEGORIES:
                    first_special = idx
                    break
            j = i + offset
            if j < 0 or j >= first_special or i >= first_special:
                return False
            cats[i], cats[j] = cats[j], cats[i]
            self.save()
            return True
        except Exception:
            return False

    # ---------- 手动归类 ----------
    def manual_of(self, key):
        return self.data["manual"].get(key)

    def set_manual(self, key, category):
        if key:
            self.data["manual"][key] = category
            self.save()

    def set_manual_many(self, mapping):
        """批量手动归类，一次落盘（拖到分类/体检归类走这里）。"""
        if not mapping:
            return
        manual = self.data.setdefault("manual", {})
        for key, category in mapping.items():
            if key:
                manual[key] = category
        self.save()

    def clear_manual(self, key):
        if key in self.data["manual"]:
            del self.data["manual"][key]
            self.save()

    def clear_manual_many(self, keys):
        manual = self.data.setdefault("manual", {})
        hit = [k for k in keys if k in manual]
        if not hit:
            return 0
        for k in hit:
            del manual[k]
        self.save()
        return len(hit)

    def forget_item(self, key):
        """条目被删除后清掉手动归类与使用计数，避免配置里残留无效 key。"""
        self.forget_items([key])

    def forget_items(self, keys):
        keys = {k for k in (keys or []) if k}
        if not keys:
            return
        changed = False
        for field in ("manual", "usage", "last_used"):
            data = self.data.get(field) or {}
            hit = [k for k in keys if k in data]
            for k in hit:
                del data[k]
                changed = True
        pinned = self.data.get("pinned") or []
        left = [k for k in pinned if k not in keys]
        if len(left) != len(pinned):
            self.data["pinned"] = left
            changed = True
        if changed:
            self.save()

    # ---------- 使用频率 ----------
    def usage_count(self, key):
        try:
            return int(self.data.get("usage", {}).get(key, 0) or 0)
        except Exception:
            return 0

    def bump_usage(self, key):
        """启动一次 → 计数 +1，同时记录最后使用时间（体检用）。"""
        if not key:
            return 0
        usage = self.data.setdefault("usage", {})
        usage[key] = self.usage_count(key) + 1
        last = self.data.setdefault("last_used", {})
        last[key] = int(time.time())
        self.save()
        return usage[key]

    def last_used(self, key):
        """最后一次启动的时间戳；从未启动过返回 None。"""
        value = (self.data.get("last_used") or {}).get(key)
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    # ---------- 收藏 / 置顶 ----------
    def is_pinned(self, key):
        return bool(key) and key in (self.data.get("pinned") or [])

    def pinned_rank(self, key):
        """收藏顺序（越小越靠前）；未收藏返回一个很大的数。"""
        try:
            return (self.data.get("pinned") or []).index(key)
        except ValueError:
            return 10 ** 6

    def set_pinned_many(self, keys, on):
        """批量收藏 / 取消收藏，一次落盘；保持原有收藏顺序。"""
        keys = [k for k in dict.fromkeys(keys or []) if k]
        if not keys:
            return
        pinned = list(self.data.get("pinned") or [])
        before = list(pinned)
        if on:
            for k in keys:
                if k not in pinned:
                    pinned.append(k)
        else:
            drop = set(keys)
            pinned = [k for k in pinned if k not in drop]
        if pinned != before:
            self.data["pinned"] = pinned
            self.save()

    # ---------- 关键词规则 ----------
    def rules(self):
        return list(self.data["rules"])

    def set_rules(self, rules):
        cleaned = []
        for r in rules:
            kw = (r.get("keyword") or "").strip()
            cat = (r.get("category") or "").strip()
            if kw and cat in self.data["categories"]:
                cleaned.append({"keyword": kw, "category": cat})
        self.data["rules"] = cleaned
        self.save()
