# -*- coding: utf-8 -*-
"""
电话 / 短信 业务层
------------------
核心难点不是"发起动作"，而是"确认动作真的成功了"。
本模块用多路信号交叉验证：
  * telephony.registry 的 mCallState（0 空闲 / 1 振铃 / 2 摘机）
  * dumpsys telecom 的精细状态机（DIALING / ACTIVE / DISCONNECTED）
  * audio mode（MODE_IN_CALL 说明语音通路真的建起来了）
  * call_log / sms 数据库落库校验
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional

from .adb import Adb, find_node_center

Logger = Callable[[str], None]


def _noop(_: str) -> None:
    pass


# 通话精细状态
IDLE = "IDLE"
DIALING = "DIALING"
RINGING = "RINGING"
ACTIVE = "ACTIVE"
DISCONNECTED = "DISCONNECTED"
UNKNOWN = "UNKNOWN"


@dataclass
class CallResult:
    number: str = ""
    dialed: bool = False
    connected: bool = False          # 是否真正接通（进入 ACTIVE）
    ring_seconds: float = 0.0        # 拨号到接通耗时
    hold_seconds: float = 0.0        # 实际保持时长
    end_state: str = UNKNOWN
    calllog_type: str = ""           # OUTGOING / MISSED / ...
    calllog_duration: int = -1
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.dialed and not self.error


@dataclass
class SmsResult:
    number: str = ""
    body: str = ""
    sent: bool = False               # 已进入发件箱且状态正常
    delivered: bool = False          # 收到投递回执
    parts: int = 1
    error: str = ""
    method: str = ""

    @property
    def ok(self) -> bool:
        return self.sent and not self.error


class Telephony:
    def __init__(self, adb: Adb, serial: str, log: Logger = _noop):
        self.adb = adb
        self.serial = serial
        self.log = log

    # ==================== 状态读取 ====================
    def raw_call_state(self) -> int:
        """0=IDLE 1=RINGING 2=OFFHOOK，多卡取最大值。"""
        r = self.adb.shell(self.serial, "dumpsys telephony.registry | grep -i mCallState", timeout=15)
        vals = [int(x) for x in re.findall(r"mCallState\s*=\s*(\d)", r.out)]
        return max(vals) if vals else 0

    def telecom_state(self) -> str:
        """从 dumpsys telecom 解析精细状态机，兼容 MIUI/HyperOS 多种格式。"""
        r = self.adb.shell(self.serial, "dumpsys telecom", timeout=20)
        txt = r.out
        if not txt:
            return UNKNOWN
        # 只看最后一段 Call/Conference 记录，避免被历史记录干扰
        seg = txt[-12000:]

        # 多种可能出现的字段形式
        patterns = [
            r"\bmState\s*[:=]\s*([A-Z][A-Z_0-9]*)\b",
            r"\bstate\s*[:=]\s*([A-Z][A-Z_0-9]*)\b",
            r"\bState:\s*([A-Z][A-Z_0-9]*)\b",
            r"\[([A-Z][A-Z_0-9]*)\]",          # [ACTIVE]
            r"Call\s+\w+\s+([A-Z][A-Z_0-9]*)",  # Call 123 ACTIVE
        ]
        states_found = []
        for pat in patterns:
            states_found.extend(re.findall(pat, seg))

        priority = {ACTIVE: 10, DIALING: 8, RINGING: 6, DISCONNECTED: 4}
        best = UNKNOWN
        best_score = 0
        for s in states_found:
            score = priority.get(s, 1)
            if score > best_score:
                best_score = score
                best = s

        if best == ACTIVE:
            return ACTIVE

        # 兜底：如果最后一段明确有 ACTIVE 且无 DISCONNECTED，也认为是 ACTIVE
        if best == UNKNOWN and "ACTIVE" in seg and "DISCONNECTED" not in seg[-600:]:
            return ACTIVE
        return best

    def audio_in_call(self) -> bool:
        """音频模式是否为通话中（语音通路已建立的强信号）。"""
        r = self.adb.shell(self.serial, "dumpsys audio | grep -iE 'mode owner|Audio mode|mMode|MODE'", timeout=15)
        t = r.out.upper()
        return (
            "IN_CALL" in t
            or "MODE_IN_COMMUNICATION" in t
            or re.search(r"MODE\s*[:=]\s*2\b", t) is not None
            or re.search(r"MODE\s*[:=]\s*3\b", t) is not None
        )

    def is_connected(self) -> bool:
        """综合判断是否真正接通。多个信号任一成立即认为接通，避免单一指标漏判。"""
        if self.telecom_state() == ACTIVE:
            return True
        # mCallState=2 (OFFHOOK) 是 Android 层面的强接通信号
        if self.raw_call_state() == 2:
            return True
        # 音频通路进入通话模式也是强信号
        if self.audio_in_call():
            return True
        return False

    # ==================== 拨号 ====================
    def dial(self, number: str, use_ui: bool = False, sim_slot: int = -1) -> bool:
        """
        发起呼叫。
        use_ui=False：intent 直呼（快、稳，推荐外场跑量）
        use_ui=True ：走拨号盘 UI（更贴近真实用户路径）
        """
        number = number.strip().replace(" ", "")
        if use_ui:
            return self._dial_via_ui(number)
        cmd = f'am start -a android.intent.action.CALL -d tel:{number}'
        if sim_slot >= 0:
            # 双卡指定卡槽（部分机型支持）
            cmd += f' --ei com.android.phone.extra.slot {sim_slot}'
        r = self.adb.shell(self.serial, cmd, timeout=20)
        if "Error" in r.text or "Exception" in r.text:
            self.log(f"[拨号] intent 失败：{r.text.strip()[:200]}，回退 UI 路径")
            return self._dial_via_ui(number)
        return True

    def _dial_via_ui(self, number: str) -> bool:
        self.adb.shell(self.serial, f'am start -a android.intent.action.DIAL -d tel:{number}', timeout=20)
        time.sleep(1.5)
        # 优先找拨号按钮
        xml = self.adb.dump_ui(self.serial)
        pt = find_node_center(
            xml,
            res_id_kw=("dialButton", "dial_button", "fab", "call_button", "dialpad_floating"),
            desc_kw=("拨号", "呼叫", "Dial", "Call"),
            text_kw=("拨号", "呼叫"),
        )
        if pt:
            self.adb.tap(self.serial, *pt)
            return True
        self.adb.keyevent(self.serial, 5)  # KEYCODE_CALL
        return True

    def hangup(self) -> bool:
        """挂断，并确认真的回到 IDLE。"""
        self.adb.keyevent(self.serial, 6)  # KEYCODE_ENDCALL
        if self._wait_idle(4):
            return True
        self.adb.shell(self.serial, "service call phone 5", timeout=15)  # ITelephony.endCall
        if self._wait_idle(4):
            return True
        xml = self.adb.dump_ui(self.serial)
        pt = find_node_center(
            xml,
            res_id_kw=("endButton", "end_call", "hangup", "disconnect"),
            desc_kw=("结束通话", "挂断", "End call", "Hang up"),
            text_kw=("结束通话", "挂断"),
        )
        if pt:
            self.adb.tap(self.serial, *pt)
        return self._wait_idle(5)

    def answer(self) -> bool:
        self.adb.keyevent(self.serial, 5)
        time.sleep(1)
        if self.raw_call_state() == 2:
            return True
        self.adb.shell(self.serial, "input keyevent KEYCODE_HEADSETHOOK", timeout=15)
        time.sleep(1)
        return self.raw_call_state() == 2

    def _wait_idle(self, timeout: float) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.raw_call_state() == 0:
                return True
            time.sleep(0.6)
        return False

    # ==================== 完整通话用例 ====================
    def run_call(
        self,
        number: str,
        ring_timeout: int = 30,
        hold_seconds: int = 10,
        use_ui: bool = False,
        sim_slot: int = -1,
        check_calllog: bool = True,
        should_stop: Callable[[], bool] = lambda: False,
    ) -> CallResult:
        res = CallResult(number=number)
        try:
            if self.raw_call_state() != 0:
                self.log("[拨号] 检测到已有通话，先挂断")
                self.hangup()
                time.sleep(1)

            t_dial = time.time()
            res.dialed = self.dial(number, use_ui=use_ui, sim_slot=sim_slot)
            if not res.dialed:
                res.error = "发起呼叫失败"
                return res
            self.log(f"[拨号] 已呼出 {number}，等待接通（最长 {ring_timeout}s）")

            # 等待接通
            deadline = time.time() + ring_timeout
            last_status_log = t_dial
            while time.time() < deadline:
                if should_stop():
                    res.error = "用户中止"
                    self.hangup()
                    return res
                if self.is_connected():
                    res.connected = True
                    res.ring_seconds = round(time.time() - t_dial, 1)
                    break
                if self.raw_call_state() == 0 and time.time() - t_dial > 5:
                    res.end_state = DISCONNECTED
                    res.error = "对端未接通（空号/拒接/关机）"
                    break
                # 每 5 秒输出一次状态，方便排查"已接通仍超时"
                if time.time() - last_status_log >= 5:
                    self.log(
                        f"[拨号] 等待中… 当前状态："
                        f"telecom={self.telecom_state()}, callState={self.raw_call_state()}, "
                        f"audioInCall={self.audio_in_call()}"
                    )
                    last_status_log = time.time()
                time.sleep(1)

            if res.connected:
                self.log(f"[拨号] 已接通（{res.ring_seconds}s），保持 {hold_seconds}s")
                t_hold = time.time()
                hold_deadline = t_hold + hold_seconds
                drop_streak = 0  # 连续多少次检测到"不在通话中"
                last_hold_log = t_hold
                while time.time() < hold_deadline:
                    if should_stop():
                        break
                    # 关键修复：用与接通判定一致的综合信号判断是否仍在线，
                    # 不再单看 raw_call_state()。MIUI/HyperOS 上 dumpsys telephony.registry
                    # 的 mCallState 可能偶发返回 0（解析抖动），单信号会误判掉线并触发主动挂断。
                    # 改为连续 2 次都检测不到通话信号，才确认掉线，过滤单次抖动。
                    if not self.is_connected():
                        drop_streak += 1
                        if drop_streak >= 2:
                            if hold_deadline - time.time() > 1.0:
                                res.error = "通话中途掉线"
                            break
                    else:
                        drop_streak = 0
                    # 每 3 秒打印保持阶段状态，便于排查 MIUI 信号抖动
                    if time.time() - last_hold_log >= 3:
                        self.log(
                            f"[拨号] 保持中… 仍在通话={self.is_connected()}, "
                            f"telecom={self.telecom_state()}, callState={self.raw_call_state()}, "
                            f"audioInCall={self.audio_in_call()}"
                        )
                        last_hold_log = time.time()
                    time.sleep(1)
                res.hold_seconds = round(min(time.time() - t_hold, hold_seconds), 1)
                self.hangup()
                res.end_state = DISCONNECTED
            elif not res.error:
                res.error = f"{ring_timeout}s 内未接通"
                self.hangup()

            if check_calllog:
                time.sleep(1.5)
                log = self.last_calllog(number)
                if log:
                    res.calllog_type = log.get("type", "")
                    res.calllog_duration = int(log.get("duration", -1) or -1)
        except Exception as e:  # noqa: BLE001
            res.error = f"异常：{e}"
        return res

    _CALL_TYPE = {"1": "INCOMING", "2": "OUTGOING", "3": "MISSED", "5": "REJECTED", "6": "BLOCKED"}

    def last_calllog(self, number: str = "") -> Optional[dict]:
        r = self.adb.shell(
            self.serial,
            'content query --uri content://call_log/calls '
            '--projection number:type:duration:date --sort "date DESC limit 1"',
            timeout=25,
        )
        if not r.out or "Row:" not in r.out:
            return None
        row = r.out.splitlines()[0]
        d = {}
        for kv in re.findall(r"(\w+)=([^,]*)", row.split("Row:")[-1]):
            d[kv[0]] = kv[1].strip()
        d["type"] = self._CALL_TYPE.get(d.get("type", ""), d.get("type", ""))
        return d

    # ==================== 短信 ====================
    def send_sms(
        self,
        number: str,
        body: str,
        method: str = "auto",
        verify: bool = True,
        sim_slot: int = -1,
    ) -> SmsResult:
        """
        method:
          auto    先试 intent+UI 自动点发送，失败回退按键
          intent  intent 唤起短信编辑界面 + UI 定位发送按钮
          key     intent + 方向键/回车 盲发（最快但机型依赖）
          service service call isms 直发（需在设置里配好事务号，免 UI）
        """
        number = number.strip().replace(" ", "")
        res = SmsResult(number=number, body=body, method=method)
        res.parts = self._estimate_parts(body)
        try:
            before = self._sent_count()
            if method == "service":
                ok = self._sms_via_service(number, body)
            elif method == "key":
                ok = self._sms_via_key(number, body, sim_slot)
            else:
                ok = self._sms_via_ui(number, body, sim_slot)
                if not ok and method == "auto":
                    self.log("[短信] UI 路径未命中发送键，回退按键盲发")
                    ok = self._sms_via_key(number, body, sim_slot, relaunch=False)
            if not ok:
                res.error = "未能触发发送动作"
                return res

            if verify:
                time.sleep(2.5)
                res.sent = self._sent_count() > before or self._last_sms_matches(number, body)
                if not res.sent:
                    time.sleep(3)
                    res.sent = self._sent_count() > before or self._last_sms_matches(number, body)
                if not res.sent:
                    res.error = "发件箱未见新记录（可能发送失败或无信号）"
            else:
                res.sent = True
        except Exception as e:  # noqa: BLE001
            res.error = f"异常：{e}"
        finally:
            # 收尾：退出短信界面，避免影响下一条
            self.adb.keyevent(self.serial, 4)
        return res

    def _sms_via_ui(self, number: str, body: str, sim_slot: int = -1) -> bool:
        safe = body.replace('"', '\\"')
        cmd = (
            f'am start -a android.intent.action.SENDTO -d sms:{number} '
            f'--es sms_body "{safe}" --ez exit_on_sent true'
        )
        self.adb.shell(self.serial, cmd, timeout=25)
        time.sleep(2.0)
        for attempt in range(3):
            xml = self.adb.dump_ui(self.serial)
            pt = find_node_center(
                xml,
                res_id_kw=("send_button", "sendButton", "btn_send", "send_message_button", "sim_send"),
                desc_kw=("发送", "Send"),
                text_kw=("发送", "Send"),
            )
            if pt:
                self.adb.tap(self.serial, *pt)
                self.log(f"[短信] 已点击发送按钮 @{pt}")
                return True
            time.sleep(1.2)
        return False

    def _sms_via_key(self, number: str, body: str, sim_slot: int = -1, relaunch: bool = True) -> bool:
        if relaunch:
            safe = body.replace('"', '\\"')
            self.adb.shell(
                self.serial,
                f'am start -a android.intent.action.SENDTO -d sms:{number} '
                f'--es sms_body "{safe}" --ez exit_on_sent true',
                timeout=25,
            )
            time.sleep(2.0)
        self.adb.keyevent(self.serial, 22)  # DPAD_RIGHT -> 焦点移到发送键
        time.sleep(0.4)
        self.adb.keyevent(self.serial, 66)  # ENTER
        return True

    def _sms_via_service(self, number: str, body: str) -> bool:
        """
        通过 isms 服务直发，完全不依赖 UI。
        事务号随 Android 版本变化，需在设置页配置；此处用常见默认值。
        """
        r = self.adb.shell(
            self.serial,
            f'service call isms 5 i32 0 s16 "com.android.mms.service" s16 "{number}" '
            f's16 "null" s16 "{body}" s16 "null" s16 "null"',
            timeout=25,
        )
        return "Result" in r.out or r.ok

    # ---------- 短信校验 ----------
    def _sent_count(self) -> int:
        r = self.adb.shell(
            self.serial,
            'content query --uri content://sms/sent --projection _id',
            timeout=25,
        )
        return len([l for l in r.out.splitlines() if "Row:" in l])

    def _last_sms_matches(self, number: str, body: str) -> bool:
        r = self.adb.shell(
            self.serial,
            'content query --uri content://sms/sent --projection address:body:date '
            '--sort "date DESC limit 1"',
            timeout=25,
        )
        if not r.out:
            return False
        tail = number[-8:] if len(number) >= 8 else number
        head = body[:12]
        return tail in r.out and (head in r.out or not head)

    @staticmethod
    def _estimate_parts(body: str) -> int:
        ascii_only = all(ord(c) < 128 for c in body)
        limit_single, limit_multi = (160, 153) if ascii_only else (70, 67)
        n = len(body)
        return 1 if n <= limit_single else (n + limit_multi - 1) // limit_multi

    # ==================== 环境体检 ====================
    def health_check(self) -> List[str]:
        """返回环境风险提示列表，空列表表示一切正常。"""
        issues: List[str] = []
        r = self.adb.shell(self.serial, "getprop gsm.sim.state", timeout=15)
        if r.out and "READY" not in r.out.upper():
            issues.append(f"SIM 卡状态异常：{r.out.strip()}")
        r = self.adb.shell(self.serial, "settings get global airplane_mode_on", timeout=15)
        if r.out.strip() == "1":
            issues.append("设备处于飞行模式")
        r = self.adb.shell(self.serial, "dumpsys telephony.registry | grep -i mServiceState", timeout=15)
        if r.out and re.search(r"mVoiceRegState\s*=\s*[13]", r.out):
            issues.append("语音网络未注册（无服务）")
        return issues
