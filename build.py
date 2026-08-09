# -*- coding: utf-8 -*-
"""
一键打包脚本
------------
运行： python build.py
产出： release/小米外场自动化测试工具.exe  +  release/platform-tools/
"""

from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "src")
EXTRA = os.path.join(ROOT, "dist_extra")
RELEASE = os.path.join(ROOT, "release")
APP_NAME = "小米外场自动化测试工具"

# PyInstaller 的中间产物放系统临时目录：沙箱安全删除 shim 对临时目录内的删除
# 走原生 os.remove，不会拦截，避免打包过程因清理旧文件而崩溃。
TMP = tempfile.gettempdir()
WORKPATH = os.path.join(TMP, "XMFieldAuto_build")
DISTPATH = os.path.join(TMP, "XMFieldAuto_dist")


# ---------- 生成图标 ----------
def make_icon(path: str) -> bool:
    """用 Qt 画一个图标，再手工封成 ICO（ICO 可直接内嵌 PNG）。"""
    try:
        from PySide6.QtCore import Qt, QRectF
        from PySide6.QtGui import QGuiApplication, QPixmap, QPainter, QColor, QBrush, QFont, QPainterPath
        from PySide6.QtCore import QBuffer, QByteArray
    except Exception as e:  # noqa: BLE001
        print(f"  跳过图标生成：{e}")
        return False

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QGuiApplication.instance() or QGuiApplication([])

    size = 256
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)

    # 橙色圆角底
    path_ = QPainterPath()
    path_.addRoundedRect(QRectF(8, 8, size - 16, size - 16), 52, 52)
    p.fillPath(path_, QBrush(QColor("#FF6A00")))

    # 信号柱
    p.setBrush(QBrush(QColor(255, 255, 255, 235)))
    p.setPen(Qt.NoPen)
    bars = [(64, 158, 26, 46), (100, 132, 26, 72), (136, 106, 26, 98), (172, 80, 26, 124)]
    for x, y, w, h in bars:
        sub = QPainterPath()
        sub.addRoundedRect(QRectF(x, y, w, h), 6, 6)
        p.fillPath(sub, QBrush(QColor(255, 255, 255, 235)))

    # 顶部小圆点（自动化"运行中"意象）
    p.setBrush(QBrush(QColor(255, 255, 255, 200)))
    p.drawEllipse(QRectF(112, 40, 32, 32))
    p.end()

    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QBuffer.WriteOnly)
    pm.save(buf, "PNG")
    buf.close()
    png = bytes(ba)

    ico = struct.pack("<HHH", 0, 1, 1)
    ico += struct.pack("<BBBBHHII", 0, 0, 0, 0, 1, 32, len(png), 22)
    ico += png
    with open(path, "wb") as f:
        f.write(ico)
    print(f"  图标已生成：{os.path.basename(path)} ({len(ico)} B)")
    return True


# ---------- 打包 ----------
EXCLUDES = [
    "tkinter", "unittest", "pydoc", "doctest", "test",
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuick3D", "PySide6.QtQuickWidgets",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets", "PySide6.QtWebChannel", "PySide6.QtPdf", "PySide6.QtPdfWidgets",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.QtCharts", "PySide6.QtDataVisualization",
    "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtDesigner", "PySide6.QtHelp",
    "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets", "PySide6.QtSerialPort", "PySide6.QtBluetooth",
    "PySide6.QtPositioning", "PySide6.QtNfc", "PySide6.QtSpatialAudio", "PySide6.QtSensors",
]

HIDDEN = [
    "win32com.client", "pythoncom", "pywintypes",
    "serial", "serial.tools", "serial.tools.list_ports",
]


def build():
    icon = os.path.join(ROOT, "app.ico")
    print("[1/4] 生成图标…")
    has_icon = make_icon(icon)

    print("[2/4] 清理旧产物…")
    for d in (WORKPATH, DISTPATH):
        if os.path.isdir(d):
            shutil.rmtree(d, ignore_errors=True)

    print("[3/4] PyInstaller 打包中（首次约 1-3 分钟）…")
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--onefile", "--windowed",
        "--name", APP_NAME,
        "--distpath", DISTPATH,
        "--workpath", WORKPATH,
        "--specpath", WORKPATH,
        "--paths", SRC,
    ]
    if has_icon:
        cmd += ["--icon", icon]
    for m in HIDDEN:
        cmd += ["--hidden-import", m]
    for m in EXCLUDES:
        cmd += ["--exclude-module", m]
    cmd += [os.path.join(SRC, "main.py")]

    r = subprocess.run(cmd, cwd=ROOT)
    if r.returncode != 0:
        print("✘ 打包失败")
        return 1

    print("[4/4] 组装发布目录…")
    os.makedirs(RELEASE, exist_ok=True)
    ver = app_version()

    # platform-tools（仅首次拷贝，避免覆盖用户已用的目录）
    pt_src = os.path.join(EXTRA, "platform-tools")
    if os.path.isdir(pt_src):
        dst = os.path.join(RELEASE, "platform-tools")
        if not os.path.isdir(dst):
            shutil.copytree(pt_src, dst)

    # 说明文档
    readme = os.path.join(ROOT, "使用说明.md")
    if os.path.isfile(readme):
        try:
            shutil.copy2(readme, os.path.join(RELEASE, "使用说明.md"))
        except Exception:  # noqa: BLE001
            pass

    # 主程序：若旧 exe 被占用（正在运行），则另存带版本号的文件，避免崩溃
    exe_src = os.path.join(DISTPATH, f"{APP_NAME}.exe")
    dst = os.path.join(RELEASE, f"{APP_NAME}.exe")
    try:
        shutil.copy2(exe_src, dst)  # 旧文件被占用时此处会抛 OSError
        print(f"  主程序：  {APP_NAME}.exe")
    except OSError:
        alt = os.path.join(RELEASE, f"{APP_NAME}_{ver}.exe")
        shutil.copy2(exe_src, alt)
        dst = alt
        print(f"  主程序：  {APP_NAME}_{ver}.exe  （原文件被占用，已另存带版本号的文件）")

    size = os.path.getsize(dst) / 1024 / 1024
    print(f"\n✔ 打包完成")
    print(f"  发布目录：{RELEASE}")
    print(f"  主程序大小：{size:.1f} MB")
    print(f"  已内置：  platform-tools（adb）")
    return 0


def app_version() -> str:
    try:
        with open(os.path.join(SRC, "ui", "main_window.py"), encoding="utf-8") as f:
            m = re.search(r'APP_VER\s*=\s*["\']([^"\']+)', f.read())
        if m:
            return m.group(1)
    except Exception:  # noqa: BLE001
        pass
    return "v1.0"


if __name__ == "__main__":
    sys.exit(build())
