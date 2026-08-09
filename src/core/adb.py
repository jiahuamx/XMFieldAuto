# -*- coding: utf-8 -*-
"""
ADB 封装层
----------
负责：定位 adb.exe、执行命令（不弹黑窗）、设备发现、shell 便捷方法。
所有对外方法均为同步阻塞，由上层放到工作线程里跑。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import List, Optional

# Windows 下隐藏子进程黑窗
if sys.platform.startswith("win"):
    _CREATE_NO_WINDOW = 0x08000000
    _STARTUPINFO = subprocess.STARTUPINFO()
    _STARTUPINFO.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    _STARTUPINFO.wShowWindow = 0
else:  # pragma: no cover
    _CREATE_NO_WINDOW = 0
    _STARTUPINFO = None


def app_dir() -> str:
    """返回程序所在目录（兼容 PyInstaller 打包后的 exe）。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def resource_dir() -> str:
    """返回只读资源目录（PyInstaller onefile 解压到 _MEIPASS）。"""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resources")


class AdbError(RuntimeError):
    pass


@dataclass
class DeviceInfo:
    serial: str
    state: str = "device"
    model: str = ""
    brand: str = ""
    android: str = ""
    sdk: str = ""
    miui: str = ""

    @property
    def display(self) -> str:
        name = self.model or self.serial
        tag = []
        if self.android:
            tag.append(f"Android {self.android}")
        if self.miui:
            tag.append(self.miui)
        suffix = f"  [{' / '.join(tag)}]" if tag else ""
        if self.state != "device":
            suffix += f"  <{self.state}>"
        return f"{name} ({self.serial}){suffix}"


@dataclass
class CmdResult:
    code: int
    out: str
    err: str
    cmd: str = ""

    @property
    def ok(self) -> bool:
        return self.code == 0

    @property
    def text(self) -> str:
        return (self.out or "") + (("\n" + self.err) if self.err else "")


