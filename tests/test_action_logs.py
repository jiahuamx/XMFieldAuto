# -*- coding: utf-8 -*-
"""验证：每一通电话 / 每条短信 都生成独立的诊断日志与 QXDM 切片，且按类型命名区分。"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from core.adb import Adb, CmdResult           # noqa: E402
from core.runner import TaskConfig, TestRunner, ACTION_TAGS  # noqa: E402
from core.qxdm import QxdmConfig                # noqa: E402


class MockAdb(Adb):
    def __init__(self):
        self.adb_path = "mock"
        self.state = 0
        self.sent = 0

    def run(self, args, timeout=30, serial=None):
        return CmdResult(0, "", "")

    def shell(self, serial, cmd, timeout=30):
        o = ""
        if "telephony.registry" in cmd and "mCallState" in cmd:
            o = "mCallState=2" if self.state == 2 else "mCallState=0"
        elif "dumpsys telecom" in cmd:
            o = "mState: ACTIVE" if self.state == 2 else "mState: DISCONNECTED"
        elif "dumpsys audio" in cmd:
            o = "Audio mode: MODE_IN_CALL" if self.state == 2 else "mode: MODE_NORMAL"
        elif "action.CALL" in cmd:
            self.state = 2
        elif "keyevent 6" in cmd:
            self.state = 0
        elif "call_log" in cmd:
            o = "Row: 0 number=10086, type=2, duration=3, date=1"
        elif "content://sms/sent" in cmd:
            o = "\n".join("Row: %d _id=%d" % (i, i) for i in range(self.sent))
        elif "SENDTO" in cmd:
            pass
        elif "uiautomator dump" in cmd:
            o = "UI dumped"
        elif "input tap" in cmd:
            self.sent += 1
        elif "gsm.sim.state" in cmd:
            o = "READY"
        elif "airplane_mode_on" in cmd:
            o = "0"
        return CmdResult(0, o, "")

    def dump_ui(self, serial):
        return '<node clickable="true" resource-id="com.android.mms:id/send_button" text="发送"/>'

    def tap(self, serial, x, y):
        self.sent += 1

    def keyevent(self, serial, k):
        if str(k) == "6":
            self.state = 0


class FakeQxdm:
    """假装 QXDM 控制器，记录 save 调用路径并真正落一个空文件，便于目录校验。"""
    def __init__(self):
        self.running = True
        self.saved = []
        self.started = True

    def start(self):
        return True

    def save(self, path):
        self.saved.append(path)
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write("MOCK_QXDM")
        except Exception:  # noqa: BLE001
            pass
        return True

    def stop(self, path=None):
        self.running = False


def main():
    out = tempfile.mkdtemp(prefix="xmfa_alog_")
    task = TaskConfig(
        serial="MOCK-DEV", numbers=["10086"], loops=1, interval_sec=0,
        hold_seconds=1, ring_timeout=8, out_root=out, capture_on_fail=False,
    )
    logs = []
    qxdm = FakeQxdm()
    runner = TestRunner(
        MockAdb(), task, QxdmConfig(enabled=True, log_ext="hdf"),
        on_log=logs.append, on_round=lambda r: None,
        on_progress=lambda a, b: None, on_finish=lambda a, b: None,
    )
    runner._qxdm_fake = qxdm  # 注入假后端（run() 内部会新建 QxdmController）
    # 为了让 run() 使用 FakeQxdm，我们 monkey-patch QxdmController
    import core.runner as R
    orig = R.QxdmController
    R.QxdmController = lambda *a, **k: qxdm
    try:
        runner.start()
        runner.join(120)
    finally:
        R.QxdmController = orig

    act_dir = os.path.join(runner.session_dir, "actions")
    qxdm_dir = os.path.join(runner.session_dir, "qxdm")
    call_logs = [f for f in os.listdir(act_dir) if f.startswith("CALL_")] if os.path.isdir(act_dir) else []
    sms_logs = [f for f in os.listdir(act_dir) if f.startswith("SMS_")] if os.path.isdir(act_dir) else []
    call_qx = [f for f in os.listdir(qxdm_dir) if f.startswith("CALL_")] if os.path.isdir(qxdm_dir) else []
    sms_qx = [f for f in os.listdir(qxdm_dir) if f.startswith("SMS_")] if os.path.isdir(qxdm_dir) else []

    print("动作日志目录:", act_dir)
    print("  CALL 日志:", call_logs)
    print("  SMS  日志:", sms_logs)
    print("QXDM 切片目录:", qxdm_dir)
    print("  CALL QXDM:", call_qx)
    print("  SMS  QXDM:", sms_qx)
    print("QXDM save 调用:", qxdm.saved)
    print("记录:", [(r.idx, r.call_ok, r.call_log, r.sms_ok, r.sms_log,
                     r.call_qxdm, r.sms_qxdm) for r in runner.records])

    # 内容校验
    def read(p):
        with open(os.path.join(act_dir, p), "r", encoding="utf-8") as f:
            return f.read()
    ok = True
    if len(call_logs) != 1 or len(sms_logs) != 1:
        print("✘ 应为 1 份 CALL + 1 份 SMS 日志"); ok = False
    # 文件名应以类型前缀开头，且以 _PASS.log / _FAIL.log 结尾
    for n in call_logs + sms_logs:
        if not (n.startswith("CALL_") or n.startswith("SMS_")) or \
           not (n.endswith("_PASS.log") or n.endswith("_FAIL.log")):
            print("✘ 文件名格式不符:", n); ok = False
    if call_logs and "RESULT=" not in read(call_logs[0]):
        print("✘ CALL 日志缺少 RESULT 行"); ok = False
    # QXDM 切片：save 应分别被 CALL / SMS 调用，且命名配对
    if not any("CALL_" in s for s in qxdm.saved) or not any("SMS_" in s for s in qxdm.saved):
        print("✘ QXDM save 未分别按 CALL/SMS 命名"); ok = False
    if not call_qx or not sms_qx:
        print("✘ 缺少按动作命名的 QXDM 切片文件"); ok = False
    if not all(n.endswith(".hdf") for n in call_qx + sms_qx):
        print("✘ QXDM 切片扩展名应为 .hdf"); ok = False

    # 类型前缀校验（将来新增 case：改 ACTION_TAGS 即可）
    print("ACTION_TAGS 映射:", ACTION_TAGS)

    print("\n结果：" + ("✔ 全部通过" if ok else "✘ 存在问题"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
