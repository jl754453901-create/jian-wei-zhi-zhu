"""补抽利润表行项目：针对合并利润表「多行合并单元格」导致的行项目丢失。

原理：table.extract() 会把多行文本并成一格，但页面文本层仍按视觉行分开。
      按行取 y 坐标，同行右侧的数字即该行数值。

当前用于：格力电器 营业成本（5 年全缺）

用法：py 数据收集/补抽利润表行项目.py
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
POINTS = ROOT / "数据收集" / "数据点" / "数据点.csv"
SUPPLEMENT = ROOT / "数据收集" / "完整年报补件"
PDF_ROOT = ROOT / "公司年报"
NUM = re.compile(r"^-?[\d,]+(\.\d+)?$")
TARGETS = {"营业成本": ("营业成本",)}   # 标签 -> 可接受写法（含"其中："前缀已归一）

FIELDS = ["证券代码", "公司名", "标准指标", "年份", "维度", "口径", "数值", "单位",
          "原行项目", "原列项目", "表格标题", "调整状态", "年份依据", "PDF页序",
          "单元格坐标", "来源文件"]


def pick_pdf(code: str, year: int) -> Path | None:
    name = f"{code}_"
    candidates = [p for p in SUPPLEMENT.glob(f"{name}*{year}年*.pdf")]
    if candidates:
        return candidates[0]
    hits = [p for p in PDF_ROOT.rglob(f"{name}*{year}年*.pdf")]
    return hits[0] if hits else None


def read_row(page, label: str) -> tuple[list[str], list[str]]:
    """返回 (数值列表, 坐标列表)，按 x 从左到右。"""
    lines = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"]).strip()
            if text:
                lines.append((line["bbox"][1], line["bbox"][3], line["bbox"][0], text, line["bbox"]))
    for y0, y1, x0, text, bbox in lines:
        if label not in text.replace(" ", "") or "其中" in text and label == text:
            continue
        if label not in text.replace(" ", ""):
            continue
        center = (y0 + y1) / 2
        nums = sorted([(l[2], l[3], l[4]) for l in lines
                       if NUM.match(l[3].replace(",", "")) and abs((l[0] + l[1]) / 2 - center) <= 5
                       and l[2] > x0])
        if nums:
            return [n[1] for n in nums], [f"[{n[2][0]:.2f}, {n[2][1]:.2f}, {n[2][2]:.2f}, {n[2][3]:.2f}]" for n in nums]
    return [], []


def main() -> int:
    with POINTS.open(encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        fields = reader.fieldnames or FIELDS
        points = list(reader)
    have = {(r["证券代码"], r["标准指标"], r["年份"], r["口径"]) for r in points}

    added = []
    for code, company in [("000651", "格力电器")]:
        for year in range(2021, 2026):
            pdf = pick_pdf(code, year)
            if not pdf:
                print(f"{company} {year}: 无 PDF")
                continue
            doc = pymupdf.open(pdf)
            try:
                page_no = next((i for i, p in enumerate(doc)
                                if "合并利润表" in p.get_text("text") and "营业成本" in p.get_text("text")), None)
                if page_no is None:
                    print(f"{company} {year}: 未找到合并利润表")
                    continue
                page = doc[page_no]
                values, coords = read_row(page, "营业成本")
                if not values:
                    print(f"{company} {year}: 未读到营业成本")
                    continue
                for offset, value in enumerate(values[:2]):
                    data_year = year - offset
                    key = (code, "营业成本", str(data_year), "合并")
                    if key in have:
                        continue
                    added.append({
                        "证券代码": code, "公司名": company, "标准指标": "营业成本",
                        "年份": str(data_year), "维度": "全公司", "口径": "合并",
                        "数值": value.replace(",", ""), "单位": "元",
                        "原行项目": "其中：营业成本", "原列项目": f"{data_year}年度",
                        "表格标题": "合并利润表", "调整状态": "", "年份依据": "表头年份",
                        "PDF页序": str(page_no + 1),
                        "单元格坐标": coords[offset] if offset < len(coords) else "",
                        "来源文件": str(pdf),
                    })
                    print(f"{company} {data_year}: 营业成本 {value}")
            finally:
                doc.close()

    if not added:
        print("没有新增")
        return 0
    with POINTS.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(points + added)
    print(f"新增 {len(added)} 条，数据点 {len(points)} → {len(points) + len(added)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
