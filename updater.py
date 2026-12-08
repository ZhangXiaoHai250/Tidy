# -*- coding: utf-8 -*-
"""自动更新检查：GitHub Releases → Tags → main 分支提交。

检查顺序（一级不可用就退一级，全部不可用才报错）：
1. Release：仓库发布了 Release 就取 `releases/latest` 的 tag_name 与更新说明；
2. Tag：只打了标签没建 Release，取 tags 列表里最新的一个；
3. 提交：两者都没有时，比较 main 分支最新提交时间与本地构建时间，
   避免「刚提交了新功能但还没打标签」时检查不到更新。

网络层只依赖标准库 urllib；任何失败抛 UpdateError，由界面决定是否提示，
本模块自己不弹窗、不写配置。
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

import version

OWNER = "ZhangXiaoHai250"
REPO = "Tidy"
API_ROOT = "https://api.github.com/repos/%s/%s" % (OWNER, REPO)
WEB_ROOT = "https://github.com/%s/%s" % (OWNER, REPO)
RELEASES_URL = WEB_ROOT + "/releases"
TAGS_URL = WEB_ROOT + "/tags"
TIMEOUT = 8.0
USER_AGENT = "Tidy-Updater/1.0 (+%s)" % WEB_ROOT
MAX_JSON = 512 * 1024


class UpdateError(Exception):
    """网络 / 解析失败（与「已经是最新版本」区分开）。"""


class UpdateInfo(object):
    """一次检查的结果。version 是远端版本标识（tag 或 main@abcdef1）。"""

    __slots__ = ("version", "current", "url", "notes", "date", "source",
                 "asset_url", "asset_name", "asset_size")

    def __init__(self, version="", current="", url="", notes="", date="",
                 source="", asset_url="", asset_name="", asset_size=0):
        self.version = version
        self.current = current
        self.url = url
        self.notes = notes
        self.date = date
        self.source = source          # release / tag / commit
        self.asset_url = asset_url    # 可直接下载的安装包（exe），可空
        self.asset_name = asset_name
        self.asset_size = asset_size

    def __repr__(self):
        return "<UpdateInfo %s (%s)>" % (self.version, self.source)


# ---------------- 网络 ----------------
def _open(req, timeout=TIMEOUT):
    """打开请求：先用系统代理，代理不可用时再直连一次。

    不少机器上系统代理（注册表里的 127.0.0.1:xxxx）指向已退出的代理软件，
    此时直连反而能通；两种都失败才报错。
    """
    last = None
    try:
        proxies = urllib.request.getproxies()
    except Exception:
        proxies = {}
    attempts = (False, True) if (proxies.get("https") or proxies.get("http")) \
        else (False,)
    for no_proxy in attempts:
        try:
            opener = urllib.request.build_opener(
                *([urllib.request.ProxyHandler({})] if no_proxy else []))
            return opener.open(req, timeout=timeout)
        except urllib.error.HTTPError:
            raise
        except Exception as e:
            last = e
    raise UpdateError("无法连接 GitHub：%s"
                      % (last or "网络不可用"))


def _get_json(path, timeout=TIMEOUT, missing_ok=False):
    """GET api.github.com + path；404 且 missing_ok 时返回 None。"""
    url = API_ROOT + path
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/vnd.github+json",
        "Cache-Control": "no-cache",
    })
    try:
        with _open(req, timeout) as resp:
            raw = resp.read(MAX_JSON)
    except urllib.error.HTTPError as e:
        if e.code == 404 and missing_ok:
            return None
        if e.code in (403, 429):
            raise UpdateError("GitHub 接口限流（HTTP %d），请稍后再试" % e.code)
        raise UpdateError("GitHub 返回 HTTP %d" % e.code)
    except UpdateError:
        raise
    except Exception as e:
        raise UpdateError("无法连接 GitHub：%s" % (e or e.__class__.__name__))
    try:
        return json.loads(raw.decode("utf-8", "ignore"))
    except Exception:
        raise UpdateError("GitHub 返回内容无法解析")


# ---------------- 版本比较 ----------------
def parse_version(text):
    """'v1.2.3' / '1.2' → (1, 2, 0)；解析不出数字返回 None。"""
    m = re.search(r"(\d+(?:\.\d+){0,2})", str(text or ""))
    if not m:
        return None
    parts = [int(x) for x in m.group(1).split(".")]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def is_newer(remote, current):
    """远端版本是否比本地新（只比数字段，tag 前缀 v 忽略）。"""
    rv, cv = parse_version(remote), parse_version(current)
    if rv is None or cv is None:
        return False
    return rv > cv


def local_build_time():
    """本地构建时间戳（秒）。打包=exe 的 mtime；源码=最新 .py 的 mtime。"""
    if getattr(sys, "frozen", False):
        try:
            return os.path.getmtime(sys.executable)
        except OSError:
            return 0.0
    if version.BUILD_TIME:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
            try:
                return time.mktime(time.strptime(version.BUILD_TIME, fmt))
            except Exception:
                pass
    base = os.path.dirname(os.path.abspath(version.__file__))
    newest = 0.0
    try:
        for name in os.listdir(base):
            if name.endswith(".py"):
                try:
                    newest = max(newest, os.path.getmtime(
                        os.path.join(base, name)))
                except OSError:
                    pass
    except OSError:
        pass
    return newest


def _parse_iso(text):
    """GitHub 的 2026-12-08T03:04:05Z（UTC）→ 本地时间戳。"""
    if not text:
        return 0.0
    import calendar
    t = str(text).strip().replace("Z", "")
    t = t.split(".")[0].replace("T", " ")
    try:
        return float(calendar.timegm(time.strptime(t, "%Y-%m-%d %H:%M:%S")))
    except Exception:
        return 0.0


def _pick_asset(release):
    """Release 里的 Windows 安装包：优先 Tidy*.exe。"""
    best = None
    for a in (release.get("assets") or []):
        name = str(a.get("name") or "")
        low = name.lower()
        if not low.endswith(".exe"):
            continue
        score = 0
        if "tidy" in low:
            score += 2
        if "setup" in low or "install" in low:
            score -= 1
        if best is None or score > best[0]:
            best = (score, a)
    if best is None:
        return None
    return best[1]


# ---------------- 对外：检查 ----------------
def check(timeout=TIMEOUT):
    """检查是否有新版本。

    返回 UpdateInfo（有新版本）或 None（已是最新）；
    连不上 GitHub / 解析失败抛 UpdateError。
    """
    current = version.__version__
    errors = []

    # 1) Release
    rel = None
    try:
        rel = _get_json("/releases/latest", timeout, missing_ok=True)
    except UpdateError as e:
        errors.append(e)
    if isinstance(rel, dict) and rel.get("tag_name"):
        tag = str(rel["tag_name"])
        if is_newer(tag, current):
            asset = _pick_asset(rel)
            return UpdateInfo(
                version=tag if tag.lower().startswith("v") else "v" + tag,
                current=current,
                url=rel.get("html_url") or RELEASES_URL,
                notes=(rel.get("body") or "").strip(),
                date=str(rel.get("published_at") or "")[:10],
                source="release",
                asset_url=(asset or {}).get("browser_download_url", ""),
                asset_name=(asset or {}).get("name", ""),
                asset_size=int((asset or {}).get("size") or 0),
            )
        return None          # 有 Release 且不比本地新

    # 2) Tag
    tags = None
    try:
        tags = _get_json("/tags?per_page=10", timeout, missing_ok=True)
    except UpdateError as e:
        errors.append(e)
    if isinstance(tags, list) and tags:
        tag = str(tags[0].get("name") or "")
        if tag and is_newer(tag, current):
            return UpdateInfo(
                version=tag if tag.lower().startswith("v") else "v" + tag,
                current=current,
                url=TAGS_URL,
                notes="",
                date="",
                source="tag",
            )
        if tag:
            return None

    # 3) main 分支最新提交（没有标签时用构建时间判断）
    commits = None
    try:
        commits = _get_json("/commits?sha=main&per_page=1", timeout,
                            missing_ok=True)
    except UpdateError as e:
        errors.append(e)
    if isinstance(commits, list) and commits:
        c = commits[0]
        cdate = ((c.get("commit") or {}).get("committer") or {}).get("date")
        remote_ts = _parse_iso(cdate)
        local_ts = local_build_time()
        sha = str(c.get("sha") or "")[:7]
        if remote_ts and local_ts and remote_ts > local_ts + 3600:
            return UpdateInfo(
                version="main@" + (sha or "latest"),
                current=current,
                url=str(c.get("html_url") or WEB_ROOT + "/commits/main"),
                notes="开发分支有新提交（尚未打版本标签）。",
                date=str(cdate or "")[:10],
                source="commit",
            )
        return None

    if errors:
        raise UpdateError(str(errors[0]))
    # 仓库为空 / 无提交：当作没有更新
    return None


# ---------------- 下载与安装 ----------------
def download(url, dest, progress=None, timeout=60.0):
    """流式下载到 dest；progress(done, total) 供界面显示进度。

    total 未知时为 0。返回写入字节数。
    """
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    done = 0
    try:
        with _open(req, timeout) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            tmp = dest + ".part"
            with open(tmp, "wb") as f:
                while True:
                    chunk = resp.read(128 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if progress is not None:
                        try:
                            progress(done, total)
                        except Exception:
                            pass
            os.replace(tmp, dest)
    except Exception as e:
        raise UpdateError("下载失败：%s" % (e or e.__class__.__name__))
    return done


_INSTALL_PS1 = r"""$ErrorActionPreference = 'SilentlyContinue'
$target = '@TARGET@'
$new = '@NEW@'
$pid_old = @PID@
$deadline = (Get-Date).AddSeconds(60)
while ((Get-Process -Id $pid_old -ErrorAction SilentlyContinue) -and
       ((Get-Date) -lt $deadline)) {
    Start-Sleep -Milliseconds 400
}
Start-Sleep -Milliseconds 500
$ok = $false
for ($i = 0; $i -lt 12; $i++) {
    Copy-Item -LiteralPath $new -Destination ($target + '.new') -Force -ErrorAction SilentlyContinue
    if (Test-Path -LiteralPath ($target + '.new')) {
        Copy-Item -LiteralPath $target -Destination ($target + '.bak') -Force -ErrorAction SilentlyContinue
        Move-Item -LiteralPath ($target + '.new') -Destination $target -Force -ErrorAction SilentlyContinue
        if (Test-Path -LiteralPath $target) { $ok = $true; break }
    }
    Start-Sleep -Milliseconds 500
}
if ($ok) { Start-Process -FilePath $target }
Remove-Item -LiteralPath $new -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath ($target + '.new') -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force -ErrorAction SilentlyContinue
"""


def install_and_restart(new_exe, target_exe, pid, work_dir=None):
    """用 PowerShell 脚本「等旧进程退出 → 备份 → 覆盖 → 启动新版本」。

    调用方负责在返回后退出应用。脚本以 UTF-8(BOM) 落盘，中文路径可用。
    """
    if not getattr(sys, "frozen", False):
        raise UpdateError("源码模式不支持自动替换，请手动替换文件")
    script = _INSTALL_PS1.replace("@TARGET@", target_exe.replace("'", "''")) \
        .replace("@NEW@", new_exe.replace("'", "''")) \
        .replace("@PID@", str(int(pid)))
    work = work_dir or os.path.dirname(new_exe)
    path = os.path.join(work, "tidy_update.ps1")
    with open(path, "w", encoding="utf-8-sig") as f:
        f.write(script)
    import subprocess
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    subprocess.Popen(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
         "-WindowStyle", "Hidden", "-File", path],
        creationflags=flags, close_fds=True)
    return path
