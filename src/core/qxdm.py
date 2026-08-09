# -*- coding: utf-8 -*-
"""
QXDM 抓 log 控制层
-------------------
现实里外场同事电脑上的 QXDM 版本五花八门，一条路走不通就全废。
所以这里做了 4 层后端，自动探测 + 自动降级：

  1) QUTS/QXDM5 Python API  —— 最优。用 adb 序列号直接匹配 Diagnostics 端口，
                                不用人肉选 COM 口。（QXDM5 自带 Support/python）
  2) QXDM5 COM              —— Dispatch("QXDM.QXDM5AutoApplication")
  3) QXDM4 COM              —— Dispatch("QXDM.QXDMAutoApplication") + GetAutomationWindow()
  4) diag_mdlog (端侧)      —— 完全不依赖 QXDM，手机端直接抓 qmdl 再 pull 回来，
                                适合 QXDM 装不上/没 license 的机器。

对外统一接口：available() / start() / save(path) / stop(path)
"""

from __future__ import annotations

import glob
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Callable, List, Optional

Logger = Callable[[str], None]


def _noop(_: str) -> None:
    pass


QXDM5_PY_PATHS = [
    r"C:\Program Files (x86)\Qualcomm\QXDM5\Support\python",
    r"C:\Program Files (x86)\Qualcomm\QUTS\Support\python",
    r"C:\Program Files\Qualcomm\QXDM5\Support\python",
    r"C:\Program Files\Qualcomm\QUTS\Support\python",
]


@dataclass
class QxdmConfig:
    enabled: bool = True
    backend: str = "auto"          # auto / quts / com5 / com4 / mdlog / off
    dmc_file: str = ""             # QXDM 配置文件（决定抓哪些 log 项）
    out_dir: str = ""              # log 输出目录
    com_port: int = 0              # QXDM4 COM 后端需要
    visible: bool = True
    log_ext: str = "hdf"           # hdf / isf
    quts_py_path: str = ""         # 自定义 QXDM5 Support/python 路径
    mdlog_mask: str = ""           # diag_mdlog 的 cfg 掩码文件（端侧路径）


class QxdmBackendBase:
    name = "base"
    display = "基类"

    def __init__(self, cfg: QxdmConfig, serial: str = "", log: Logger = _noop, adb=None):
        self.cfg = cfg
        self.serial = serial
        self.log = log
        self.adb = adb
        self._started = False

    def available(self) -> bool:
        return False

    def start(self) -> bool:
        raise NotImplementedError

    def save(self, path: str) -> bool:
        """保存当前已抓到的 log 并清空缓冲，继续抓。"""
        raise NotImplementedError

    def stop(self, path: str = "") -> bool:
        """保存并结束会话。"""
        raise NotImplementedError

    @property
    def started(self) -> bool:
        return self._started


