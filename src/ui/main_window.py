# -*- coding: utf-8 -*-
"""主界面（PySide6）"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from datetime import datetime
from typing import List, Optional

from PySide6.QtCore import Qt, QObject, Signal, QTimer
from PySide6.QtGui import QFont, QColor, QIcon, QPixmap, QPainter, QBrush
from PySide6.QtWidgets import (
    QApplication, QWidget, QMainWindow, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QPushButton, QComboBox, QSpinBox, QCheckBox, QLineEdit, QPlainTextEdit,
    QTabWidget, QGroupBox, QTableWidget, QTableWidgetItem, QProgressBar, QFileDialog,
    QMessageBox, QHeaderView, QSplitter, QScrollArea, QFrame, QTextBrowser, QDialog,
)

from core.adb import Adb, AdbError, DeviceInfo
from core.qxdm import QxdmConfig, QxdmController, list_serial_ports, BACKEND_MAP, Qxdm4ComBackend, diag_selfcheck
from core.runner import TaskConfig, TestRunner, RoundRecord, CaseConfig
from core import config as cfgstore

APP_NAME = "小米外场自动化测试工具"
APP_VER = "v1.4"

QSS = """
QMainWindow, QWidget { background: #f4f5f7; color: #1f2329; font-family: 'Microsoft YaHei UI','Microsoft YaHei'; font-size: 13px; }
QGroupBox { background: #ffffff; border: 1px solid #e5e6eb; border-radius: 8px; margin-top: 14px; padding: 10px 12px 12px 12px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 6px; color: #4e5969; }
QPushButton { background: #ffffff; border: 1px solid #d9dade; border-radius: 6px; padding: 6px 14px; }
QPushButton:hover { border-color: #ff6a00; color: #ff6a00; }
QPushButton:disabled { color: #c0c2c7; border-color: #ebecef; background:#fafafa; }
QPushButton#primary { background: #ff6a00; border: none; color: #fff; font-weight: 600; padding: 8px 20px; }
QPushButton#primary:hover { background: #ff8124; }
QPushButton#primary:disabled { background: #ffc79b; color:#fff; }
QPushButton#danger { color: #d23b2e; }
QPushButton#danger:hover { border-color:#d23b2e; background:#fff5f4; }
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit { background: #fff; border: 1px solid #d9dade; border-radius: 6px; padding: 5px 8px; selection-background-color:#ff6a00; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus { border-color: #ff6a00; }
QSpinBox { padding-right: 24px; }
QSpinBox::up-button, QSpinBox::down-button {
    width: 20px;
    border-left: 1px solid #d9dade;
    background: #f8f9fa;
}
QSpinBox::up-button:hover, QSpinBox::down-button:hover { background: #e5e6eb; }
QSpinBox::up-button { subcontrol-origin: border; subcontrol-position: top right; border-bottom: 1px solid #d9dade; }
QSpinBox::down-button { subcontrol-origin: border; subcontrol-position: bottom right; }
QSpinBox::up-arrow { width: 0; height: 0; border-left: 4px solid transparent; border-right: 4px solid transparent; border-bottom: 6px solid #4e5969; }
QSpinBox::down-arrow { width: 0; height: 0; border-left: 4px solid transparent; border-right: 4px solid transparent; border-top: 6px solid #4e5969; }
QComboBox::drop-down { border:none; width:18px; }
QTabWidget::pane { border: 1px solid #e5e6eb; border-radius: 8px; background: #fff; top:-1px; }
QTabBar::tab { background: transparent; padding: 7px 18px; color:#6b7280; border-bottom:2px solid transparent; }
QTabBar::tab:selected { color: #ff6a00; border-bottom: 2px solid #ff6a00; font-weight:600; }
QTableWidget { background:#fff; border:none; gridline-color:#f0f0f0; }
QHeaderView::section { background:#fafbfc; border:none; border-bottom:1px solid #e9eaec; padding:7px; color:#6b7280; font-weight:600; }
QProgressBar { border:1px solid #e5e6eb; border-radius:7px; background:#fff; height:14px; text-align:center; font-size:11px; color:#4e5969;}
QProgressBar::chunk { background:#ff6a00; border-radius:6px; }
QPlainTextEdit#console { background:#1e2128; color:#d7dae0; border:none; border-radius:8px; font-family:'Cascadia Mono','Consolas',monospace; font-size:12px; }
QCheckBox { spacing:6px; }
QLabel#hint { color:#8a8f99; font-size:12px; }
QLabel#h2 { font-size:15px; font-weight:700; }
QScrollArea { border:none; background:transparent; }
"""


class Bridge(QObject):
    """把工作线程的回调安全地转到 UI 线程。"""
    log = Signal(str)
    round_done = Signal(object)
    progress = Signal(int, int)
    finished = Signal(object, str)
    diag_done = Signal(object)


def dot(color: str) -> QIcon:
    pm = QPixmap(12, 12)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QBrush(QColor(color)))
    p.setPen(Qt.NoPen)
    p.drawEllipse(2, 2, 8, 8)
    p.end()
    return QIcon(pm)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {APP_VER}")
        self.resize(1280, 810)
        self.setMinimumSize(1120, 720)

        self.adb = Adb()
        self.devices: List[DeviceInfo] = []
        self.runner: Optional[TestRunner] = None
        self.bridge = Bridge()
        self.task_cfg, self.qxdm_cfg, self.extra = cfgstore.restore()

        self._build_ui()
        self._apply_config()
        self._wire()
        QTimer.singleShot(300, self.refresh_devices)
        QTimer.singleShot(600, self.detect_qxdm)

    # ================= UI 构建 =================
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        root.addWidget(self._build_topbar())

        split = QSplitter(Qt.Horizontal)
        split.addWidget(self._build_left())
        split.addWidget(self._build_right())
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([470, 790])
        root.addWidget(split, 1)

        root.addLayout(self._build_bottom())

    def _build_topbar(self) -> QWidget:
        bar = QFrame()
        bar.setStyleSheet("QFrame{background:#fff;border:1px solid #e5e6eb;border-radius:8px;}")
        h = QHBoxLayout(bar)
        h.setContentsMargins(14, 10, 14, 10)

        title = QLabel(f"📶 {APP_NAME}")
        title.setObjectName("h2")
        h.addWidget(title)
        h.addSpacing(18)

        h.addWidget(QLabel("测试设备："))
        self.cb_device = QComboBox()
        self.cb_device.setMinimumWidth(400)
        h.addWidget(self.cb_device)

        self.btn_refresh = QPushButton("🔄 刷新设备")
        h.addWidget(self.btn_refresh)

        self.lb_status = QLabel("● 未连接")
        self.lb_status.setStyleSheet("color:#d23b2e;font-weight:600;")
        h.addWidget(self.lb_status)
        h.addStretch(1)

        self.lb_qxdm = QLabel("QXDM：检测中…")
        self.lb_qxdm.setObjectName("hint")
        h.addWidget(self.lb_qxdm)
        return bar

    def _build_left(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        v = QVBoxLayout(inner)
        v.setContentsMargins(0, 0, 8, 0)
        v.setSpacing(4)

        # ---- 目标号码 ----
        g1 = QGroupBox("① 目标号码")
        l1 = QVBoxLayout(g1)
        self.tx_numbers = QPlainTextEdit()
        self.tx_numbers.setPlaceholderText("每行一个号码，例如：\n10086\n13800138000")
        self.tx_numbers.setFixedHeight(78)
        l1.addWidget(self.tx_numbers)
        row = QHBoxLayout()
        row.addWidget(QLabel("取号方式："))
        self.cb_numode = QComboBox()
        self.cb_numode.addItems(["轮询", "随机", "固定第一个"])
        row.addWidget(self.cb_numode)
        row.addStretch(1)
        l1.addLayout(row)
        v.addWidget(g1)

        # ---- 执行动作 ----
        g2 = QGroupBox("② 执行动作与循环")
        l2 = QGridLayout(g2)
        l2.setVerticalSpacing(8)

        self.ck_use_cases = QCheckBox("启用独立用例模式（每条 case 单独配置电话/短信）")
        l2.addWidget(self.ck_use_cases, 0, 0, 1, 2)

        # 简单模式控件容器
        self.simple_mode_widget = QWidget()
        simple_l = QGridLayout(self.simple_mode_widget)
        simple_l.setContentsMargins(0, 0, 0, 0)
        simple_l.setVerticalSpacing(8)
        self.ck_call = QCheckBox("自动打电话")
        self.ck_sms = QCheckBox("自动发短信")
        simple_l.addWidget(self.ck_call, 0, 0)
        simple_l.addWidget(self.ck_sms, 0, 1)
        simple_l.addWidget(QLabel("动作顺序："), 1, 0)
        self.cb_order = QComboBox()
        self.cb_order.addItems(["先电话后短信", "先短信后电话"])
        simple_l.addWidget(self.cb_order, 1, 1)
        l2.addWidget(self.simple_mode_widget, 1, 0, 1, 2)

        # 用例表格（默认隐藏）
        self.tw_cases = QTableWidget(0, 6)
        self.tw_cases.setHorizontalHeaderLabels(["启用", "号码", "打电话", "发短信", "重复", "短信内容（可选）"])
        self.tw_cases.verticalHeader().setVisible(False)
        self.tw_cases.setSelectionBehavior(QTableWidget.SelectRows)
        self.tw_cases.setEditTriggers(QTableWidget.DoubleClicked | QTableWidget.EditKeyPressed)
        hh = self.tw_cases.horizontalHeader()
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        hh.setSectionResizeMode(5, QHeaderView.Stretch)
        self.tw_cases.setFixedHeight(160)
        l2.addWidget(self.tw_cases, 2, 0, 1, 2)

        # 用例操作按钮
        self.case_btns_widget = QWidget()
        case_h = QHBoxLayout(self.case_btns_widget)
        case_h.setContentsMargins(0, 0, 0, 0)
        self.btn_case_add = QPushButton("➕ 添加")
        self.btn_case_del = QPushButton("➖ 删除")
        self.btn_case_up = QPushButton("⬆ 上移")
        self.btn_case_down = QPushButton("⬇ 下移")
        self.btn_case_from_nums = QPushButton("📋 从号码生成")
        case_h.addWidget(self.btn_case_add)
        case_h.addWidget(self.btn_case_del)
        case_h.addWidget(self.btn_case_up)
        case_h.addWidget(self.btn_case_down)
        case_h.addWidget(self.btn_case_from_nums)
        case_h.addStretch(1)
        l2.addWidget(self.case_btns_widget, 3, 0, 1, 2)
        self.tw_cases.setVisible(False)
        self.case_btns_widget.setVisible(False)

        l2.addWidget(QLabel("循环次数："), 4, 0)
        self.sp_loops = QSpinBox()
        self.sp_loops.setRange(0, 100000)
        self.sp_loops.setSuffix("  次（0=无限）")
        l2.addWidget(self.sp_loops, 4, 1)
        l2.addWidget(QLabel("每轮间隔："), 5, 0)
        self.sp_interval = QSpinBox()
        self.sp_interval.setRange(0, 7200)
        self.sp_interval.setSuffix(" 秒")
        l2.addWidget(self.sp_interval, 5, 1)
        l2.addWidget(QLabel("间隔随机±："), 6, 0)
        self.sp_rand = QSpinBox()
        self.sp_rand.setRange(0, 600)
        self.sp_rand.setSuffix(" 秒")
        l2.addWidget(self.sp_rand, 6, 1)
        v.addWidget(g2)

        # ---- 通话参数 ----
        g3 = QGroupBox("③ 通话参数")
        l3 = QGridLayout(g3)
        l3.addWidget(QLabel("振铃超时："), 0, 0)
        self.sp_ring = QSpinBox()
        self.sp_ring.setRange(5, 300)
        self.sp_ring.setSuffix(" 秒")
        l3.addWidget(self.sp_ring, 0, 1)
        l3.addWidget(QLabel("接通后保持："), 1, 0)
        self.sp_hold = QSpinBox()
        self.sp_hold.setRange(0, 7200)
        self.sp_hold.setSuffix(" 秒")
        l3.addWidget(self.sp_hold, 1, 1)
        l3.addWidget(QLabel("SIM 卡槽："), 2, 0)
        self.cb_sim = QComboBox()
        self.cb_sim.addItems(["跟随系统默认", "卡槽 1", "卡槽 2"])
        l3.addWidget(self.cb_sim, 2, 1)
        self.ck_callui = QCheckBox("走拨号盘 UI 路径（更贴近真人操作，稍慢）")
        l3.addWidget(self.ck_callui, 3, 0, 1, 2)
        v.addWidget(g3)

        # ---- 短信参数 ----
        g4 = QGroupBox("④ 短信参数")
        l4 = QGridLayout(g4)
        l4.addWidget(QLabel("短信内容："), 0, 0)
        self.ed_body = QLineEdit()
        self.ed_body.setPlaceholderText("支持变量 {idx} 轮次、{time} 时间")
        l4.addWidget(self.ed_body, 0, 1)
        l4.addWidget(QLabel("发送方式："), 1, 0)
        self.cb_smsm = QComboBox()
        self.cb_smsm.addItems(["auto（推荐：自动找发送键）", "intent（仅UI定位）",
                               "key（方向键盲发）", "service（免UI直发·需支持）"])
        l4.addWidget(self.cb_smsm, 1, 1)
        self.ck_smsverify = QCheckBox("校验发件箱，确认真的发出去了")
        l4.addWidget(self.ck_smsverify, 2, 0, 1, 2)
        v.addWidget(g4)

        # ---- 结果 ----
        g5 = QGroupBox("⑤ 结果与取证")
        l5 = QGridLayout(g5)
        l5.addWidget(QLabel("输出目录："), 0, 0)
        self.ed_out = QLineEdit()
        l5.addWidget(self.ed_out, 0, 1)
        self.btn_out = QPushButton("浏览…")
        l5.addWidget(self.btn_out, 0, 2)
        self.ck_evidence = QCheckBox("失败时自动抓截图 + logcat")
        l5.addWidget(self.ck_evidence, 1, 0, 1, 3)
        v.addWidget(g5)

        v.addStretch(1)
        scroll.setWidget(inner)
        return scroll

    def _build_right(self) -> QWidget:
        tabs = QTabWidget()

        # --- 运行日志 ---
        w1 = QWidget()
        v1 = QVBoxLayout(w1)
        v1.setContentsMargins(8, 8, 8, 8)
        self.console = QPlainTextEdit()
        self.console.setObjectName("console")
        self.console.setReadOnly(True)
        self.console.setMaximumBlockCount(6000)
        v1.addWidget(self.console)
        h = QHBoxLayout()
        self.btn_clearlog = QPushButton("清空日志")
        h.addWidget(self.btn_clearlog)
        h.addStretch(1)
        v1.addLayout(h)
        tabs.addTab(w1, "运行日志")

        # --- 结果表格 ---
        w2 = QWidget()
        v2 = QVBoxLayout(w2)
        v2.setContentsMargins(8, 8, 8, 8)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["#", "号码", "开始时间", "通话", "通话详情", "短信", "短信详情", "QXDM日志"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(4, QHeaderView.Stretch)
        hh.setSectionResizeMode(6, QHeaderView.Stretch)
        v2.addWidget(self.table)
        tabs.addTab(w2, "结果明细")

        # --- QXDM 设置 ---
        tabs.addTab(self._build_qxdm_tab(), "QXDM 抓 Log")

        # --- 使用说明 ---
        tabs.addTab(self._build_help_tab(), "使用说明")
        return tabs

    def _build_qxdm_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(12, 12, 12, 12)

        self.ck_qxdm = QCheckBox("启用 QXDM 自动抓取（测试开始自动开抓，结束自动保存）")
        f = self.ck_qxdm.font()
        f.setBold(True)
        self.ck_qxdm.setFont(f)
        v.addWidget(self.ck_qxdm)

        g = QGroupBox("后端选择")
        gl = QGridLayout(g)
        gl.addWidget(QLabel("抓取后端："), 0, 0)
        self.cb_backend = QComboBox()
        self.cb_backend.addItems([
            "auto（自动探测，推荐）",
            "quts（QXDM5 / QUTS Python API）",
            "com5（QXDM5 COM 接口）",
            "com4（QXDM4 COM 接口）",
            "mdlog（手机端 diag_mdlog，无需 QXDM）",
        ])
        gl.addWidget(self.cb_backend, 0, 1)
        self.btn_detect = QPushButton("探测本机可用后端")
        gl.addWidget(self.btn_detect, 0, 2)
        self.btn_diag = QPushButton("DIAG 自检")
        self.btn_diag.setObjectName("primary")
        gl.addWidget(self.btn_diag, 0, 3)
        self.lb_detect = QLabel("尚未探测")
        self.lb_detect.setObjectName("hint")
        self.lb_detect.setWordWrap(True)
        gl.addWidget(self.lb_detect, 1, 0, 1, 4)
        v.addWidget(g)

        g2 = QGroupBox("抓取配置")
        gl2 = QGridLayout(g2)
        gl2.addWidget(QLabel("dmc 配置文件："), 0, 0)
        self.ed_dmc = QLineEdit()
        self.ed_dmc.setPlaceholderText("选填。决定抓哪些 log 项，不填用 QXDM 当前默认配置")
        gl2.addWidget(self.ed_dmc, 0, 1)
        self.btn_dmc = QPushButton("浏览…")
        gl2.addWidget(self.btn_dmc, 0, 2)

        gl2.addWidget(QLabel("日志格式："), 1, 0)
        self.cb_ext = QComboBox()
        self.cb_ext.addItems(["hdf", "isf"])
        gl2.addWidget(self.cb_ext, 1, 1)

        gl2.addWidget(QLabel("Diag COM 口："), 2, 0)
        self.sp_com = QSpinBox()
        self.sp_com.setRange(0, 256)
        self.sp_com.setPrefix("COM ")
        self.sp_com.setSpecialValueText("自动（0=不指定）")
        gl2.addWidget(self.sp_com, 2, 1)
        self.btn_ports = QPushButton("列出串口")
        gl2.addWidget(self.btn_ports, 2, 2)

        self.ck_perround = QCheckBox("每轮单独保存一个 log 文件（强烈推荐，便于定位具体那一次）")
        gl2.addWidget(self.ck_perround, 3, 0, 1, 3)
        self.ck_visible = QCheckBox("显示 QXDM 窗口")
        gl2.addWidget(self.ck_visible, 4, 0, 1, 3)
        v.addWidget(g2)

        self.tx_ports = QPlainTextEdit()
        self.tx_ports.setReadOnly(True)
        self.tx_ports.setPlaceholderText("点「列出串口」可查看本机串口，识别 Diag 端口号")
        self.tx_ports.setFixedHeight(120)
        v.addWidget(self.tx_ports)
        v.addStretch(1)
        return w

    def _build_help_tab(self) -> QWidget:
        tb = QTextBrowser()
        tb.setOpenExternalLinks(True)
        tb.setStyleSheet("QTextBrowser{border:none;padding:14px;background:#fff;}")
        tb.setHtml("""
<h3>三步开跑</h3>
<ol>
<li><b>手机准备</b>：设置 → 更多设置 → 开发者选项，打开「USB 调试」和
<b>「USB 调试（安全设置）」</b>（这一项必须开，否则模拟点击会被 MIUI/HyperOS 拦截）。
首次插线在手机上点「一律允许」。</li>
<li><b>填号码、勾动作</b>：左侧填目标号码，勾上要跑的动作，设好循环次数和间隔。</li>
<li><b>点开始</b>：工具会自动开 QXDM 抓 log → 打电话/发短信 → 每轮切片存 log → 生成报告。</li>
</ol>

<h3>QXDM 抓 log 说明</h3>
<p>工具内置 4 种后端，按顺序自动降级，哪个能用就用哪个：</p>
<ul>
<li><b>quts</b>：QXDM5 自带的 Python 接口。<u>最推荐</u>，直接用 adb 序列号匹配 Diag 端口，不用人肉选 COM 口。</li>
<li><b>com5 / com4</b>：老版本 QXDM 的 COM 自动化接口。com4 需要在上面填 Diag COM 口。</li>
<li><b>mdlog</b>：不装 QXDM 也能用。直接调手机里的 diag_mdlog 抓 qmdl，结束后自动 pull 回电脑。
需要工程版固件或 root。</li>
</ul>
<p><b>前提</b>：手机的 <b>Diag 端口必须打开</b>，否则 QXDM 看不到设备。小米工程版一般可用
<code>*#*#284#*#*</code> 或在开发者选项里切换 USB 配置为 <code>diag,adb</code>。</p>

<h3>产出物</h3>
<p>每次运行生成一个 <code>session_日期时间</code> 目录，里面有：</p>
<ul>
<li><code>report.html</code> —— 可视化报告，通过率一目了然</li>
<li><code>report.csv</code> —— 明细数据，可直接丢进 Excel</li>
<li><code>qxdm/</code> —— 每轮的 QXDM log 切片</li>
<li><code>evidence/</code> —— 失败那一轮的截图和 logcat</li>
</ul>

<h3>常见问题</h3>
<p><b>短信点不了发送键？</b>把「发送方式」改成 <code>key</code> 试试；如果机型支持，
<code>service</code> 模式完全不依赖界面，最稳。</p>
<p><b>挂断没反应？</b>确认「USB 调试（安全设置）」已打开。</p>
<p><b>找不到 adb？</b>把 platform-tools 文件夹放到本 exe 同级目录即可。</p>
<p style="color:#c33"><b>提醒</b>：拨号和短信会产生真实资费，建议用测试卡跑。</p>
""")
        return tb

    def _build_bottom(self) -> QHBoxLayout:
        h = QHBoxLayout()
        self.btn_start = QPushButton("▶  开始自动化测试")
        self.btn_start.setObjectName("primary")
        self.btn_pause = QPushButton("⏸ 暂停")
        self.btn_stop = QPushButton("⏹ 停止")
        self.btn_stop.setObjectName("danger")
        self.btn_pause.setEnabled(False)
        self.btn_stop.setEnabled(False)
        h.addWidget(self.btn_start)
        h.addWidget(self.btn_pause)
        h.addWidget(self.btn_stop)
        h.addSpacing(14)
        self.pbar = QProgressBar()
        self.pbar.setValue(0)
        h.addWidget(self.pbar, 1)
        self.lb_stat = QLabel("就绪")
        self.lb_stat.setObjectName("hint")
        h.addWidget(self.lb_stat)
        self.btn_open = QPushButton("📂 打开结果目录")
        h.addWidget(self.btn_open)
        return h

    # ================= 事件绑定 =================
    def _wire(self):
        self.btn_refresh.clicked.connect(self.refresh_devices)
        self.btn_start.clicked.connect(self.start_test)
        self.btn_pause.clicked.connect(self.toggle_pause)
        self.btn_stop.clicked.connect(self.stop_test)
        self.btn_open.clicked.connect(self.open_results)
        self.btn_clearlog.clicked.connect(self.console.clear)
        self.btn_out.clicked.connect(self.pick_out_dir)
        self.btn_dmc.clicked.connect(self.pick_dmc)
        self.btn_detect.clicked.connect(self.detect_qxdm)
        self.btn_ports.clicked.connect(self.show_ports)
        self.btn_diag.clicked.connect(self.run_diag_check)
        self.bridge.diag_done.connect(self._show_diag_result)

        self.ck_use_cases.stateChanged.connect(self._toggle_case_mode)
        self.btn_case_add.clicked.connect(self._case_add)
        self.btn_case_del.clicked.connect(self._case_del)
        self.btn_case_up.clicked.connect(self._case_up)
        self.btn_case_down.clicked.connect(self._case_down)
        self.btn_case_from_nums.clicked.connect(self._case_from_numbers)

        self.bridge.log.connect(self.append_log)
        self.bridge.round_done.connect(self.add_row)
        self.bridge.progress.connect(self.on_progress)
        self.bridge.finished.connect(self.on_finished)

    # ================= 配置读写 =================
    def _apply_config(self):
        t, q = self.task_cfg, self.qxdm_cfg
        self.tx_numbers.setPlainText("\n".join(t.numbers) if t.numbers else "10086")
        self.cb_numode.setCurrentText(t.number_mode)
        self.ck_call.setChecked(t.do_call)
        self.ck_sms.setChecked(t.do_sms)
        self.cb_order.setCurrentText(t.action_order)
        self.ck_use_cases.setChecked(t.use_cases)
        self._load_cases(t.cases)
        self.sp_loops.setValue(t.loops)
        self.sp_interval.setValue(t.interval_sec)
        self.sp_rand.setValue(t.interval_random)
        self.sp_ring.setValue(t.ring_timeout)
        self.sp_hold.setValue(t.hold_seconds)
        self.ck_callui.setChecked(t.call_use_ui)
        self.cb_sim.setCurrentIndex(0 if t.sim_slot < 0 else t.sim_slot + 1)
        self.ed_body.setText(t.sms_body)
        self.cb_smsm.setCurrentIndex(
            {"auto": 0, "intent": 1, "key": 2, "service": 3}.get(t.sms_method, 0))
        self.ck_smsverify.setChecked(t.sms_verify)
        self.ed_out.setText(t.out_root or cfgstore.default_out_root())
        self.ck_evidence.setChecked(t.capture_on_fail)

        self.ck_qxdm.setChecked(q.enabled)
        idx = {"auto": 0, "quts": 1, "com5": 2, "com4": 3, "mdlog": 4}.get(q.backend, 0)
        self.cb_backend.setCurrentIndex(idx)
        self.ed_dmc.setText(q.dmc_file)
        self.cb_ext.setCurrentText(q.log_ext)
        self.sp_com.setValue(q.com_port)
        self.ck_perround.setChecked(t.log_per_round)
        self.ck_visible.setChecked(q.visible)
        self._toggle_case_mode()

    def _collect_config(self) -> tuple[TaskConfig, QxdmConfig]:
        t = TaskConfig()
        t.serial = self.current_serial()
        t.numbers = [x.strip() for x in self.tx_numbers.toPlainText().splitlines() if x.strip()]
        t.number_mode = self.cb_numode.currentText()
        t.do_call = self.ck_call.isChecked()
        t.do_sms = self.ck_sms.isChecked()
        t.action_order = self.cb_order.currentText()
        t.use_cases = self.ck_use_cases.isChecked()
        t.cases = self._save_cases()
        t.loops = self.sp_loops.value()
        t.interval_sec = self.sp_interval.value()
        t.interval_random = self.sp_rand.value()
        t.ring_timeout = self.sp_ring.value()
        t.hold_seconds = self.sp_hold.value()
        t.call_use_ui = self.ck_callui.isChecked()
        t.sim_slot = self.cb_sim.currentIndex() - 1
        t.sms_body = self.ed_body.text()
        t.sms_method = ["auto", "intent", "key", "service"][self.cb_smsm.currentIndex()]
        t.sms_verify = self.ck_smsverify.isChecked()
        t.out_root = self.ed_out.text().strip() or cfgstore.default_out_root()
        t.capture_on_fail = self.ck_evidence.isChecked()
        t.log_per_round = self.ck_perround.isChecked()

        q = QxdmConfig()
        q.enabled = self.ck_qxdm.isChecked()
        q.backend = ["auto", "quts", "com5", "com4", "mdlog"][self.cb_backend.currentIndex()]
        q.dmc_file = self.ed_dmc.text().strip()
        q.log_ext = self.cb_ext.currentText()
        q.com_port = self.sp_com.value()
        q.visible = self.ck_visible.isChecked()
        q.out_dir = t.out_root
        return t, q

    # ================= 用例表格操作 =================
    def _toggle_case_mode(self):
        use_cases = self.ck_use_cases.isChecked()
        self.simple_mode_widget.setVisible(not use_cases)
        self.tw_cases.setVisible(use_cases)
        self.case_btns_widget.setVisible(use_cases)

    def _load_cases(self, cases: List[CaseConfig]):
        self.tw_cases.setRowCount(0)
        if not cases:
            return
        for c in cases:
            self._add_case_row(c)

    def _save_cases(self) -> List[CaseConfig]:
        out: List[CaseConfig] = []
        for r in range(self.tw_cases.rowCount()):
            number = self.tw_cases.item(r, 1)
            body = self.tw_cases.item(r, 5)
            out.append(CaseConfig(
                number=number.text().strip() if number else "",
                do_call=self.tw_cases.cellWidget(r, 2).isChecked() if self.tw_cases.cellWidget(r, 2) else False,
                do_sms=self.tw_cases.cellWidget(r, 3).isChecked() if self.tw_cases.cellWidget(r, 3) else False,
                repeat=self.tw_cases.cellWidget(r, 4).value() if self.tw_cases.cellWidget(r, 4) else 1,
                sms_body=body.text().strip() if body else "",
                enabled=self.tw_cases.cellWidget(r, 0).isChecked() if self.tw_cases.cellWidget(r, 0) else True,
            ))
        return out

    def _add_case_row(self, case: CaseConfig | None = None):
        if case is None:
            case = CaseConfig(
                number=self.tx_numbers.toPlainText().splitlines()[0].strip()
                if self.tx_numbers.toPlainText().strip() else "",
                do_call=self.ck_call.isChecked(),
                do_sms=self.ck_sms.isChecked(),
            )
        r = self.tw_cases.rowCount()
        self.tw_cases.insertRow(r)

        ck_enable = QCheckBox()
        ck_enable.setChecked(case.enabled)
        self.tw_cases.setCellWidget(r, 0, ck_enable)

        item_number = QTableWidgetItem(case.number)
        self.tw_cases.setItem(r, 1, item_number)

        ck_call = QCheckBox()
        ck_call.setChecked(case.do_call)
        self.tw_cases.setCellWidget(r, 2, ck_call)

        ck_sms = QCheckBox()
        ck_sms.setChecked(case.do_sms)
        self.tw_cases.setCellWidget(r, 3, ck_sms)

        sp_repeat = QSpinBox()
        sp_repeat.setRange(1, 10000)
        sp_repeat.setValue(case.repeat)
        self.tw_cases.setCellWidget(r, 4, sp_repeat)

        item_body = QTableWidgetItem(case.sms_body)
        self.tw_cases.setItem(r, 5, item_body)

    def _case_add(self):
        self._add_case_row()

    def _case_del(self):
        rows = sorted({idx.row() for idx in self.tw_cases.selectedIndexes()}, reverse=True)
        for r in rows:
            self.tw_cases.removeRow(r)

    def _case_up(self):
        row = self.tw_cases.currentRow()
        if row <= 0:
            return
        self._swap_case_rows(row, row - 1)
        self.tw_cases.selectRow(row - 1)

    def _case_down(self):
        row = self.tw_cases.currentRow()
        if row < 0 or row >= self.tw_cases.rowCount() - 1:
            return
        self._swap_case_rows(row, row + 1)
        self.tw_cases.selectRow(row + 1)

    def _swap_case_rows(self, a: int, b: int):
        def row_data(r):
            return {
                "enabled": self.tw_cases.cellWidget(r, 0).isChecked(),
                "number": self.tw_cases.item(r, 1).text(),
                "do_call": self.tw_cases.cellWidget(r, 2).isChecked(),
                "do_sms": self.tw_cases.cellWidget(r, 3).isChecked(),
                "repeat": self.tw_cases.cellWidget(r, 4).value(),
                "body": self.tw_cases.item(r, 5).text(),
            }

        def set_row(r, d):
            self.tw_cases.cellWidget(r, 0).setChecked(d["enabled"])
            self.tw_cases.item(r, 1).setText(d["number"])
            self.tw_cases.cellWidget(r, 2).setChecked(d["do_call"])
            self.tw_cases.cellWidget(r, 3).setChecked(d["do_sms"])
            self.tw_cases.cellWidget(r, 4).setValue(d["repeat"])
            self.tw_cases.item(r, 5).setText(d["body"])

        da, db = row_data(a), row_data(b)
        set_row(a, db)
        set_row(b, da)

    def _case_from_numbers(self):
        nums = [x.strip() for x in self.tx_numbers.toPlainText().splitlines() if x.strip()]
        if not nums:
            QMessageBox.information(self, "提示", "左侧「目标号码」为空，无法生成用例。")
            return
        do_call = self.ck_call.isChecked()
        do_sms = self.ck_sms.isChecked()
        for n in nums:
            self._add_case_row(CaseConfig(number=n, do_call=do_call, do_sms=do_sms, repeat=1))

    # ================= 设备 =================
    def current_serial(self) -> str:
        i = self.cb_device.currentIndex()
        if 0 <= i < len(self.devices):
            return self.devices[i].serial
        return ""

    def refresh_devices(self):
        self.append_log("正在扫描 ADB 设备…")
        try:
            if not self.adb.available:
                self.lb_status.setText("● adb 不可用")
                self.lb_status.setStyleSheet("color:#d23b2e;font-weight:600;")
                self.append_log(f"✘ 找不到可用的 adb（当前路径：{self.adb.adb_path}）。"
                                f"请把 platform-tools 放到本程序同级目录。")
                return
            self.devices = self.adb.devices()
        except AdbError as e:
            self.append_log(f"✘ {e}")
            return
        self.cb_device.clear()
        ok = [d for d in self.devices if d.state == "device"]
        for d in self.devices:
            self.cb_device.addItem(d.display)
        if ok:
            self.lb_status.setText(f"● 已连接 {len(ok)} 台")
            self.lb_status.setStyleSheet("color:#0a7d35;font-weight:600;")
            self.append_log(f"✔ 发现 {len(ok)} 台可用设备：" + "；".join(d.display for d in ok))
        else:
            self.lb_status.setText("● 未连接")
            self.lb_status.setStyleSheet("color:#d23b2e;font-weight:600;")
            self.append_log("✘ 未发现已授权设备。请插好数据线，并在手机上允许 USB 调试。")

    # ================= QXDM =================
    def detect_qxdm(self):
        _, q = self._collect_config()
        ctrl = QxdmController(q, self.current_serial(), self.append_log, self.adb)
        found = ctrl.detect()
        if found:
            names = "、".join(BACKEND_MAP[f].display for f in found)
            self.lb_detect.setText(f"✔ 可用后端：{names}")
            self.lb_detect.setStyleSheet("color:#0a7d35;")
            self.lb_qxdm.setText(f"QXDM：{BACKEND_MAP[found[0]].display}")
        else:
            self.lb_detect.setText(
                "✘ 未发现可用后端。请确认已安装 QXDM5/QXDM4，或手机支持 diag_mdlog。"
                "（mdlog 后端需要先连上设备再探测）")
            self.lb_detect.setStyleSheet("color:#d23b2e;")
            self.lb_qxdm.setText("QXDM：未就绪")

    def show_ports(self):
        self.tx_ports.setPlainText("\n".join(list_serial_ports()) or "未发现串口")

    # ================= DIAG 自检 =================
    def run_diag_check(self):
        serial = self.current_serial()
        if not serial:
            QMessageBox.warning(self, "提示", "请先选择一台已连接的设备，再点「DIAG 自检」。")
            return
        self.btn_diag.setEnabled(False)
        self.btn_diag.setText("自检中…")
        self.append_log("[DIAG] 开始自检（检测 DIAG 口 / diag_mdlog / QXDM 后端）…")

        def worker():
            try:
                res = diag_selfcheck(serial, self.adb, self.append_log)
            except Exception as e:  # noqa: BLE001
                res = {
                    "verdict": f"自检异常：{e}",
                    "level": "error",
                    "steps": [],
                    "adb_ok": False, "usb_config": "", "diag_mdlog": False,
                    "diag_port_pc": False, "qxdm_backends": [],
                }
            self.bridge.diag_done.emit(res)

        threading.Thread(target=worker, daemon=True).start()

    def _show_diag_result(self, res: dict):
        self.btn_diag.setEnabled(True)
        self.btn_diag.setText("DIAG 自检")

        dlg = QDialog(self)
        dlg.setWindowTitle("DIAG 自检结果")
        dlg.resize(640, 480)
        v = QVBoxLayout(dlg)

        level = res.get("level", "warn")
        color = {"ok": "#0a7d35", "warn": "#d98a00", "error": "#d23b2e"}.get(level, "#4e5969")
        verdict = QLabel(res.get("verdict", ""))
        verdict.setStyleSheet(f"color:{color}; font-weight:700; font-size:14px;")
        verdict.setWordWrap(True)
        v.addWidget(verdict)

        checks = [
            ("ADB 连接正常", res.get("adb_ok")),
            (f"USB 配置含 diag（当前：{res.get('usb_config') or '空'}）",
             bool(res.get("usb_config") and "diag" in res["usb_config"])),
            ("手机带 diag_mdlog 二进制", res.get("diag_mdlog")),
            ("电脑识别到 Diag 端口（设备管理器）", res.get("diag_port_pc")),
            ("本机有可用 QXDM 后端", bool(res.get("qxdm_backends"))),
        ]
        for name, ok in checks:
            lab = QLabel(("✅ " if ok else "⚪ ") + name)
            lab.setStyleSheet(f"color:{'#0a7d35' if ok else '#8a8f99'};")
            v.addWidget(lab)

        if res.get("qxdm_backends"):
            be = QLabel("可用后端：" + "、".join(BACKEND_MAP[b].display for b in res["qxdm_backends"]))
            be.setStyleSheet("color:#4e5969;")
            v.addWidget(be)

        steps = res.get("steps") or []
        if steps:
            v.addWidget(QLabel("建议步骤："))
            tb = QPlainTextEdit("\n".join(f"{i + 1}. {s}" for i, s in enumerate(steps)))
            tb.setReadOnly(True)
            tb.setMinimumHeight(150)
            tb.setStyleSheet("background:#fafbfc; border:1px solid #e5e6eb; border-radius:6px;")
            v.addWidget(tb)

        ok_btn = QPushButton("知道了")
        ok_btn.setObjectName("primary")
        ok_btn.clicked.connect(dlg.accept)
        v.addWidget(ok_btn)
        dlg.exec()

    def pick_dmc(self):
        p, _ = QFileDialog.getOpenFileName(self, "选择 QXDM 配置文件", "", "QXDM 配置 (*.dmc);;所有文件 (*.*)")
        if p:
            self.ed_dmc.setText(p)

    def pick_out_dir(self):
        p = QFileDialog.getExistingDirectory(self, "选择结果输出目录", self.ed_out.text())
        if p:
            self.ed_out.setText(p)

    # ================= 运行控制 =================
    def start_test(self):
        t, q = self._collect_config()
        if not t.serial:
            QMessageBox.warning(self, "提示", "请先选择一台已连接的设备。")
            return
        if t.use_cases:
            enabled = [c for c in t.cases if c.enabled]
            if not enabled:
                QMessageBox.warning(self, "提示", "用例模式已启用，但没有任何启用的用例。请先添加用例。")
                return
            bad = [c.number for c in enabled if not c.number.strip()]
            if bad:
                QMessageBox.warning(self, "提示", "存在号码为空的启用用例，请检查。")
                return
            if not any(c.do_call or c.do_sms for c in enabled):
                QMessageBox.warning(self, "提示", "启用的用例中至少要勾选打电话或发短信之一。")
                return
        else:
            if not t.numbers:
                QMessageBox.warning(self, "提示", "请至少填写一个目标号码。")
                return
            if not t.do_call and not t.do_sms:
                QMessageBox.warning(self, "提示", "请至少勾选一项动作（打电话 / 发短信）。")
                return
        if t.loops == 0:
            r = QMessageBox.question(self, "确认", "循环次数为 0 表示无限循环，直到手动停止。确定继续？")
            if r != QMessageBox.Yes:
                return

        cfgstore.save(t, q)
        self.task_cfg, self.qxdm_cfg = t, q
        self.table.setRowCount(0)
        self.pbar.setValue(0)

        self.runner = TestRunner(
            self.adb, t, q,
            on_log=self.bridge.log.emit,
            on_round=self.bridge.round_done.emit,
            on_progress=self.bridge.progress.emit,
            on_finish=self.bridge.finished.emit,
        )
        self.runner.start()
        self.btn_start.setEnabled(False)
        self.btn_pause.setEnabled(True)
        self.btn_stop.setEnabled(True)
        self.btn_pause.setText("⏸ 暂停")
        self.lb_stat.setText("运行中…")

    def toggle_pause(self):
        if not self.runner:
            return
        if self.btn_pause.text().startswith("⏸"):
            self.runner.pause()
            self.btn_pause.setText("▶ 继续")
            self.lb_stat.setText("已暂停")
            self.append_log("⏸ 已暂停（当前轮次完成后生效）")
        else:
            self.runner.resume()
            self.btn_pause.setText("⏸ 暂停")
            self.lb_stat.setText("运行中…")
            self.append_log("▶ 已继续")

    def stop_test(self):
        if self.runner:
            self.append_log("正在停止…（会先把 QXDM log 安全落盘，请稍候）")
            self.lb_stat.setText("停止中…")
            self.btn_stop.setEnabled(False)
            self.btn_pause.setEnabled(False)
            self.runner.stop()

    def open_results(self):
        d = self.ed_out.text().strip() or cfgstore.default_out_root()
        os.makedirs(d, exist_ok=True)
        try:
            os.startfile(d)  # noqa: S606
        except Exception:  # noqa: BLE001
            subprocess.Popen(["explorer", d])

    # ================= 回调 =================
    def append_log(self, msg: str):
        self.console.appendPlainText(msg)

    def add_row(self, rec: RoundRecord):
        r = self.table.rowCount()
        self.table.insertRow(r)
        qxdm_text = rec.call_qxdm or rec.sms_qxdm or ""
        vals = [str(rec.idx), rec.number, rec.start_time, rec.call_ok, rec.call_detail,
                rec.sms_ok, rec.sms_detail, qxdm_text]
        for c, v in enumerate(vals):
            item = QTableWidgetItem(v)
            if v == "PASS":
                item.setForeground(QColor("#0a7d35"))
                item.setFont(QFont("", -1, QFont.Bold))
            elif v == "FAIL":
                item.setForeground(QColor("#d23b2e"))
                item.setFont(QFont("", -1, QFont.Bold))
            self.table.setItem(r, c, item)
        self.table.scrollToBottom()

    def on_progress(self, done: int, total: int):
        if total > 0:
            self.pbar.setMaximum(total)
            self.pbar.setValue(done)
            self.lb_stat.setText(f"{done}/{total} 轮")
        else:
            self.pbar.setMaximum(0)
            self.lb_stat.setText(f"已完成 {done} 轮（无限模式）")

    def on_finished(self, records, session_dir: str):
        self.btn_start.setEnabled(True)
        self.btn_pause.setEnabled(False)
        self.btn_stop.setEnabled(False)
        self.pbar.setMaximum(100)
        self.pbar.setValue(100)
        n = len(records or [])
        self.lb_stat.setText(f"已结束 · {n} 轮")
        self.runner = None
        if session_dir and os.path.isdir(session_dir):
            r = QMessageBox.information(
                self, "执行完成",
                f"共执行 {n} 轮。\n\n结果目录：\n{session_dir}\n\n是否打开？",
                QMessageBox.Yes | QMessageBox.No)
            if r == QMessageBox.Yes:
                try:
                    os.startfile(session_dir)  # noqa: S606
                except Exception:  # noqa: BLE001
                    pass

    def closeEvent(self, e):
        if self.runner and self.runner.is_alive():
            r = QMessageBox.question(self, "确认退出", "测试仍在运行，退出会中断并保存日志。确定退出？")
            if r != QMessageBox.Yes:
                e.ignore()
                return
            self.runner.stop()
            self.runner.join(timeout=20)
        try:
            t, q = self._collect_config()
            cfgstore.save(t, q)
        except Exception:  # noqa: BLE001
            pass
        e.accept()


def run():
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setStyleSheet(QSS)
    app.setFont(QFont("Microsoft YaHei UI", 9))
    w = MainWindow()
    w.show()
    sys.exit(app.exec())
