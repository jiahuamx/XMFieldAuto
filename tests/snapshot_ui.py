# -*- coding: utf-8 -*-
"""离屏渲染界面预览图，用于文档/汇报。"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
OUT = os.path.join(ROOT, "preview")
os.makedirs(OUT, exist_ok=True)

sys.path.insert(0, SRC)
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication, QTabWidget  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QFont, QFontDatabase  # noqa: E402

from ui.main_window import MainWindow, QSS  # noqa: E402
from core.runner import RoundRecord  # noqa: E402


CJK_CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\NotoSansSC-VF.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
]


def load_cjk_font() -> str:
    """显式加载中文字体文件，避免 offscreen 环境下系统字体匹配失败导致 tofu。"""
    for path in CJK_CANDIDATES:
        if not os.path.isfile(path):
            continue
        fid = QFontDatabase.addApplicationFont(path)
        if fid == -1:
            continue
        families = QFontDatabase.applicationFontFamilies(fid)
        if families:
            print(f"已加载字体: {families[0]} ({path})")
            return families[0]
    print("⚠ 未找到/无法加载 CJK 字体，回退到 Microsoft YaHei UI")
    return "Microsoft YaHei UI"


def main():
    app = QApplication(sys.argv)
    family = load_cjk_font()
    app.setFont(QFont(family, 9))
    app.setStyleSheet(QSS)
    # 用 !important 强制覆盖 QSS 里的西文回退字体，确保中文正常显示
    app.setStyleSheet(app.styleSheet() + f"\n* {{ font-family: '{family}' !important; }}")
    app.setStyleSheet(
        app.styleSheet()
        + f"\nQPlainTextEdit#console {{ font-family: 'Cascadia Mono', 'Consolas', '{family}', monospace !important; }}"
    )
    w = MainWindow()
    w.resize(1280, 810)
    w.show()

    # 样例数据
    w.cb_device.clear()
    w.cb_device.addItem("Xiaomi 15 Pro (a1b2c3d4)  [Android 15 / HyperOS 2.0]")
    w.lb_status.setText("● 已连接 1 台")
    w.lb_status.setStyleSheet("color:#0a7d35;font-weight:600;")
    w.lb_qxdm.setText("QXDM：QXDM5 / QUTS Python API（推荐）")

    w.console.clear()
    for line in [
        "[14:30:12] ✔ 发现 1 台可用设备：Xiaomi 15 Pro (a1b2c3d4)  [Android 15 / HyperOS 2.0]",
        "[14:30:15] === 会话目录：D:\\Results\\session_20260808_143015",
        "[14:30:15] 正在启动 QXDM 抓取…",
        "[14:30:16] [QXDM] 自动选用后端：QXDM5 / QUTS Python API（推荐）",
        "[14:30:18] [QXDM] 匹配到 Diag 端口 COM12",
        "[14:30:19] [QXDM] 已加载配置 field_test_5g.dmc",
        "[14:30:20] [QXDM] 已连接设备，开始抓取",
        "[14:30:20] QXDM 抓取已就绪",
        "[14:30:20] ───── 第 1 轮 / 目标 10086 ─────",
        "[14:30:21] [拨号] 已呼出 10086，等待接通（最长 30s）",
        "[14:30:26] [拨号] 已接通（4.8s），保持 15s",
        "[14:30:41] ✔ 通话成功：接通4.8s后保持15.0s；记录[OUTGOING/15s]",
        "[14:30:45] [短信] 已点击发送按钮 @(986, 1842)",
        "[14:30:48] ✔ 短信成功：已发送（1条分片）",
        "[14:30:49] [QXDM] 已保存 ...\\qxdm\\round_0001_10086.hdf",
        "[14:30:49] 等待 10s 后进入下一轮…",
        "[14:30:59] ───── 第 2 轮 / 目标 10010 ─────",
        "[14:31:00] [拨号] 已呼出 10010，等待接通（最长 30s）",
        "[14:31:05] [拨号] 已接通（4.2s），保持 15s",
    ]:
        w.console.appendPlainText(line)

    rows = [
        RoundRecord(1, "10086", "2026-08-08 14:30:20", "PASS",
                    "接通4.8s后保持15.0s；记录[OUTGOING/15s]", "PASS", "已发送（1条分片）",
                    "CALL_0001_10086_20260808-143020_PASS.log",
                    "CALL_0001_10086_20260808-143020_PASS.hdf",
                    "SMS_0001_10086_20260808-143025_PASS.log",
                    "SMS_0001_10086_20260808-143025_PASS.hdf",
                    "", 28.6),
        RoundRecord(2, "10010", "2026-08-08 14:30:59", "PASS",
                    "接通4.2s后保持15.0s；记录[OUTGOING/15s]", "PASS", "已发送（1条分片）",
                    "CALL_0002_10010_20260808-143059_PASS.log",
                    "CALL_0002_10010_20260808-143059_PASS.hdf",
                    "SMS_0002_10010_20260808-143104_PASS.log",
                    "SMS_0002_10010_20260808-143104_PASS.hdf",
                    "", 27.9),
        RoundRecord(3, "10086", "2026-08-08 14:31:38", "FAIL",
                    "30s 内未接通", "PASS", "已发送（1条分片）",
                    "CALL_0003_10086_20260808-143138_FAIL.log",
                    "CALL_0003_10086_20260808-143138_FAIL.hdf",
                    "SMS_0003_10086_20260808-143143_PASS.log",
                    "SMS_0003_10086_20260808-143143_PASS.hdf",
                    "截图+logcat", 41.2),
    ]
    for r in rows:
        w.add_row(r)
    w.pbar.setMaximum(50)
    w.pbar.setValue(3)
    w.lb_stat.setText("3/50 轮")
    w.btn_start.setEnabled(False)
    w.btn_pause.setEnabled(True)
    w.btn_stop.setEnabled(True)

    app.processEvents()

    def grab(name):
        app.processEvents()
        pm = w.grab()
        p = os.path.join(OUT, name)
        ok = pm.save(p, "PNG")
        print(f"save {name}: {ok}  {os.path.getsize(p)}B")

    tabs = w.findChild(QTabWidget)
    tabs.setCurrentIndex(0); grab("01_运行日志.png")
    tabs.setCurrentIndex(1); grab("02_结果明细.png")
    tabs.setCurrentIndex(2); grab("03_QXDM设置.png")

    return 0


if __name__ == "__main__":
    sys.exit(main())