# ============================================================
# 后端 1：QUTS / QXDM5 Python API（推荐）
# ============================================================
class QutsBackend(QxdmBackendBase):
    name = "quts"
    display = "QXDM5 / QUTS Python API（推荐）"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._handle = None
        self._mods = None

    def _inject_path(self) -> bool:
        paths = ([self.cfg.quts_py_path] if self.cfg.quts_py_path else []) + QXDM5_PY_PATHS
        found = False
        for p in paths:
            if p and os.path.isdir(p) and p not in sys.path:
                sys.path.append(p)
                found = True
            elif p and os.path.isdir(p):
                found = True
        return found

    def _import(self):
        if self._mods:
            return self._mods
        if not self._inject_path():
            return None
        try:
            import QutsClient  # type: ignore
            import QxdmAutomationClient  # type: ignore
            import QxdmAutomationService.ttypes as qtypes  # type: ignore
            self._mods = (QutsClient, QxdmAutomationClient, qtypes)
            return self._mods
        except Exception as e:  # noqa: BLE001
            self.log(f"[QXDM] QUTS Python 库导入失败：{e}")
            return None

    def available(self) -> bool:
        return self._import() is not None

    def _find_device(self):
        """按 adb 序列号找到 Diagnostics 协议句柄。"""
        QutsClient, _, _ = self._mods
        client = QutsClient.QutsClient("XMFieldAuto")
        dm = client.getDeviceManager()
        time.sleep(1)
        devices = dm.getDeviceList()
        if not devices:
            raise RuntimeError("QUTS 未发现任何设备，请确认手机 Diag 端口已开启")
        for el in devices:
            if self.serial and getattr(el, "adbSerialNumber", "") != self.serial:
                continue
            for proto in el.protocols:
                if "Diagnostics" in (proto.description or ""):
                    port = proto.description.split("(")[-1].replace(")", "")
                    return int(proto.deviceHandle), int(proto.protocolHandle), port
        # 序列号没匹配上，退而求其次取第一个有 Diag 的设备
        for el in devices:
            for proto in el.protocols:
                if "Diagnostics" in (proto.description or ""):
                    port = proto.description.split("(")[-1].replace(")", "")
                    self.log("[QXDM] 未按序列号匹配到，使用第一个可用 Diag 端口")
                    return int(proto.deviceHandle), int(proto.protocolHandle), port
        raise RuntimeError("未找到 Diagnostics 端口（手机 Diag 口可能没打开）")

    def start(self) -> bool:
        mods = self._import()
        if not mods:
            return False
        _, QxdmAutomationClient, qtypes = mods
        dev_h, proto_h, port = self._find_device()
        self.log(f"[QXDM] 匹配到 Diag 端口 {port}")

        client = QxdmAutomationClient.QxdmAutomationClient("XMFieldAuto")
        h = client.getQxdmAutomationManager()
        if not h.InitializeService():
            self.log("[QXDM] InitializeService 返回 False（可能服务已在运行，继续）")
        h.SetVisible(bool(self.cfg.visible))

        if self.cfg.dmc_file and os.path.isfile(self.cfg.dmc_file):
            if h.LoadConfig(self.cfg.dmc_file):
                self.log(f"[QXDM] 已加载配置 {os.path.basename(self.cfg.dmc_file)}")
            else:
                self.log("[QXDM] 警告：dmc 配置加载失败，将用 QXDM 当前默认配置抓取")

        info = qtypes.ConnectDeviceInfo(dev_h, proto_h)
        if not h.ConnectToDevice(info):
            raise RuntimeError("QXDM 连接设备失败")
        self._handle = h
        self._started = True
        self.log("[QXDM] 已连接设备，开始抓取")
        return True

    def save(self, path: str) -> bool:
        if not self._handle:
            return False
        os.makedirs(os.path.dirname(path), exist_ok=True)
        ok = bool(self._handle.SaveItemStore(path))
        self.log(f"[QXDM] {'已保存' if ok else '保存失败'} {path}")
        return ok

    def stop(self, path: str = "") -> bool:
        if not self._handle:
            return False
        ok = True
        try:
            self._handle.DisconnectFromDevice()
            if path:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                ok = bool(self._handle.SaveItemStore(path))
                self.log(f"[QXDM] {'已保存' if ok else '保存失败'} {path}")
            time.sleep(1)
            self._handle.Close()
        except Exception as e:  # noqa: BLE001
            self.log(f"[QXDM] 关闭会话异常：{e}")
            ok = False
        finally:
            self._handle = None
            self._started = False
        return ok


