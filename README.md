# 小米外场自动化测试工具（XMFieldAuto）

> 自动打电话 · 自动发短信 · 自动抓取 QXDM / Modem log 的桌面工具（PySide6 + ADB）。
> 面向手机外场测试场景：把"反复手动拨号/发短信/抓 log"变成一键可重复的自动化任务。

> **说明**：本仓库为**源码 / DEMO** 仓库，不含预编译的 `.exe`。请按下方「从源码运行 / 打包」自行构建。

---

## ✨ 功能特性

- **自动打电话**：ADB 驱动拨号，多信号综合判定"已接通"（兼容 MIUI / HyperOS 的 `dumpsys` 差异），支持接通后保持 N 秒、未接通超时判定。
- **自动发短信**：支持 UI 自动点击 / 无障碍 / `service call` 多种方式，发送后自动校验。
- **QXDM / Modem log 抓取**：每通电话、每条短信**单独存一个 `.hdf`**，并自动配对当次 log，便于精确定位到某一次异常。
- **DIAG 自检**：一键检测 ADB 连通、DIAG 端口、QXDM 后端可用性，给出明确结论与处理建议。
- **多用例独立配置**：打电话 / 发短信可独立开关与编排顺序，未来可扩展更多 case。
- **结果明细 & 日志落盘**：实时控制台 + 结果表，整场 `run.log` 与每动作独立日志。

---

## 🖼️ 界面截图

| 运行日志 | 结果明细 | QXDM 设置 |
| --- | --- | --- |
| ![运行日志](preview/01_运行日志.png) | ![结果明细](preview/02_结果明细.png) | ![QXDM设置](preview/03_QXDM设置.png) |

---

## 📁 目录结构

```
XMFieldAuto/
├── src/                  # 源码
│   ├── main.py           # 程序入口
│   ├── core/             # 核心逻辑
│   │   ├── adb.py        # ADB 封装（定位 adb、设备发现、shell）
│   │   ├── telephony.py  # 通话 / 短信控制
│   │   ├── qxdm.py       # QXDM / Modem log 抓取 + DIAG 自检
│   │   ├── runner.py     # 任务编排、结果记录、每动作日志
│   │   └── config.py     # 配置持久化
│   └── ui/
│       └── main_window.py# PySide6 主界面
├── tests/                # 单元测试 / Mock 回归
├── preview/              # 界面截图（README 引用）
├── dist_extra/
│   └── platform-tools/   # 放置 adb 二进制（不入库，需自行放入）
├── build.py              # 一键 PyInstaller 打包
├── config.json           # 运行配置（默认）
├── requirements.txt
├── 使用说明.md            # 详细使用说明
└── README.md
```

---

## 🔧 环境要求

- Windows 10/11（ADB 驱动依赖）
- Python 3.11+
- 一台已开启 **USB 调试** 的 Android 手机（工程机建议开启 DIAG 口以抓 Modem log）
- `dist_extra/platform-tools/` 下放置：
  - `adb.exe`
  - `AdbWinApi.dll`
  - `AdbWinUsbApi.dll`

  > 下载地址：<https://developer.android.com/tools/releases/platform-tools>
  > 解压后把上述三个文件放进 `dist_extra/platform-tools/` 即可（打包时会一并内置进 `.exe`）。

---

## 🚀 快速开始

### 1. 克隆并安装依赖

```bash
git clone <你的仓库地址> XMFieldAuto
cd XMFieldAuto
pip install -r requirements.txt
```

### 2. 从源码运行（开发 / 调试）

```bash
python src/main.py
```

### 3. 打包成单文件 `.exe`

```bash
python build.py
```

产物在 `release/小米外场自动化测试工具.exe`（已内置 platform-tools / adb），双击即可运行。

---

## ⚙️ 配置说明

配置文件为 `config.json`（程序关闭时自动保存界面设置）：

- `task.numbers`：被叫号码列表（如 `["10086"]`）
- `task.do_call` / `task.do_sms`：是否打电话 / 发短信（可独立开关）
- `task.action_order`：动作编排（如「先电话后短信」）
- `task.loops` / `task.interval_sec`：轮次与间隔
- `task.ring_timeout` / `task.hold_seconds`：振铃超时 / 接通保持时长
- `task.out_root` / `qxdm.out_dir`：结果 & log 输出根目录（默认 `./Results`）
- `qxdm.enabled` / `qxdm.backend`：是否抓 log，后端 `auto`（会自动在 QXDM5 / COM / mdlog 间降级）

---

## 📡 关于 QXDM / Modem log

抓取 Modem log 需要手机 **DIAG 端口** 已打开：

- 工程机拨号盘输入 `*#*#13491#*#*`（部分机型 `*#*#995995#*#*`），弹窗点「是」让手机重启用 DIAG；
- 或 root 后执行 `setprop sys.usb.config diag,adb`；
- 验证：`adb shell getprop sys.usb.config` 输出应包含 `diag`，设备管理器应出现 `Qualcomm HS-USB Diagnostics` 端口。

QXDM 抓取后端按优先级自动降级：

1. **QXDM5 / QUTS Python API**（推荐，需安装 QPST + QXDM5）
2. **COM 直连**（老版本 QXDM）
3. **手机端 `diag_mdlog`**（无需电脑装 QXDM，需手机带该二进制）

若本机未安装 QXDM，可改用第 3 种（手机端 `diag_mdlog`）。点主界面「DIAG 自检」可一键诊断。

---

## ❓ 常见问题

**Q：电话已接通却仍显示超时？**
A：`is_connected()` 已综合 `dumpsys telecom ACTIVE` / `mCallState=2` / 音频 `MODE_IN_CALL` 多信号判定，避免单一信号抖动误判。如仍异常，调大 `ring_timeout`。

**Q：打包失败 / 报缺模块？**
A：确保 `requirements.txt` 已安装；`build.py` 已内置 PySide6 子模块排除与 `hidden-import`（含 `serial`/`win32com`）。

**Q：QSpinBox 上下箭头点不动？**
A：主界面 QSS 已显式绘制 `up-button` / `down-button` 子控件，正常可用。

**Q：每通电话/短信的 log 在哪？**
A：在 `Results/<会话>/actions/` 下，按 `CALL_xxxx_*.log` / `SMS_xxxx_*.log` 命名，配对的 QXDM 切片在同会话 `qxdm/` 目录。

---

## 📄 许可证

[MIT](LICENSE) © 2026 XMFieldAuto
