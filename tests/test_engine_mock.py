# -*- coding: utf-8 -*-
"""
离线自测：用一台"假手机"跑通整条流水线。
不需要真机，用来验证编排逻辑、状态判定、报告生成是否正常。
运行： python tests/test_engine_mock.py
"""

import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from core.adb import Adb, CmdResult          # noqa: E402
from core.runner import TaskConfig, TestRunner, CaseConfig  # noqa: E402
from core.qxdm import QxdmConfig             # noqa: E402

SEND_BTN_XML = (
    '<node clickable="true" resource-id="com.android.mms:id/send_button" '
    'text="发送" bounds="[900,1800][1000,1900]"/>'
)


class MockAdb(Adb):
    """模拟一台正常工作的小米手机。"""

    def __init__(self, fail_round=0):
        self.adb_path = "mock"
        self.call_state = 0
        self.sent_count = 0
        self.fail_round = fail_round
        self.round = 0

    def run(self, args, timeout=30, serial=None):
        return CmdResult(0, "", "")

    def shell(self, serial, cmd, timeout=30):
        o = ""
        if "telephony.registry" in cmd and "mCallState" in cmd:
            o = f"mCallState={self.call_state}"
        elif "telephony.registry" in cmd and "mServiceState" in cmd:
            o = "mVoiceRegState=0"
        elif "dumpsys telecom" in cmd:
            o = "mState: ACTIVE" if self.call_state == 2 else "mState: DISCONNECTED"
        elif "dumpsys audio" in cmd:
            o = "Audio mode: MODE_IN_CALL" if self.call_state == 2 else "mMode: MODE_NORMAL"
        elif "action.CALL" in cmd:
            self.call_state = 2
        elif "keyevent 6" in cmd or "service call phone 5" in cmd:
            self.call_state = 0
        elif "call_log" in cmd:
            o = "Row: 0 number=10086, type=2, duration=3, date=1700000000"
        elif "content://sms/sent --projection _id" in cmd:
            o = "\n".join(f"Row: {i} _id={i}" for i in range(self.sent_count))
        elif "content://sms/sent --projection address" in cmd:
            o = "Row: 0 address=10086, body=XMFieldAuto, date=1700000000"
        elif "gsm.sim.state" in cmd:
            o = "READY"
        elif "airplane_mode_on" in cmd:
            o = "0"
        return CmdResult(0, o, "")

    def dump_ui(self, serial):
        return SEND_BTN_XML

    def tap(self, serial, x, y):
        self.sent_count += 1

    def keyevent(self, serial, key):
        if str(key) == "6":
            self.call_state = 0


def _run_scenario(task: TaskConfig, label: str) -> tuple[TestRunner, list]:
    logs = []
    runner = TestRunner(
        MockAdb(), task, QxdmConfig(enabled=False),
        on_log=logs.append,
        on_round=lambda r: None,
        on_progress=lambda a, b: None,
        on_finish=lambda a, b: None,
    )
    runner.start()
    runner.join(180)

    print("\n" + "=" * 60)
    print(f"【{label}】结果汇总")
    print("=" * 60)
    for r in runner.records:
        print(f"  第{r.idx}轮 {r.number:<12} 通话={r.call_ok:<5} 短信={r.sms_ok:<5} 耗时={r.elapsed}s")
    return runner, logs


def main():
    out = tempfile.mkdtemp(prefix="xmfa_test_")
    t0 = time.time()

    # ---- 1. 简单模式 ----
    task1 = TaskConfig(
        serial="MOCK-DEVICE-001",
        numbers=["10086", "10010"],
        loops=3,
        interval_sec=0,
        hold_seconds=2,
        ring_timeout=8,
        out_root=out,
        capture_on_fail=False,
    )
    runner1, _ = _run_scenario(task1, "简单模式")
    ok1 = (
        len(runner1.records) == 3
        and all(r.call_ok == "PASS" for r in runner1.records)
        and all(r.sms_ok == "PASS" for r in runner1.records)
        and os.path.isfile(os.path.join(runner1.session_dir, "report.html"))
        and os.path.isfile(os.path.join(runner1.session_dir, "report.csv"))
    )

    # ---- 2. 用例模式 ----
    task2 = TaskConfig(
        serial="MOCK-DEVICE-001",
        use_cases=True,
        cases=[
            CaseConfig(number="10086", do_call=True, do_sms=False, repeat=2),
            CaseConfig(number="10010", do_call=False, do_sms=True, sms_body="case2 msg {idx}"),
        ],
        loops=2,
        interval_sec=0,
        hold_seconds=1,
        ring_timeout=8,
        out_root=out,
        capture_on_fail=False,
    )
    runner2, _ = _run_scenario(task2, "用例模式")
    ok2 = (
        len(runner2.records) == 6   # (2+1) * 2
        and all(r.call_ok in ("PASS", "-") for r in runner2.records)
        and all(r.sms_ok in ("PASS", "-") for r in runner2.records)
    )

    print("\n" + "=" * 60)
    print("自测结果")
    print("=" * 60)
    print(f"  简单模式：{'✔ 通过' if ok1 else '✘ 失败'}")
    print(f"  用例模式：{'✔ 通过' if ok2 else '✘ 失败'}")
    print(f"  总耗时 {time.time() - t0:.1f}s")
    print(f"  会话目录：{out}")
    return 0 if (ok1 and ok2) else 1


if __name__ == "__main__":
    sys.exit(main())