# ============================================================
# 后端 2/3：COM 接口（QXDM5 / QXDM4）
# ============================================================
class QxdmComBackend(QxdmBackendBase):
    name = "com"
    display = "QXDM COM 接口"
    PROGIDS: List[str] = []

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._app = None
        self._win = None
        self._co_init = False

    def _ensure_com(self):
        import pythoncom  # type: ignore
        if not self._co_init:
            pythoncom.CoInitialize()
            self._co_init = True

    def available(self) -> bool:
        try:
            import winreg  # noqa: F401
        except Exception:  # noqa: BLE001
            return False
        import winreg
        for pid in self.PROGIDS:
            for root in (winreg.HKEY_CLASSES_ROOT, winreg.HKEY_LOCAL_MACHINE):
                sub = pid if root == winreg.HKEY_CLASSES_ROOT else rf"SOFTWARE\Classes\{pid}"
                try:
                    with winreg.OpenKey(root, sub):
                        return True
                except OSError:
                    continue
        return False

    def _dispatch(self):
        import win32com.client  # type: ignore
        last = None
        for pid in self.PROGIDS:
            try:
                app = win32com.client.Dispatch(pid)
                self.log(f"[QXDM] 已创建 COM 对象 {pid}")
                return app
            except Exception as e:  # noqa: BLE001
                last = e
        raise RuntimeError(f"COM 对象创建失败：{last}")

    def start(self) -> bool:
        self._ensure_com()
        self._app = self._dispatch()
        win = self._app
        # QXDM4 需要再取一层 automation window
        if hasattr(self._app, "GetAutomationWindow"):
            try:
                win = self._app.GetAutomationWindow()
            except Exception:  # noqa: BLE001
                win = self._app
        self._win = win

        for attr, val in (("Visible", self.cfg.visible),):
            try:
                setattr(win, attr, val)
            except Exception:  # noqa: BLE001
                pass
        try:
            if hasattr(win, "SetVisible"):
                win.SetVisible(bool(self.cfg.visible))
        except Exception:  # noqa: BLE001
            pass

        if self.cfg.dmc_file and os.path.isfile(self.cfg.dmc_file):
            try:
                win.LoadConfig(self.cfg.dmc_file)
                self.log(f"[QXDM] 已加载配置 {os.path.basename(self.cfg.dmc_file)}")
            except Exception as e:  # noqa: BLE001
                self.log(f"[QXDM] 加载 dmc 失败：{e}")

        if self.cfg.com_port:
            for meth in ("SetComPort", "COMPortNumber", "COMPort"):
                try:
                    m = getattr(win, meth)
                    m(self.cfg.com_port) if callable(m) else setattr(win, meth, self.cfg.com_port)
                    self.log(f"[QXDM] 已设置 COM 口 {self.cfg.com_port}（{meth}）")
                    break
                except Exception:  # noqa: BLE001
                    continue
        self._started = True
        return True

    def save(self, path: str) -> bool:
        if not self._win:
            return False
        self._ensure_com()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            ok = bool(self._win.SaveItemStore(path))
            self.log(f"[QXDM] {'已保存' if ok else '保存失败'} {path}")
            return ok
        except Exception as e:  # noqa: BLE001
            self.log(f"[QXDM] 保存异常：{e}")
            return False

    def stop(self, path: str = "") -> bool:
        ok = True
        if self._win and path:
            ok = self.save(path)
        try:
            if self._win and hasattr(self._win, "DisconnectFromDevice"):
                self._win.DisconnectFromDevice()
            if self._win and hasattr(self._win, "QuitApplication"):
                self._win.QuitApplication()
            elif self._win and hasattr(self._win, "Close"):
                self._win.Close()
        except Exception as e:  # noqa: BLE001
            self.log(f"[QXDM] 退出异常：{e}")
        finally:
            self._app = self._win = None
            self._started = False
            if self._co_init:
                try:
                    import pythoncom  # type: ignore
                    pythoncom.CoUninitialize()
                except Exception:  # noqa: BLE001
                    pass
                self._co_init = False
        return ok

    def introspect(self) -> List[str]:
        """列出 COM 对象可用方法，方便适配非标准版本。"""
        try:
            self._ensure_com()
            app = self._dispatch()
            win = app.GetAutomationWindow() if hasattr(app, "GetAutomationWindow") else app
            names = set()
            for src in (win, app):
                try:
                    names.update(n for n in dir(src) if not n.startswith("_"))
                    ti = getattr(src, "_oleobj_", None)
                    if ti:
                        names.update(getattr(src, "_prop_map_get_", {}).keys())
                except Exception:  # noqa: BLE001
                    pass
            return sorted(names)
        except Exception as e:  # noqa: BLE001
            return [f"<探测失败: {e}>"]


class Qxdm5ComBackend(QxdmComBackend):
    name = "com5"
    display = "QXDM5 COM 接口"
    PROGIDS = ["QXDM.QXDM5AutoApplication"]


class Qxdm4ComBackend(QxdmComBackend):
    name = "com4"
    display = "QXDM4 COM 接口"
    PROGIDS = ["QXDM.QXDMAutoApplication", "QXDM.Application"]


# ============================================================
# 后端 4：端侧 diag_mdlog（不依赖 QXDM）
# ============================================================
class MdlogBackend(QxdmBackendBase):
    name = "mdlog"
    display = "手机端 diag_mdlog（无需 QXDM）"
    REMOTE_DIR = "/sdcard/xmfa_diag"

    def available(self) -> bool:
        if not self.adb or not self.serial:
            return False
        r = self.adb.shell(self.serial, "which diag_mdlog || ls /system/bin/diag_mdlog", timeout=15)
        return "diag_mdlog" in r.out

    def start(self) -> bool:
        if not self.available():
            self.log("[QXDM] 该设备没有 diag_mdlog（需要工程版/root）")
            return False
        self.adb.shell(self.serial, f"rm -rf {self.REMOTE_DIR}; mkdir -p {self.REMOTE_DIR}", timeout=20)
        mask = f"-f {self.cfg.mdlog_mask} " if self.cfg.mdlog_mask else ""
        cmd = f"nohup diag_mdlog {mask}-o {self.REMOTE_DIR} -s 200 -n 20 >/dev/null 2>&1 &"
        self.adb.shell(self.serial, cmd, timeout=20)
        time.sleep(1.5)
        r = self.adb.shell(self.serial, "pgrep -f diag_mdlog", timeout=15)
        self._started = bool(r.out.strip())
        self.log("[QXDM] diag_mdlog " + ("已启动" if self._started else "启动失败"))
        return self._started

    def save(self, path: str) -> bool:
        # mdlog 无法中途切片，改为落盘时整体 pull
        return True

    def stop(self, path: str = "") -> bool:
        if not self._started:
            return False
        self.adb.shell(self.serial, "diag_mdlog -k || pkill -INT diag_mdlog", timeout=25)
        time.sleep(2.5)
        ok = True
        if path:
            out_dir = os.path.splitext(path)[0] + "_qmdl"
            os.makedirs(out_dir, exist_ok=True)
            r = self.adb.run(["pull", self.REMOTE_DIR, out_dir], serial=self.serial, timeout=300)
            ok = r.ok
            self.log(f"[QXDM] qmdl {'已导出到 ' + out_dir if ok else '导出失败'}")
        self.adb.shell(self.serial, f"rm -rf {self.REMOTE_DIR}", timeout=20)
        self._started = False
        return ok


