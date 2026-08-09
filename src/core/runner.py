# -*- coding: utf-8 -*-
"""
测试编排引擎
------------
把「抓 log 开始 → 打电话/发短信 → 抓 log 落盘」串成可循环的自动化流水。
设计要点：
  * 跑在独立线程，UI 永不卡死
  * 支持随时暂停 / 停止（停止时保证 QXDM log 正常收尾，不丢数据）
  * 每一轮可独立切片保存 log，出问题直接定位到具体那一次
  * 失败自动留证：截图 + logcat
"""

from __future__ import annotations

import csv
import os
import random
import re
import threading
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Callable, Dict, List, Optional

from .adb import Adb
from .qxdm import QxdmConfig, QxdmController
from .telephony import Telephony, CallResult, SmsResult


# 动作类型 → 日志文件名前缀（短码，便于排序与脚本处理）。
# 将来新增 case 类型时，在这里加一行即可，例如：
#   ACTION_TAGS = {"call": "CALL", "sms": "SMS", "mms": "MMS", "data": "DATA"}
ACTION_TAGS = {"call": "CALL", "sms": "SMS"}


def action_tag(kind: str) -> str:
    """动作类型 → 文件名前缀。未知类型回退为大写本身。"""
    return ACTION_TAGS.get(kind, kind.upper())


@dataclass
class CaseConfig:
    """单条独立用例配置。"""
    number: str = ""
    do_call: bool = True
    do_sms: bool = False
    sms_body: str = ""          # 空表示使用全局 sms_body
    repeat: int = 1
    enabled: bool = True


@dataclass
class TaskConfig:
    # 目标
    serial: str = ""
    numbers: List[str] = field(default_factory=list)
    number_mode: str = "轮询"           # 轮询 / 随机 / 固定第一个

    # 动作开关（简单模式）
    do_call: bool = True
    do_sms: bool = True
    action_order: str = "先电话后短信"

    # 用例模式（高级模式）
    use_cases: bool = False
    cases: List[CaseConfig] = field(default_factory=list)

    # 循环
    loops: int = 10                     # 0 = 无限循环
    interval_sec: int = 10              # 每轮间隔
    interval_random: int = 0            # 间隔随机浮动 ±N 秒

    # 通话参数
    ring_timeout: int = 30
    hold_seconds: int = 15
    call_use_ui: bool = False
    sim_slot: int = -1

    # 短信参数
    sms_body: str = "XMFieldAuto 自动化测试短信 {idx} @{time}"
    sms_method: str = "auto"
    sms_verify: bool = True

    # 日志与取证
    log_per_round: bool = True          # 每轮单独切一个 QXDM log
    capture_on_fail: bool = True        # 失败时抓截图 + logcat
    out_root: str = ""


@dataclass
class RoundRecord:
    idx: int
    number: str
    start_time: str = ""
    call_ok: str = "-"
    call_detail: str = ""
    sms_ok: str = "-"
    sms_detail: str = ""
    # 每动作独立日志（诊断文本 + QXDM 切片），文件名已包含类型前缀与结果
    call_log: str = ""          # 本次通话的诊断日志文件名
    call_qxdm: str = ""         # 本次通话的 QXDM 切片文件名
    sms_log: str = ""           # 本次短信的诊断日志文件名
    sms_qxdm: str = ""          # 本次短信的 QXDM 切片文件名
    evidence: str = ""
    elapsed: float = 0.0

    @property
    def passed(self) -> bool:
        return self.call_ok in ("PASS", "-") and self.sms_ok in ("PASS", "-") and not (
            self.call_ok == "-" and self.sms_ok == "-"
        )


