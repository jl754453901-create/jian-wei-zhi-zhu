"""启动见微知著 Web 服务并允许其他电脑访问（绑定 0.0.0.0）。

用法：
    py Web应用/启动远程访问.py            # 默认 8002 端口
    set WEB_PORT=8010 && py ...           # 换端口

启动后控制台会打印本机局域网地址，同一网络的电脑用浏览器打开即可。
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
from pathlib import Path

import uvicorn

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
from Web应用.main import app  # noqa: E402

HOST = os.getenv("WEB_HOST", "0.0.0.0")
PORT = int(os.getenv("WEB_PORT", "8002"))
RULE_NAME = f"JianWeiZhiZhu Web {PORT}"


def lan_ips() -> list[str]:
    """取本机所有非回环 IPv4，用于打印可访问地址。"""
    ips: set[str] = set()
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("8.8.8.8", 80))
        ips.add(probe.getsockname()[0])
        probe.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and not ip.startswith("169.254."):
                ips.add(ip)
    except OSError:
        pass
    return sorted(ips)


def open_firewall() -> str:
    """尝试放行端口；需要管理员权限，失败不阻断启动。"""
    cmd = ["netsh", "advfirewall", "firewall", "add", "rule",
           f"name={RULE_NAME}", "dir=in", "action=allow",
           "protocol=TCP", f"localport={PORT}"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True,
                                encoding="gbk", errors="replace", timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"未能执行防火墙命令（{exc}），如无法访问请手动放行 TCP {PORT}"
    if result.returncode == 0:
        return f"防火墙已放行 TCP {PORT}（规则名：{RULE_NAME}）"
    hint = (result.stderr or result.stdout or "").strip().splitlines()
    detail = hint[-1][:80] if hint else "需要管理员权限"
    return (f"防火墙未自动放行（{detail}）。\n"
            f"    请用管理员身份打开 PowerShell，执行：\n"
            f"    netsh advfirewall firewall add rule name=\"{RULE_NAME}\" dir=in action=allow protocol=TCP localport={PORT}")


def banner() -> None:
    ips = lan_ips()
    print("=" * 62, flush=True)
    print("  见微知著 · 远程访问模式")
    print("=" * 62, flush=True)
    print(f"  监听：{HOST}:{PORT}（本机所有网卡）", flush=True)
    print(f"  本机访问：http://127.0.0.1:{PORT}", flush=True)
    if ips:
        print("  其他电脑访问（需在同一局域网）：")
        for ip in ips:
            print(f"    http://{ip}:{PORT}", flush=True)
    else:
        print("  未检测到局域网 IPv4 地址，请确认已连网")
    print()
    print(f"  {open_firewall()}", flush=True)
    print()
    print("  跨网络（不在同一 WiFi）请用 Tailscale 或内网穿透，见 README 说明。")
    print("  按 Ctrl+C 停止服务。")
    print("=" * 62, flush=True)


if __name__ == "__main__":
    banner()
    uvicorn.run(app, host=HOST, port=PORT, reload=False, log_level="info")
