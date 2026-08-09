# -*- coding: utf-8 -*-
"""
小米外场自动化测试工具 —— 程序入口
自动打电话 / 自动发短信 / 自动抓 QXDM log
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    # 冻结环境下屏蔽标准流为 None 导致的异常
    if getattr(sys, "frozen", False):
        if sys.stdout is None:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")
        if sys.stderr is None:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")
    try:
        from ui.main_window import run
        run()
    except Exception:  # noqa: BLE001
        import traceback
        msg = traceback.format_exc()
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox
            app = QApplication.instance() or QApplication(sys.argv)
            QMessageBox.critical(None, "启动失败", msg[:2000])
        except Exception:  # noqa: BLE001
            print(msg)
        log = os.path.join(os.path.dirname(sys.executable if getattr(sys, "frozen", False)
                                           else os.path.abspath(__file__)), "crash.log")
        try:
            with open(log, "a", encoding="utf-8") as f:
                f.write(msg + "\n")
        except Exception:  # noqa: BLE001
            pass
        sys.exit(1)


if __name__ == "__main__":
    main()
