# -*- coding: utf-8 -*-
"""DIAG 自检逻辑回归测试。"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from core.adb import CmdResult
from core.qxdm import diag_selfcheck, QxdmConfig


class MockAdb:
    def __init__(self, usb_config="diag,adb", has_mdlog=True):
        self.usb_config = usb_config
        self.has_mdlog = has_mdlog

    def shell(self, serial, cmd, timeout=15):
        c = cmd
        if "echo __ok__" in c:
            return CmdResult(0, "__ok__\n", "")
        if "sys.usb.config" in c:
            return CmdResult(0, self.usb_config + "\n", "")
        if "diag_mdlog" in c:
            return CmdResult(0, "/system/bin/diag_mdlog\n" if self.has_mdlog else "", "")
        return CmdResult(0, "", "")


def main():
    # 场景 A：手机带 diag_mdlog，DIAG 已开 -> 可抓（mdlog）
    qxdm_module = __import__("core.qxdm", fromlist=["_pc_has_diag_port"])
    qxdm_module._pc_has_diag_port = lambda: False
    r = diag_selfcheck("MOCK1", MockAdb("diag,adb", True))
    print("场景A verdict:", r["verdict"], "| level:", r["level"], "| mdlog:", r["diag_mdlog"])
    assert r["adb_ok"] is True
    assert r["diag_mdlog"] is True
    assert r["level"] == "ok"
    assert "diag_mdlog" in r["verdict"]

    # 场景 B：DIAG 没开 -> 不能抓
    r = diag_selfcheck("MOCK2", MockAdb("adb", False))
    print("场景B verdict:", r["verdict"], "| level:", r["level"])
    assert r["level"] == "error"
    assert "未打开" in r["verdict"]
    assert len(r["steps"]) >= 2

    # 场景 C：DIAG 开着但手机没 mdlog，电脑有 Diag 口，无 QXDM 后端 -> warn
    qxdm_module._pc_has_diag_port = lambda: True
    r = diag_selfcheck("MOCK3", MockAdb("diag,adb", False))
    print("场景C verdict:", r["verdict"], "| level:", r["level"])
    assert r["diag_port_pc"] is True
    assert r["level"] in ("warn", "ok")

    # 场景 D：未选设备
    r = diag_selfcheck("", None)
    print("场景D verdict:", r["verdict"], "| level:", r["level"])
    assert r["level"] == "error"

    print("\nDIAG 自检逻辑：✔ 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