# ============================================================
# 统一控制器
# ============================================================
BACKENDS = [QutsBackend, Qxdm5ComBackend, Qxdm4ComBackend, MdlogBackend]
BACKEND_MAP = {b.name: b for b in BACKENDS}


class QxdmController:
    def __init__(self, cfg: QxdmConfig, serial: str = "", log: Logger = _noop, adb=None):
        self.cfg = cfg
        self.serial = serial
        self.log = log
        self.adb = adb
        self.backend: Optional[QxdmBackendBase] = None

    def detect(self) -> List[str]:
        """返回当前机器上可用的后端名列表。"""
        ok = []
        for cls in BACKENDS:
            try:
                if cls(self.cfg, self.serial, self.log, self.adb).available():
                    ok.append(cls.name)
            except Exception:  # noqa: BLE001
                continue
        return ok

    def _pick(self) -> Optional[QxdmBackendBase]:
        if self.cfg.backend != "auto":
            cls = BACKEND_MAP.get(self.cfg.backend)
            return cls(self.cfg, self.serial, self.log, self.adb) if cls else None
        for cls in BACKENDS:
            b = cls(self.cfg, self.serial, self.log, self.adb)
            try:
                if b.available():
                    self.log(f"[QXDM] 自动选用后端：{b.display}")
                    return b
            except Exception:  # noqa: BLE001
                continue
        return None

    def start(self) -> bool:
        if not self.cfg.enabled:
            return False
        self.backend = self._pick()
        if not self.backend:
            self.log("[QXDM] 未找到任何可用后端，本次跳过抓 log")
            return False
        try:
            return self.backend.start()
        except Exception as e:  # noqa: BLE001
            self.log(f"[QXDM] 启动失败：{e}")
            self.backend = None
            return False

    def save(self, path: str) -> bool:
        return bool(self.backend and self.backend.save(path))

    def stop(self, path: str = "") -> bool:
        if not self.backend:
            return False
        try:
            return self.backend.stop(path)
        except Exception as e:  # noqa: BLE001
            self.log(f"[QXDM] 停止失败：{e}")
            return False
        finally:
            self.backend = None

    @property
    def running(self) -> bool:
        return bool(self.backend and self.backend.started)


def list_serial_ports() -> List[str]:
    """列出串口，帮助用户识别 Diag 口（QXDM4 COM 后端要用）。"""
    try:
        from serial.tools import list_ports  # type: ignore
        out = []
        for p in list_ports.comports():
            tag = f"{p.device} - {p.description}"
            if re.search(r"diag|qualcomm|qc", (p.description or ""), re.I):
                tag += "   <== 疑似 Diag 口"
            out.append(tag)
        return out
    except Exception as e:  # noqa: BLE001
        return [f"<串口枚举失败: {e}>"]


# ============================================================
# DIAG 一键自检：开跑前确认这台机器/这台手机能不能抓 modem log
# ============================================================
def _pc_has_diag_port() -> bool:
    """检测电脑设备管理器里有没有 Qualcomm HS-USB Diagnostics 端口。"""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-PnpDevice -PresentOnly | "
             "Where-Object { $_.Name -match 'diag|qualcomm|QC' } | "
             "Select-Object -First 1 | ForEach-Object { $_.Name }"],
            capture_output=True, text=True, timeout=25,
        )
        return bool(out.stdout.strip())
    except Exception:  # noqa: BLE001
        return False


