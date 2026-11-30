# -*- coding: utf-8 -*-
"""自动分类：手动归类 > 类型默认 > 内置路径规则 > 关键词规则 > 未分类"""
import os

from config import BUILTIN_PATH_RULES

VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm",
              ".m4v", ".ts", ".rmvb", ".mpg", ".mpeg", ".3gp"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".ico",
              ".tif", ".tiff", ".svg", ".heic", ".psd"}


def classify(item, cfg):
    """返回 item 应归属的分类名，并写入 item.category。"""
    # 1. 手动归类优先（右键设置的记录永久生效）
    manual = cfg.manual_of(item.key)
    if manual and manual in cfg.categories():
        item.category = manual
        return item.category

    # 2. 类型默认：文件夹 / 视频图片（按扩展名）/ 其它普通文件
    if item.type == "folder":
        item.category = "文件夹"
        return item.category
    if item.type == "file":
        ext = os.path.splitext(item.path)[1].lower()
        if ext in VIDEO_EXTS:
            item.category = "视频"
            return item.category
        if ext in IMAGE_EXTS:
            item.category = "图片"
            return item.category
        item.category = "特殊文件"
        return item.category

    # 3. 内置路径规则（目标 exe 所在目录特征）
    t = (item.target or "").lower()
    p = (item.path or "").lower()
    for r in BUILTIN_PATH_RULES:
        m = r["match"].lower()
        if m in t or m in p:
            item.category = r["category"]
            return item.category

    # 4. 用户关键词规则（名称 + 目标路径 + 桌面路径里找关键词）
    text = (item.name + " " + item.target + " " + item.path).lower()
    for r in cfg.rules():
        if r["keyword"].lower() in text:
            item.category = r["category"]
            return item.category

    # 5. 兜底
    item.category = "未分类"
    return item.category
