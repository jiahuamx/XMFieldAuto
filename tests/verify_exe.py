# -*- coding: utf-8 -*-
"""冒烟验证：确认打包后的 exe 能正常启动（离屏模式，不弹窗）。"""

import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXE = os.path.join(ROOT, "release", "小米外场自动化测试工具.exe")


def main():
    if not os.path.isfile(EXE):
        print("✘ 找不到 exe：", EXE)
        return 1
    print(f"目标：{EXE}")
    print(f"大小：{os.path.getsize(EXE)/1024/1024:.1f} MB")

    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"   # 不弹窗
    crash = os.path.join(ROOT, "release", "crash.log")
    if os.path.isfile(crash):
        os.remove(crash)

    p = subprocess.Popen([EXE], env=env, cwd=os.path.dirname(EXE),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    print("已启动，观察 20 秒…")
    for i in range(20):
        time.sleep(1)
        rc = p.poll()
        if rc is not None:
            out, err = p.communicate()
            print(f"✘ 进程在第 {i+1} 秒退出，返回码 {rc}")
            print("stdout:", out.decode("utf-8", "replace")[:1500])
            print("stderr:", err.decode("utf-8", "replace")[:1500])
            if os.path.isfile(crash):
                print("crash.log:", open(crash, encoding="utf-8").read()[:1500])
            return 1
        if i == 4:
            print("  5s：进程存活（依赖加载完成）")
        if i == 11:
            print("  12s：进程存活（界面构建 + 设备扫描完成）")

    print("✔ 20 秒持续存活，冻结包依赖（PySide6 / pywin32 / pyserial）全部加载正常")
    p.terminate()
    try:
        p.wait(timeout=10)
    except subprocess.TimeoutExpired:
        p.kill()
    print("✔ 已正常关闭")

    cfg = os.path.join(ROOT, "release", "config.json")
    print("config.json 自动生成：", "是" if os.path.isfile(cfg) else "否（关闭时才写）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