class TestRunner(threading.Thread):
    """
    事件回调：
      on_log(str)                  日志行
      on_round(RoundRecord)        单轮结束
      on_progress(done, total)     进度
      on_finish(list, str)         全部结束（记录列表, 报告目录）
    """

    def __init__(
        self,
        adb: Adb,
        task: TaskConfig,
        qxdm_cfg: QxdmConfig,
        on_log: Callable[[str], None],
        on_round: Callable[[RoundRecord], None],
        on_progress: Callable[[int, int], None],
        on_finish: Callable[[List[RoundRecord], str], None],
    ):
        super().__init__(daemon=True)
        self.adb = adb
        self.task = task
        self.qxdm_cfg = qxdm_cfg
        self.on_log = on_log
        self.on_round = on_round
        self.on_progress = on_progress
        self.on_finish = on_finish

        self._stop_evt = threading.Event()
        self._pause_evt = threading.Event()
        self.records: List[RoundRecord] = []
        self.session_dir = ""
        self._run_log = None  # 运行日志落盘文件，便于排查
        self._action_log_fh = None      # 当前动作的独立诊断日志句柄
        self._action_log_path = None    # 当前动作的独立诊断日志路径

    # ---------- 控制 ----------
    def stop(self):
        self._stop_evt.set()
        self._pause_evt.clear()

    def pause(self):
        self._pause_evt.set()

    def resume(self):
        self._pause_evt.clear()

    @property
    def stopping(self) -> bool:
        return self._stop_evt.is_set()

    def _sleep(self, sec: float) -> bool:
        """可中断睡眠，返回 False 表示被要求停止。"""
        end = time.time() + sec
        while time.time() < end:
            if self._stop_evt.is_set():
                return False
            while self._pause_evt.is_set() and not self._stop_evt.is_set():
                time.sleep(0.3)
            time.sleep(min(0.3, max(0.05, end - time.time())))
        return not self._stop_evt.is_set()

    def log(self, msg: str):
        line = f"[{datetime.now():%H:%M:%S}] {msg}"
        self.on_log(line)
        if self._run_log:
            try:
                self._run_log.write(line + "\n")
                self._run_log.flush()
            except Exception:  # noqa: BLE001
                pass
        if self._action_log_fh:
            try:
                self._action_log_fh.write(line + "\n")
                self._action_log_fh.flush()
            except Exception:  # noqa: BLE001
                pass

    # ---------- 每动作独立日志 ----------
    def _open_action_log(self, kind: str, idx: int, number: str):
        """为单个动作（call/sms/未来case）打开一份独立诊断日志。

        命名：{类型前缀}_{轮次4位}_{号码}_{时间戳}.log
        例如：CALL_0001_10086_20260808-173012.log
        动作结束后会用结果重命名，如 ..._PASS.log / ..._FAIL.log
        """
        self._close_action_log()  # 确保上一份已关闭
        tag = action_tag(kind)
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        safe = re.sub(r"\W+", "", number) or "NA"
        name = f"{tag}_{idx:04d}_{safe}_{ts}.log"
        d = os.path.join(self.session_dir, "actions")
        os.makedirs(d, exist_ok=True)
        self._action_log_path = os.path.join(d, name)
        self._action_log_fh = open(self._action_log_path, "w", encoding="utf-8")
        self._action_log_fh.write(
            f"[{tag}] 第{idx}轮 号码={number} 开始={datetime.now():%Y-%m-%d %H:%M:%S}\n"
        )
        self._action_log_fh.flush()

    def _close_action_log(self, result: str = ""):
        """关闭当前动作日志；若给出结果则重命名文件，便于一眼区分成败。

        返回最终路径（已含结果后缀），调用方可据此生成配对的 QXDM 切片名。
        """
        if self._action_log_fh:
            try:
                if result:
                    self._action_log_fh.write(f"RESULT={result}\n")
                self._action_log_fh.close()
            except Exception:  # noqa: BLE001
                pass
            self._action_log_fh = None
            if result and self._action_log_path:
                stem, _ = os.path.splitext(self._action_log_path)
                newp = f"{stem}_{result}.log"
                try:
                    os.rename(self._action_log_path, newp)
                    self._action_log_path = newp
                except Exception:  # noqa: BLE001
                    pass
        return self._action_log_path

    # ---------- 主流程 ----------
    def run(self):
        t = self.task
        root = t.out_root or os.path.join(os.getcwd(), "XMFieldAuto_Results")
        self.session_dir = os.path.join(root, f"session_{datetime.now():%Y%m%d_%H%M%S}")
        os.makedirs(os.path.join(self.session_dir, "qxdm"), exist_ok=True)
        os.makedirs(os.path.join(self.session_dir, "evidence"), exist_ok=True)
        self._run_log = open(os.path.join(self.session_dir, "run.log"), "a", encoding="utf-8")

        tel = Telephony(self.adb, t.serial, self.log)
        qxdm = QxdmController(self.qxdm_cfg, t.serial, self.log, self.adb)

        self.log(f"=== 会话目录：{self.session_dir}")
        for issue in tel.health_check():
            self.log(f"⚠ 环境提示：{issue}")

        # 启动 QXDM
        if self.qxdm_cfg.enabled:
            self.log("正在启动 QXDM 抓取…")
            if qxdm.start():
                self.log("QXDM 抓取已就绪")
            else:
                self.log("⚠ QXDM 未能启动，本次仅执行拨号/短信")
        # 计算总轮次
        if t.use_cases and any(c.enabled for c in t.cases):
            enabled_cases = [c for c in t.cases if c.enabled]
            case_rounds = sum(c.repeat for c in enabled_cases)
            total = case_rounds * t.loops if t.loops > 0 else 0
        else:
            total = t.loops if t.loops > 0 else 0

        idx = 0
        try:
            if t.use_cases and enabled_cases:
                # ===== 用例模式：外层 loops，内层按 case 列表执行 =====
                outer = 0
                while not self._stop_evt.is_set():
                    if t.loops > 0 and outer >= t.loops:
                        break
                    outer += 1
                    for case in enabled_cases:
                        for _ in range(case.repeat):
                            while self._pause_evt.is_set() and not self._stop_evt.is_set():
                                time.sleep(0.3)
                            if self._stop_evt.is_set():
                                break
                            idx += 1
                            rec = self._run_round(tel, qxdm, idx, case.number,
                                                  do_call=case.do_call, do_sms=case.do_sms,
                                                  sms_body_override=case.sms_body)
                            self.on_progress(idx, total)
                            if not self._round_wait():
                                break
                        if self._stop_evt.is_set():
                            break
                    if self._stop_evt.is_set():
                        break
                    if t.loops > 0 and outer >= t.loops:
                        break
                    if not self._loop_wait():
                        break
            else:
                # ===== 简单模式：每轮一个号码，按全局动作开关执行 =====
                while not self._stop_evt.is_set():
                    if t.loops > 0 and idx >= t.loops:
                        break
                    idx += 1
                    while self._pause_evt.is_set() and not self._stop_evt.is_set():
                        time.sleep(0.3)
                    if self._stop_evt.is_set():
                        break
                    number = self._pick_number(idx)
                    rec = self._run_round(tel, qxdm, idx, number,
                                          do_call=t.do_call, do_sms=t.do_sms,
                                          action_order=t.action_order)
                    self.on_progress(idx, total)
                    if not self._loop_wait():
                        break
        finally:
            # 收尾：保证 log 落盘
            self._close_action_log()
            if self.qxdm_cfg.enabled and qxdm.running:
                ext = self.qxdm_cfg.log_ext or "hdf"
                final_p = os.path.join(self.session_dir, "qxdm", f"session_final.{ext}")
                self.log("正在保存 QXDM log 并关闭会话…")
                qxdm.stop(final_p)
            self._write_reports()
            self.log(f"=== 执行结束，共 {len(self.records)} 轮，报告已生成")
            self.on_finish(self.records, self.session_dir)
        if self._run_log:
            try:
                self._run_log.close()
            except Exception:  # noqa: BLE001
                pass
            self._run_log = None

    # ---------- 单轮执行 ----------
    def _run_round(
        self,
        tel: Telephony,
        qxdm: QxdmController,
        idx: int,
        number: str,
        do_call: bool,
        do_sms: bool,
        action_order: str = "先电话后短信",
        sms_body_override: str = "",
    ) -> RoundRecord:
        t = self.task
        rec = RoundRecord(idx=idx, number=number, start_time=f"{datetime.now():%Y-%m-%d %H:%M:%S}")
        t0 = time.time()
        self.log(f"───── 第 {idx} 轮 / 目标 {number} ─────")

        actions = ["call", "sms"] if action_order == "先电话后短信" else ["sms", "call"]
        for act in actions:
            if self._stop_evt.is_set():
                break
            if act == "call" and do_call:
                self._do_call(tel, qxdm, rec)
            elif act == "sms" and do_sms:
                self._do_sms(tel, qxdm, rec, idx, body_override=sms_body_override)
            if not self._sleep(1.5):
                break

        # 失败取证
        if t.capture_on_fail and not rec.passed:
            rec.evidence = self._capture_evidence(idx)

        rec.elapsed = round(time.time() - t0, 1)
        self.records.append(rec)
        self.on_round(rec)
        return rec

    def _round_wait(self) -> bool:
        """用例模式下，同一条 case 的多次 repeat 之间等待 1.5s。"""
        return self._sleep(1.5)

    def _loop_wait(self) -> bool:
        """每轮/每圈循环结束后的间隔等待。"""
        t = self.task
        wait = t.interval_sec + (random.randint(-t.interval_random, t.interval_random)
                                 if t.interval_random else 0)
        wait = max(0, wait)
        if wait:
            self.log(f"等待 {wait}s 后进入下一轮…")
        return self._sleep(wait)

    # ---------- 子动作 ----------
    def _do_call(self, tel: Telephony, qxdm: QxdmController, rec: RoundRecord):
        t = self.task
        self._open_action_log("call", rec.idx, rec.number)
        try:
            r: CallResult = tel.run_call(
                rec.number,
                ring_timeout=t.ring_timeout,
                hold_seconds=t.hold_seconds,
                use_ui=t.call_use_ui,
                sim_slot=t.sim_slot,
                should_stop=lambda: self._stop_evt.is_set(),
            )
            if r.connected and not r.error:
                rec.call_ok = "PASS"
                rec.call_detail = f"接通{r.ring_seconds}s后保持{r.hold_seconds}s；记录[{r.calllog_type}/{r.calllog_duration}s]"
                self.log(f"✔ 通话成功：{rec.call_detail}")
            else:
                rec.call_ok = "FAIL"
                rec.call_detail = r.error or "未接通"
                self.log(f"✘ 通话失败：{rec.call_detail}")
        finally:
            final = self._close_action_log(rec.call_ok)
            rec.call_log = os.path.basename(final) if final else ""

        # 本通电话单独切一个 QXDM 文件，与诊断日志同名配对（落到 qxdm/ 目录）
        if self.qxdm_cfg.enabled and qxdm.running and t.log_per_round and self._action_log_path:
            ext = self.qxdm_cfg.log_ext or "hdf"
            base = os.path.splitext(os.path.basename(self._action_log_path))[0]
            qp = os.path.join(self.session_dir, "qxdm", f"{base}.{ext}")
            if qxdm.save(qp):
                rec.call_qxdm = os.path.basename(qp)

    def _do_sms(self, tel: Telephony, qxdm: QxdmController, rec: RoundRecord,
                idx: int, body_override: str = ""):
        t = self.task
        template = body_override.strip() or t.sms_body
        body = template.replace("{idx}", str(idx)).replace("{time}", f"{datetime.now():%H:%M:%S}")
        self._open_action_log("sms", rec.idx, rec.number)
        try:
            r: SmsResult = tel.send_sms(rec.number, body, method=t.sms_method, verify=t.sms_verify,
                                        sim_slot=t.sim_slot)
            if r.ok:
                rec.sms_ok = "PASS"
                rec.sms_detail = f"已发送（{r.parts}条分片）"
                self.log(f"✔ 短信成功：{rec.sms_detail}")
            else:
                rec.sms_ok = "FAIL"
                rec.sms_detail = r.error or "发送失败"
                self.log(f"✘ 短信失败：{rec.sms_detail}")
        finally:
            final = self._close_action_log(rec.sms_ok)
            rec.sms_log = os.path.basename(final) if final else ""

        # 本条短信单独切一个 QXDM 文件，与诊断日志同名配对（落到 qxdm/ 目录）
        if self.qxdm_cfg.enabled and qxdm.running and t.log_per_round and self._action_log_path:
            ext = self.qxdm_cfg.log_ext or "hdf"
            base = os.path.splitext(os.path.basename(self._action_log_path))[0]
            qp = os.path.join(self.session_dir, "qxdm", f"{base}.{ext}")
            if qxdm.save(qp):
                rec.sms_qxdm = os.path.basename(qp)

    def _capture_evidence(self, idx: int) -> str:
        d = os.path.join(self.session_dir, "evidence")
        shot = os.path.join(d, f"round_{idx:04d}.png")
        lg = os.path.join(d, f"round_{idx:04d}_logcat.txt")
        got = []
        try:
            if self.adb.screencap(self.task.serial, shot):
                got.append("截图")
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.adb.logcat_dump(self.task.serial, lg):
                got.append("logcat")
        except Exception:  # noqa: BLE001
            pass
        if got:
            self.log(f"已留存失败取证：{'+'.join(got)}")
        return "+".join(got)

    def _pick_number(self, idx: int) -> str:
        nums = self.task.numbers or [""]
        if self.task.number_mode == "随机":
            return random.choice(nums)
        if self.task.number_mode == "固定第一个":
            return nums[0]
        return nums[(idx - 1) % len(nums)]

    # ---------- 报告 ----------
    def _write_reports(self):
        if not self.records:
            return
        csv_path = os.path.join(self.session_dir, "report.csv")
        with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["轮次", "号码", "开始时间", "通话", "通话详情", "短信", "短信详情",
                        "通话LOG", "短信LOG", "QXDM(通话)", "QXDM(短信)", "取证", "耗时(s)"])
            for r in self.records:
                w.writerow([r.idx, r.number, r.start_time, r.call_ok, r.call_detail,
                            r.sms_ok, r.sms_detail, r.call_log, r.sms_log,
                            r.call_qxdm, r.sms_qxdm, r.evidence, r.elapsed])
        self._write_html(os.path.join(self.session_dir, "report.html"))

    def _write_html(self, path: str):
        recs = self.records
        total = len(recs)
        call_all = [r for r in recs if r.call_ok != "-"]
        sms_all = [r for r in recs if r.sms_ok != "-"]
        call_pass = len([r for r in call_all if r.call_ok == "PASS"])
        sms_pass = len([r for r in sms_all if r.sms_ok == "PASS"])
        cr = f"{call_pass}/{len(call_all)}" if call_all else "—"
        sr = f"{sms_pass}/{len(sms_all)}" if sms_all else "—"
        crp = (call_pass / len(call_all) * 100) if call_all else 0
        srp = (sms_pass / len(sms_all) * 100) if sms_all else 0

        rows = []
        for r in recs:
            def cell(v):
                if v == "PASS":
                    return '<td class="pass">PASS</td>'
                if v == "FAIL":
                    return '<td class="fail">FAIL</td>'
                return '<td class="skip">—</td>'
            def alog(v):
                return v if v else "—"
            callog = f"通话: {alog(r.call_log)}<br>短信: {alog(r.sms_log)}"
            qxdmc = f"通话: {alog(r.call_qxdm)}<br>短信: {alog(r.sms_qxdm)}"
            rows.append(
                f"<tr><td>{r.idx}</td><td>{r.number}</td><td>{r.start_time}</td>"
                f"{cell(r.call_ok)}<td>{r.call_detail}</td>"
                f"{cell(r.sms_ok)}<td>{r.sms_detail}</td>"
                f"<td style='font-size:11px'>{callog}</td>"
                f"<td style='font-size:11px'>{qxdmc}</td>"
                f"<td style='font-size:11px'>{r.evidence}</td><td>{r.elapsed}</td></tr>"
            )
        html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>外场自动化测试报告</title><style>
