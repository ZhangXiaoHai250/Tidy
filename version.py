# -*- coding: utf-8 -*-
"""版本信息（唯一的版本号来源）。

发布新版本时：
1. 改这里的 __version__（如 1.2.0）；
2. 提交后打标签 `v1.2.0` 并推送（tag 与 __version__ 保持一致最省心）：
       git tag v1.2.0 && git push origin v1.2.0
3. 仓库有 Release 时优先读 Release 的 tag，没有 Release 时读 tags，
   两者都没有才退回比较 main 分支最新提交时间。
"""

APP_NAME = "Tidy"
APP_TITLE = "Tidy 桌面图标收纳面板"

# 语义化版本：主版本.次版本.修订号
__version__ = "1.2.0"

# 打包时可选写入构建时间（留空则运行时按 exe / 源码的修改时间推断）
BUILD_TIME = ""

# 打包时可选写入构建对应的提交号（留空则按构建时间推断）
BUILD_SHA = ""


def version_tuple(text=None):
    """'v1.2.3' / '1.2' → (1, 2, 0)；解析不出数字时返回 None。"""
    import re
    m = re.search(r"(\d+(?:\.\d+){0,2})", str(text if text is not None
                                            else __version__))
    if not m:
        return None
    parts = [int(x) for x in m.group(1).split(".")]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def version_text():
    """界面展示用：v1.2.0"""
    return "v" + __version__