def diag_selfcheck(serial: str, adb, log: Logger = _noop) -> Dict[str, Any]:
    """一键诊断能否抓取 modem log，返回结构化结果（供 UI 弹窗展示）。

    返回 dict 字段：
        adb_ok        bool   手机 ADB 连通
        usb_config    str    getprop sys.usb.config 原始值
        diag_mdlog    bool   手机带 diag_mdlog 二进制
        diag_port_pc  bool   电脑设备管理器识别到 Qualcomm Diag 端口
        qxdm_backends list   本机可用 QXDM 后端名
        verdict       str    结论文案
        level         str    ok / warn / error
        steps         list   建议步骤
    """
    res: Dict[str, Any] = {
        "adb_ok": False,
        "usb_config": "",
        "diag_mdlog": False,
        "diag_port_pc": False,
        "qxdm_backends": [],
        "verdict": "",
        "level": "warn",
        "steps": [],
    }
    if not adb or not serial:
        res["verdict"] = "未选择设备，无法诊断"
        res["level"] = "error"
        return res

    # 1) ADB 连通
    r = adb.shell(serial, "echo __ok__", timeout=12)
    res["adb_ok"] = "__ok__" in r.out

    # 2) USB 配置是否含 diag
    rc = adb.shell(serial, "getprop sys.usb.config", timeout=12)
    res["usb_config"] = rc.out.strip()

    # 3) 手机是否带 diag_mdlog
    rm = adb.shell(serial,
                   "which diag_mdlog 2>/dev/null || ls /system/bin/diag_mdlog 2>/dev/null",
                   timeout=15)
    res["diag_mdlog"] = "diag_mdlog" in rm.out

    # 4) 电脑侧 Diag 端口（装了 QXDM 驱动的机器才会出现）
    res["diag_port_pc"] = _pc_has_diag_port()

    # 5) QXDM 后端可用性
    try:
        ctrl = QxdmController(QxdmConfig(enabled=True, backend="auto"), serial, log, adb)
        res["qxdm_backends"] = ctrl.detect()
    except Exception:  # noqa: BLE001
        res["qxdm_backends"] = []

    # 6) 综合判定
    if res["diag_mdlog"]:
        res["verdict"] = "✅ 可以抓 modem log（手机端 diag_mdlog，无需安装 QXDM）"
        res["level"] = "ok"
        res["steps"] = [
            "QXDM 抓取勾选「启用」，后端选 auto 或 mdlog。",
            "工具会在测试开始自动 diag_mdlog 开抓，结束自动 pull 回 qmdl。",
            "注意：diag_mdlog 不支持中途切片，每通单独存的是文本诊断 log（CALL_xxx.log / SMS_xxx.log），"
            "而非每通一个 .qmdl；真正每通切片要装 QXDM 走 quts/com 后端。",
        ]
    elif res["diag_port_pc"]:
        if res["qxdm_backends"]:
            names = "、".join(BACKEND_MAP[b].display for b in res["qxdm_backends"])
            res["verdict"] = f"✅ 可以抓 modem log（QXDM 后端：{names}）"
            res["level"] = "ok"
            res["steps"] = [
                "QXDM 抓取勾选「启用」，后端选 auto。",
                "工具会每通电话/短信单独保存一个 .hdf，便于定位到具体那一次。",
            ]
        else:
            res["verdict"] = "⚠️ 电脑已识别到 Diag 端口，但本机未安装/未识别 QXDM，暂用不了 QXDM 后端"
            res["level"] = "warn"
            res["steps"] = [
                "装 QPST + QXDM5（公司内网镜像 / 高通官网），并把 QXDM5\\Support\\python 加进 PATH。",
                "或改用手机端 diag_mdlog（需手机带该二进制且 DIAG 口已开）。",
            ]
    else:
        res["verdict"] = "❌ 目前无法抓 modem log：手机 DIAG 口未打开（或未识别到 Diag 端口）"
        res["level"] = "error"
        steps = []
        if "diag" not in res["usb_config"]:
            steps.append("打开 DIAG 口：工程机拨号盘输入 *#*#13491#*#*（部分机型 *#*#995995#*#*），"
                         "弹窗点「是」让手机重启用 DIAG；或 root 后执行 setprop sys.usb.config diag,adb。")
        steps.append("验证 DIAG 生效：adb shell getprop sys.usb.config 输出应包含 diag。")
        steps.append("打开后，设备管理器应出现「Qualcomm HS-USB Diagnostics」端口。")
        steps.append("若走手机端 diag_mdlog：adb shell which diag_mdlog 确认手机带该二进制（需 eng/userdebug 版）。")
        res["steps"] = steps

    return res
