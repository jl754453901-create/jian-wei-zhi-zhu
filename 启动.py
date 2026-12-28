"""见微知著桌面启动入口：输入自然语言问题，生成对应 PDF 研报。"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parent
load_dotenv(PROJECT_ROOT / ".env")

import sys
sys.path.insert(0, str(PROJECT_ROOT))
from 调用逻辑.七层联调 import run
from 报告生成.报告PDF导出器 import export_report_pdf_with_retry


OUTPUT_DIR = PROJECT_ROOT / "生成报告"
JSON_DIR = PROJECT_ROOT / "报告生成"


class AgentWindow:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("见微知著 - 数据分析研报 Agent")
        self.root.geometry("760x500")
        self.root.minsize(620, 420)

        frame = ttk.Frame(root, padding=18)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="见微知著", font=("Microsoft YaHei", 20, "bold")).pack(anchor="w")
        ttk.Label(frame, text="输入你的研究问题，程序将自动分析并生成 PDF 研报", font=("Microsoft YaHei", 10)).pack(anchor="w", pady=(4, 12))

        self.question = tk.Text(frame, height=7, wrap="word", font=("Microsoft YaHei", 12))
        self.question.pack(fill="x", expand=False)
        self.question.insert("1.0", "例如：哪家公司2025年收入增长最快？这种增长差异可能反映哪些经营机制？")

        controls = ttk.Frame(frame)
        controls.pack(fill="x", pady=12)
        self.generate_button = ttk.Button(controls, text="生成研报 PDF", command=self.start_generation)
        self.generate_button.pack(side="left")
        self.open_button = ttk.Button(controls, text="打开最近报告", command=self.open_latest, state="disabled")
        self.open_button.pack(side="left", padx=(8, 0))

        self.status = tk.StringVar(value="等待输入")
        ttk.Label(frame, textvariable=self.status, foreground="#24527A", wraplength=700).pack(anchor="w", pady=(4, 8))
        self.progress = ttk.Progressbar(frame, mode="indeterminate")
        self.progress.pack(fill="x")
        self.latest_pdf: Path | None = None
        self.started_at: float | None = None
        self.pending_export: tuple[dict, Path, Path, str] | None = None

    def start_generation(self) -> None:
        question = self.question.get("1.0", "end").strip()
        if not question or question.startswith("例如：") and len(question) < 25:
            messagebox.showwarning("需要输入", "请先输入你的研究问题。")
            return
        self.generate_button.configure(state="disabled")
        self.generate_button.configure(text="生成研报 PDF")
        self.open_button.configure(state="disabled")
        self.status.set("正在运行七层 Agent，请稍候……")
        self.progress.start(12)
        self.started_at = time.monotonic()
        self._refresh_elapsed()
        if self.pending_export and question == self.pending_export[3]:
            threading.Thread(target=self._export_pending, daemon=True).start()
            return
        self.pending_export = None
        threading.Thread(target=self._generate, args=(question,), daemon=True).start()

    def _generate(self, question: str) -> None:
        try:
            # 路由和规划默认使用本地规则；报告服务遇到暂时性故障时有限重试。
            # 如需让意图识别和规划也调用模型，可在启动前设置 STARTUP_USE_LLM_ROUTER=true。
            os.environ["AGENT_USE_LLM"] = "true"
            os.environ["AGENT_USE_LLM_PLANNER"] = "false"
            os.environ["LLM_TIMEOUT"] = os.getenv("LLM_TIMEOUT", "1800")
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            pdf_path = OUTPUT_DIR / f"见微知著_研报_{stamp}.pdf"
            json_path = JSON_DIR / f"七层联调_{stamp}.json"
            result = run(question, generate=True, progress_callback=self._progress)
            if "第7层报告" not in result:
                if result.get("状态") in {"需要澄清", "需要补充数据"}:
                    self.root.after(0, self._needs_input, result.get("说明", "请补充研究问题"))
                    return
                raise RuntimeError(result.get("说明") or result.get("状态", "报告生成失败"))
            json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            self.pending_export = (result, pdf_path, json_path, question)
            self._export_pending()
        except Exception as exc:
            self.root.after(0, self._failed, str(exc))

    def _export_pending(self) -> None:
        assert self.pending_export is not None
        result, pdf_path, json_path, _ = self.pending_export
        try:
            export_report_pdf_with_retry(result["第7层报告"]["正文"], pdf_path,
                                         on_retry=lambda attempt, total: self._progress(98, "正在重试 PDF 导出", f"第 {attempt} 次尝试（共 {total} 次）"))
            result["第7层报告"]["PDF路径"] = str(pdf_path)
            json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            self.pending_export = None
            self.root.after(0, self._done, pdf_path, json_path)
        except Exception as exc:
            self.root.after(0, self._failed, f"{exc}\n报告正文已保存，可点击按钮重试导出。")

    def _done(self, pdf_path: Path, json_path: Path) -> None:
        self.progress.stop()
        self.started_at = None
        self.generate_button.configure(state="normal")
        self.open_button.configure(state="normal")
        self.latest_pdf = pdf_path
        self.status.set(f"生成完成：{pdf_path}\n原始 JSON：{json_path}")
        messagebox.showinfo("生成完成", f"研报 PDF 已生成：\n{pdf_path}")

    def _failed(self, error: str) -> None:
        self.progress.stop()
        self.started_at = None
        self.generate_button.configure(state="normal")
        if self.pending_export:
            self.generate_button.configure(text="重试导出 PDF")
        self.status.set(f"生成失败：{error}")
        messagebox.showerror("生成失败", error)

    def _needs_input(self, detail: str) -> None:
        self.progress.stop()
        self.started_at = None
        self.generate_button.configure(state="normal", text="补充后重新生成")
        self.status.set(f"需要补充信息：{detail}")
        messagebox.showinfo("需要补充信息", f"{detail}\n\n请修改问题后重新生成。")
        self.question.focus_set()

    def _progress(self, percent: int, stage: str, detail: str) -> None:
        self.root.after(0, self.status.set, f"{stage}：{detail}")

    def open_latest(self) -> None:
        if self.latest_pdf and self.latest_pdf.exists():
            os.startfile(self.latest_pdf)

    def _refresh_elapsed(self) -> None:
        if self.started_at is None:
            return
        self.root.after(1000, self._refresh_elapsed)


def main() -> None:
    root = tk.Tk()
    try:
        root.iconname("见微知著")
    except Exception:
        pass
    AgentWindow(root)
    root.mainloop()


if __name__ == "__main__":
    main()
