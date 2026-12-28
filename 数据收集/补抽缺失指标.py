"""补抽：词典遗漏的指标，从普查数据（已抽好的全部数字格）里补，不重新解析 PDF。

数值仍来自 PDF 原件与同一坐标，只是换了一趟匹配；年份只接受表头明确给出的，不做推断。

用法：py 数据收集/补抽缺失指标.py
"""
from __future__ import annotations

import csv
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CENSUS = ROOT / "数据收集" / "数据名普查" / "逐年"
POINTS = ROOT / "数据收集" / "数据点" / "数据点.csv"
MONEY = {"元": 1, "千元": 1_000, "万元": 10_000, "百万元": 1_000_000, "亿元": 100_000_000}
YEARS = {"2021", "2022", "2023", "2024", "2025"}

TARGETS = {
    "归属于母公司所有者权益合计": ("归属于母公司所有者权益合计", "归属于母公司股东权益合计",
                                    "归属于上市公司股东的所有者权益", "归属于上市公司股东的净资产",
                                    "归属于母公司所有者权益（或股东权益）合计"),
    "基本每股收益": ("基本每股收益",),
}
PREFIX = re.compile(r"^(?:[一二三四五六七八九十]+[、.]|\d+[、.]|[（(]\d+[）)]|[（(][一二三四五六七八九十]+[）)])\s*")
UNIT_PAREN = re.compile(r"[（(]\s*(?:人民币)?(?:千元|万元|百万元|亿元|元[/／]股|元|%)\s*[）)]")
REF_TAIL = re.compile(r"[一二三四五六七八九十]+[、.．]\s*\d+(?:[、.]\d+)*$|注\s*\d+$")
QUARTER = re.compile(r"季度|半年")


def normalize(text: str) -> str:
    value = PREFIX.sub("", str(text or ""))
    value = re.sub(r"^(其中|减|加)[:：]", "", value)
    value = REF_TAIL.sub("", value)
    value = UNIT_PAREN.sub("", value)
    return value.replace("：", "").replace(":", "").strip()


def main() -> int:
    aim = {alias: name for name, aliases in TARGETS.items() for alias in aliases}
    found: dict[tuple, dict] = {}
    for path in sorted(CENSUS.glob("*.csv")):
        with path.open(encoding="utf-8-sig") as handle:
            for row in csv.DictReader(handle):
                year = row["数据年份"]
                if year not in YEARS:
                    continue
                if QUARTER.search((row["表格标题"] or "") + (row["列项目"] or "")):
                    continue
                metric = aim.get(normalize(row["行项目"]))
                if not metric:
                    continue
                code = row["证券代码"]
                scope = "母公司" if re.search(r"母公司", row["表格标题"] or "") else "合并"
                key = (code, metric, year, "全公司", scope)
                title = row["表格标题"] or ""
                # 主要会计数据优先，其次页码靠前
                rank = (0 if re.search(r"主要会计数据|主要财务指标", title) else 1,
                        int(row["PDF页序"] or 9999))
                if key in found and found[key]["rank"] <= rank:
                    continue
                found[key] = {
                    "rank": rank, "证券代码": code, "公司名": row["公司名"], "标准指标": metric,
                    "年份": year, "维度": "全公司", "口径": scope, "数值": row["数值"],
                    "单位": row["单位"], "原行项目": row["行项目"], "原列项目": row["列项目"],
                    "表格标题": title[:80], "调整状态": "", "年份依据": "表头年份",
                    "PDF页序": row["PDF页序"], "单元格坐标": row["单元格坐标"],
                    "来源文件": next((str(p) for p in (ROOT / "公司年报").rglob(f"{code}_*.pdf")
                                      if year in p.name), ""),
                }

    rows = list(found.values())
    print(f"补抽 {len(rows)} 条")
    by_metric = defaultdict(int)
    for row in rows:
        by_metric[row["标准指标"]] += 1
    for name, count in by_metric.items():
        print(f"  {name}: {count} 条")

    if not rows:
        print("没有可补的数据")
        return 0

    with POINTS.open(encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        fields = reader.fieldnames
        existing = list(reader)
    have = {(r["证券代码"], r["标准指标"], r["年份"], r["维度"], r["口径"]) for r in existing}
    added = [r for r in rows if (r["证券代码"], r["标准指标"], r["年份"], r["维度"], r["口径"]) not in have]
    for row in added:
        row.pop("rank", None)
    with POINTS.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(existing + added)
    print(f"写入 {len(added)} 条（跳过已有 {len(rows) - len(added)} 条），数据点总数 {len(existing) + len(added):,}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
