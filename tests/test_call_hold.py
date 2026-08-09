# -*- coding: utf-8 -*-
"""
针对「一打就掉」bug 的回归测试。
模拟 MIUI/HyperOS 抖动：dumpsys telephony.registry 的 mCallState 始终解析为 0，
但 dumpsys telecom / audio 信号正常反映通话中。
修复前：保持阶段第一秒 raw_call_state()==0 -> 误判掉线 + 主动挂断。
修复后：用综合信号 + 连续2次确认，应保持完整并在最后才挂断。
"""
import sys
import os
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from core.adb import Adb, CmdResult
from core.telephony import Telephony, CallResult


class MiuiJitterAdb(Adb):
    """模拟 MIUI 抖动：raw_call_state 恒为 0，但 telecom/audio 正确。"""

    def __init__(self):
        self.adb_path = "mock"
        self.state = 0          # 0=IDLE 2=OFFHOOK
        self.hangup_calls = 0   # 记录 hangup 被调用的次数

    def run(self, args, timeout=30, serial=None):
        return CmdResult(0, "", "")

    def shell(self, serial, cmd, timeout=30):
        if "telephony.registry" in cmd and "mCallState" in cmd:
            # 关键：MIUI 上始终解析不出 2
            return CmdResult(0, "mCallState=0", "")
        if "dumpsys telecom" in cmd:
            return CmdResult(0, "mState: ACTIVE" if self.state == 2 else "mState: DISCONNECTED", "")
        if "dumpsys audio" in cmd:
            return CmdResult(0, "Audio mode: MODE_IN_CALL" if self.state == 2 else "Audio mode: MODE_NORMAL", "")
        if "action.CALL" in cmd:
            self.state = 2
        if "call_log" in cmd:
            return CmdResult(0, "Row: 0 number=10010, type=2, duration=12", "")
        return CmdResult(0, "", "")

    def dump_ui(self, serial):
        return ""

    def tap(self, serial, x, y):
        pass

    def keyevent(self, serial, k):
        if str(k) == "6":  # KEYCODE_ENDCALL
            self.hangup_calls += 1
            self.state = 0


def main():
    adb = MiuiJitterAdb()
    tel = Telephony(adb, "MOCK", print)

    logs = []
    res: CallResult = tel.run_call(
        "10010",
        ring_timeout=20,
        hold_seconds=8,
        should_stop=lambda: False,
    )

    print("=" * 60)
    print("MIUI 抖动场景测试结果")
    print("=" * 60)
    print(f"  dialed        = {res.dialed}")
    print(f"  connected     = {res.connected}")
    print(f"  ring_seconds  = {res.ring_seconds}")
    print(f"  hold_seconds  = {res.hold_seconds}")
    print(f"  error         = {res.error!r}")
    print(f"  end_state     = {res.end_state}")
    print(f"  hangup 调用次数 = {adb.hangup_calls}")

    # 期望：接通成功、保持完整、无中途掉线错误、仅在最后挂断一次
    ok = (
        res.dialed
        and res.connected
        and res.error == ""
        and res.hold_seconds >= 7.0
        and adb.hangup_calls == 1
    )
    print("\n结果：" + ("✔ 通过（MIUI 抖动下不再误挂断）" if ok else "✘ 失败（仍存在误判/主动挂断）"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
