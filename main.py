# -*- coding: utf-8 -*-
"""Tidy（桌面图标收纳面板）- 入口
--autostart : 开机自启时使用，不弹主面板，由边缘箭头/托盘唤出
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtWidgets import QApplication, QStyleFactory
from PySide6.QtCore import Qt, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from ui_main import MainWindow
import version


# 单实例标识：第二个实例把「show」消息发给已有实例后立即退出，
# 避免出现两个边缘箭头互相遮挡（用户反馈「侧边栏无法正常弹出」的诱因之一）
INSTANCE_KEY = "tidy.single.instance"


def _app_stamp():
    """当前代码（或打包后的 exe）的构建时间戳。

    用于识别「常驻实例跑的是旧代码」：自启实例在开机后一直活着，模块只
    导入一次，此后改动的源码对它无效；此时双击图标只会把 show 转发给它，
    表现就是「改了没反应」。源码模式取全部 .py 的最新 mtime，打包模式取
    exe 自身 mtime。"""
    if getattr(sys, "frozen", False):
        try:
            return os.path.getmtime(sys.executable)
        except OSError:
            return 0.0
    base = os.path.dirname(os.path.abspath(__file__))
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


def _is_stale(boot_stamp):
    """磁盘上的代码是否比本进程启动时更新。"""
    try:
        return _app_stamp() > boot_stamp + 0.001
    except Exception:
        return False


def _notify_existing():
    """已有实例在运行时通知其显示面板。

    返回值：'ok' 同版本实例已弹面板 / 'stale' 旧实例正在让位 / None 无实例。
    旧版本实例不会回话，此时按 'ok' 处理。"""
    sock = QLocalSocket()
    sock.connectToServer(INSTANCE_KEY)
    if not sock.waitForConnected(250):
        return None
    sock.write(b"show\n")
    sock.waitForBytesWritten(250)
    reply = b""
    if sock.waitForReadyRead(400):
        reply = bytes(sock.readAll())
    sock.disconnectFromServer()
    return "stale" if b"stale" in reply else "ok"


def _server_alive():
    sock = QLocalSocket()
    sock.connectToServer(INSTANCE_KEY)
    alive = sock.waitForConnected(120)
    if alive:
        sock.disconnectFromServer()
    return alive


def _wait_handover(timeout=2.0):
    """等已有实例让出单实例名。

    老实例发现自己是旧代码时会先 server.close() 再退出；这里轮询到它
    彻底消失即返回 True（本进程接管），超时返回 False（本进程退出）。"""
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if not _server_alive():
            return True
        time.sleep(0.08)
    return False


def _crash_log(func):
    """exe 模式下把未捕获异常写到日志，方便排查。"""
    try:
        func()
    except SystemExit:
        raise
    except Exception:
        import traceback
        tb = traceback.format_exc()
        try:
            from config import config_path
            log = os.path.join(os.path.dirname(config_path()), "crash.log")
            with open(log, "w", encoding="utf-8") as f:
                f.write(tb)
        except Exception:
            pass
        raise


def main():
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("Tidy")
    app.setApplicationVersion(version.__version__)
    app.setQuitOnLastWindowClosed(False)  # 关闭窗口 = 保留托盘与右缘箭头

    # Windows 11 原生样式会给右键菜单额外绘制一层右下角投影：QSS 圆角之外的
    # 四角本是透明的，这层投影就从圆角缺口透出来，表现为角上的灰黑色边
    # （Qt 的 NoDropShadowWindowHint / WA_TranslucentBackground 都去不掉）。
    # 换用 windowsvista 基础样式不再绘制这层投影；界面其余部分全部由 QSS 与
    # 自绘控件决定，实测主界面、对话框外观不变。须在创建任何控件之前切换。
    if sys.platform == "win32" and "windowsvista" in QStyleFactory.keys():
        app.setStyle("windowsvista")

    boot_stamp = _app_stamp()
    state = _notify_existing()
    if state == "ok":
        return                      # 已有同版本实例，交给它弹面板
    if state == "stale" and not _wait_handover():
        return                      # 旧实例没能让位，本次放弃（可再点一次）
    server = QLocalServer()
    QLocalServer.removeServer(INSTANCE_KEY)
    server.listen(INSTANCE_KEY)

    w = MainWindow()
    if "--autostart" in sys.argv:
        pass                # 自启：不弹面板，只留边缘箭头与托盘
    else:
        w.show_animated()   # 启动即带淡入+滑入过渡

    def _read():
        client = server.nextPendingConnection()
        if client is None:
            return
        # 每个转发进来的实例都会留下一个 QLocalSocket；不释放会随启动次数累积
        client.disconnected.connect(client.deleteLater)

        def _on_ready():
            if b"show" not in bytes(client.readAll()):
                return
            if _is_stale(boot_stamp):
                # 本实例是旧代码：先回话并让出单实例名，再退出，
                # 让新进程接管——否则用户永远看到这一份老界面
                server.close()
                try:
                    client.write(b"stale\n")
                    client.flush()
                    client.waitForBytesWritten(200)
                    client.disconnectFromServer()
                except Exception:
                    pass
                QTimer.singleShot(120, w._quit_app)
                return
            try:
                client.write(b"ok\n")
                client.flush()
            except Exception:
                pass
            w._show_from_tray()
            client.deleteLater()
        client.readyRead.connect(_on_ready)
    server.newConnection.connect(_read)

    sys.exit(app.exec())


if __name__ == "__main__":
    _crash_log(main)
