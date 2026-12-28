# -*- coding: utf-8 -*-
"""双击启动 Neo4j 本地查询工具（无控制台窗口）。直连本机 7687 上的 neo4j 库。"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
env = ROOT / ".env"
for line in env.read_text(encoding="utf-8").splitlines():
    if "=" in line and not line.strip().startswith("#"):
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())

sys.path.insert(0, str(Path(__file__).resolve().parent))
from neo4j_本地查询工具 import App  # noqa: E402

import tkinter as tk  # noqa: E402

root = tk.Tk()
App(root)
root.mainloop()