class Adb:
    """adb 可执行体封装。"""

    def __init__(self, adb_path: Optional[str] = None):
        self.adb_path = adb_path or self.locate_adb()

    # ---------- 定位 ----------
    @staticmethod
    def locate_adb() -> str:
        """按优先级寻找 adb：程序目录 > PATH > 常见安装路径。"""
        candidates = [
            os.path.join(app_dir(), "platform-tools", "adb.exe"),
            os.path.join(app_dir(), "adb.exe"),
            os.path.join(resource_dir(), "platform-tools", "adb.exe"),
        ]
        for c in candidates:
            if os.path.isfile(c):
                return c
        which = shutil.which("adb")
        if which:
            return which
        for c in [
            r"C:\platform-tools\adb.exe",
            r"C:\adb\adb.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe"),
            os.path.expandvars(r"%USERPROFILE%\AppData\Local\Android\Sdk\platform-tools\adb.exe"),
            r"C:\Program Files\Xiaomi\MiFlash\Source\ThirdParty\Google\Android\adb.exe",
        ]:
            if os.path.isfile(c):
                return c
        return "adb"  # 兜底，交给系统 PATH，失败时报错提示

    @property
    def available(self) -> bool:
        try:
            r = self.run(["version"], timeout=8)
            return r.ok and "Android Debug Bridge" in r.out
        except Exception:
            return False

    # ---------- 执行 ----------
    def run(self, args: List[str], timeout: int = 30, serial: Optional[str] = None) -> CmdResult:
        cmd = [self.adb_path]
        if serial:
            cmd += ["-s", serial]
        cmd += args
        try:
            p = subprocess.run(
                cmd,
                capture_output=True,
                timeout=timeout,
                creationflags=_CREATE_NO_WINDOW,
                startupinfo=_STARTUPINFO,
            )
            out = p.stdout.decode("utf-8", errors="replace").strip()
            err = p.stderr.decode("utf-8", errors="replace").strip()
            return CmdResult(p.returncode, out, err, " ".join(cmd))
        except FileNotFoundError:
            raise AdbError(f"找不到 adb 可执行文件：{self.adb_path}\n请把 platform-tools 放到程序目录下，或在设置中指定路径。")
        except subprocess.TimeoutExpired:
            return CmdResult(-9, "", f"命令超时({timeout}s)", " ".join(cmd))

    def shell(self, serial: str, cmdline: str, timeout: int = 30) -> CmdResult:
        return self.run(["shell", cmdline], timeout=timeout, serial=serial)

    # ---------- 设备 ----------
    def devices(self, with_props: bool = True) -> List[DeviceInfo]:
        r = self.run(["devices"], timeout=15)
        if not r.ok and not r.out:
            raise AdbError(r.err or "adb devices 执行失败")
        result: List[DeviceInfo] = []
        for line in r.out.splitlines()[1:]:
            line = line.strip()
            if not line or "\t" not in line:
                continue
            serial, state = line.split("\t", 1)
            dev = DeviceInfo(serial=serial.strip(), state=state.strip())
            if with_props and dev.state == "device":
                self._fill_props(dev)
            result.append(dev)
        return result

    def _fill_props(self, dev: DeviceInfo) -> None:
        # 一次 shell 批量取属性，减少往返
        cmd = (
            "getprop ro.product.model;getprop ro.product.brand;"
            "getprop ro.build.version.release;getprop ro.build.version.sdk;"
            "getprop ro.mi.os.version.name;getprop ro.miui.ui.version.name"
        )
        r = self.shell(dev.serial, cmd, timeout=15)
        lines = [x.strip() for x in r.out.splitlines()]
        while len(lines) < 6:
            lines.append("")
        dev.model, dev.brand, dev.android, dev.sdk = lines[0], lines[1], lines[2], lines[3]
        dev.miui = lines[4] or (f"MIUI {lines[5]}" if lines[5] else "")

    def wait_device(self, serial: str, timeout: int = 30) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            r = self.shell(serial, "echo ok", timeout=6)
            if r.ok and "ok" in r.out:
                return True
            time.sleep(1)
        return False

    # ---------- 常用工具 ----------
    def screencap(self, serial: str, local_path: str) -> bool:
        remote = "/sdcard/_xmfa_shot.png"
        self.shell(serial, f"screencap -p {remote}", timeout=25)
        r = self.run(["pull", remote, local_path], serial=serial, timeout=40)
        self.shell(serial, f"rm -f {remote}", timeout=10)
        return r.ok and os.path.isfile(local_path)

    def logcat_dump(self, serial: str, local_path: str, lines: int = 4000) -> bool:
        r = self.shell(serial, f"logcat -d -t {lines}", timeout=60)
        if not r.out:
            return False
        with open(local_path, "w", encoding="utf-8", errors="replace") as f:
            f.write(r.out)
        return True

    def clear_logcat(self, serial: str) -> None:
        self.shell(serial, "logcat -c", timeout=15)

    def unlock_screen(self, serial: str, pin: str = "") -> None:
        """点亮并解锁屏幕（无密码或数字密码）。"""
        r = self.shell(serial, "dumpsys power | grep -E 'mWakefulness='", timeout=10)
        if "Asleep" in r.out or "Dozing" in r.out:
            self.shell(serial, "input keyevent 224", timeout=10)  # WAKEUP
            time.sleep(0.6)
        self.shell(serial, "input keyevent 82", timeout=10)  # MENU/解锁滑动
        time.sleep(0.4)
        if pin:
            self.shell(serial, "input swipe 500 1600 500 600", timeout=10)
            time.sleep(0.5)
            self.shell(serial, f"input text {pin}", timeout=10)
            self.shell(serial, "input keyevent 66", timeout=10)

    def dump_ui(self, serial: str) -> str:
        """返回当前界面的 uiautomator XML 文本（失败返回空串）。"""
        remote = "/sdcard/_xmfa_ui.xml"
        self.shell(serial, f"rm -f {remote}", timeout=10)
        r = self.shell(serial, f"uiautomator dump {remote}", timeout=25)
        if remote not in r.text:
            return ""
        c = self.shell(serial, f"cat {remote}", timeout=25)
        return c.out or ""

    def tap(self, serial: str, x: int, y: int) -> None:
        self.shell(serial, f"input tap {x} {y}", timeout=15)

    def keyevent(self, serial: str, key) -> None:
        self.shell(serial, f"input keyevent {key}", timeout=15)


# ---------- UI XML 解析辅助 ----------
_BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


def find_node_center(xml: str, *, res_id_kw=(), desc_kw=(), text_kw=(), clickable_only=True):
    """
    在 uiautomator dump 的 XML 里按关键字找控件，返回中心点 (x, y)。
    匹配任一关键字命中即可，优先 resource-id，其次 content-desc / text。
    """
    if not xml:
        return None
    node_re = re.compile(r"<node\b[^>]*/?>")
    best = None
    for m in node_re.finditer(xml):
        tag = m.group(0)
        if clickable_only and 'clickable="true"' not in tag:
            continue
        rid = _attr(tag, "resource-id").lower()
        desc = _attr(tag, "content-desc")
        txt = _attr(tag, "text")
        score = 0
        if any(k.lower() in rid for k in res_id_kw if k):
            score = 3
        elif any(k in desc for k in desc_kw if k):
            score = 2
        elif any(k in txt for k in text_kw if k):
            score = 1
        if score == 0:
            continue
        b = _BOUNDS_RE.search(_attr(tag, "bounds"))
        if not b:
            continue
        x1, y1, x2, y2 = map(int, b.groups())
        center = ((x1 + x2) // 2, (y1 + y2) // 2)
        if best is None or score > best[0]:
            best = (score, center)
    return best[1] if best else None


def _attr(tag: str, name: str) -> str:
    m = re.search(rf'{name}="([^"]*)"', tag)
    return m.group(1) if m else ""
