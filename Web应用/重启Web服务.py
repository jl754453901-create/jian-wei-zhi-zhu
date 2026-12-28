"""重启见微知著 Web 服务：先结束占用端口的旧进程，再前台启动新进程。

用法：
    双击桌面「见微知著 Web服务.bat」
    py Web应用/重启Web服务.py              # 正常重启
    py Web应用/重启Web服务.py --dry-run    # 只报告端口占用，不动任何进程
    py Web应用/重启Web服务.py --kill-only  # 只结束旧进程，不启动新服务

说明：
    只结束确实是 python 的监听进程，端口被别的程序占用时不会误杀，会提示手动确认。
    新服务在当前窗口前台运行，关闭窗口即停止服务（与原启动方式一致）。
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "Web应用" / "启动远程访问.py"
PORT = int(os.getenv("WEB_PORT", "8002"))


def _run(cmd: list[str]) -> str:
    try:
        result = subprocess.run(cmd, capture_output=True, text=True,
                                encoding="gbk", errors="replace", timeout=20)
        return result.stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def listening_pids(port: int) -> set[int]:
    """从 netstat 里取监听该端口的 PID。"""
    pids: set[int] = set()
    for line in _run(["netstat", "-ano"]).splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0].upper() == "TCP" and parts[-2].upper() == "LISTENING":
            if parts[1].rsplit(":", 1)[-1] == str(port) and parts[-1].isdigit():
                pids.add(int(parts[-1]))
    return pids


def is_python(pid: int) -> bool:
    out = _run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"])
    return "python" in out.lower()


def kill_tree(pid: int) -> bool:
    result = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                            capture_output=True, text=True, encoding="gbk", errors="replace")
    return result.returncode == 0


def port_free(port: int, wait: float = 12.0) -> bool:
    deadline = time.time() + wait
    while time.time() < deadline:
        with socket.socket() as sock:
            sock.settimeout(0.4)
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                return True
        time.sleep(0.3)
    return False


def main() -> int:
    dry_run = "--dry-run" in sys.argv
    kill_only = "--kill-only" in sys.argv
    print("=" * 60)
    print(f"  见微知著 Web 服务重启（端口 {PORT}）")
    print("=" * 60)
    if not LAUNCHER.is_file():
        print(f"  找不到启动脚本：{LAUNCHER}")
        return 1

    pids = listening_pids(PORT)
    if not pids:
        print(f"  端口 {PORT} 没有服务在听，直接启动。")
    else:
        for pid in sorted(pids):
            kind = "python" if is_python(pid) else "非 python 进程"
            print(f"  占用端口的进程：PID {pid}（{kind}）")
            if dry_run:
                continue
            if not is_python(pid):
                print(f"  PID {pid} 不是本项目的 python 进程，已跳过，请手动确认后再处理。")
                continue
            print(f"  正在结束 PID {pid} ", end="", flush=True)
            print("已结束" if kill_tree(pid) else "失败（可能已退出或权限不足）")
        if not dry_run and not port_free(PORT):
            print(f"  端口 {PORT} 仍被占用，已中止启动，避免新服务起不来。")
            return 1

    if dry_run or kill_only:
        print("  完成（未启动新服务）。")
        return 0

    print(f"  正在启动：{LAUNCHER.name}")
    print("-" * 60, flush=True)
    return subprocess.call([sys.executable, "-u", str(LAUNCHER)], cwd=str(ROOT))


if __name__ == "__main__":
    sys.exit(main())