body{{font-family:'Microsoft YaHei',sans-serif;background:#f5f6f8;margin:0;padding:28px;color:#222}}
h1{{font-size:20px;margin:0 0 4px}} .sub{{color:#888;font-size:13px;margin-bottom:20px}}
.cards{{display:flex;gap:14px;flex-wrap:wrap;margin-bottom:22px}}
.card{{background:#fff;border-radius:10px;padding:16px 20px;min-width:150px;box-shadow:0 1px 4px rgba(0,0,0,.06)}}
.card .k{{color:#888;font-size:12px}} .card .v{{font-size:26px;font-weight:600;margin-top:6px}}
table{{width:100%;border-collapse:collapse;background:#fff;border-radius:10px;overflow:hidden;
box-shadow:0 1px 4px rgba(0,0,0,.06);font-size:13px}}
th{{background:#fafafa;text-align:left;padding:10px 12px;color:#666;font-weight:600;border-bottom:1px solid #eee}}
td{{padding:9px 12px;border-bottom:1px solid #f2f2f2}}
.pass{{color:#0a7d35;font-weight:600}} .fail{{color:#d23b2e;font-weight:600}} .skip{{color:#bbb}}
</style></head><body>
<h1>外场自动化测试报告</h1>
<div class="sub">设备 {self.task.serial} &nbsp;|&nbsp; 生成时间 {datetime.now():%Y-%m-%d %H:%M:%S}</div>
<div class="cards">
<div class="card"><div class="k">总轮次</div><div class="v">{total}</div></div>
<div class="card"><div class="k">通话通过</div><div class="v">{cr}</div><div class="k">{crp:.1f}%</div></div>
<div class="card"><div class="k">短信通过</div><div class="v">{sr}</div><div class="k">{srp:.1f}%</div></div>
</div>
<table><thead><tr><th>#</th><th>号码</th><th>开始时间</th><th>通话</th><th>通话详情</th>
<th>短信</th><th>短信详情</th><th>测试LOG</th><th>QXDM切片</th><th>取证</th><th>耗时</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></body></html>"""
        with open(path, "w", encoding="utf-8") as f:
            f.write(html)
