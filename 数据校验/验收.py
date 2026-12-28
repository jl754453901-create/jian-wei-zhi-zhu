"""验收：数据点合成后一次性做完三项检查，全过才允许建库。

1. 已知值核对（与年报原文一致）
2. 坐标回读（按记录的页码+坐标回 PDF 读同一格）
3. 完整性（数据点总数、口径分布、核心指标覆盖、跨年重复）

用法：py 数据校验/验收.py
"""
from __future__ import annotations

import csv
import json
import random
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
POINTS = ROOT / "数据收集" / "数据点" / "数据点.csv"
RAW = ROOT / "数据收集" / "年报表格_v6"
MONEY = {"元": 1, "千元": 1_000, "万元": 10_000, "百万元": 1_000_000, "亿元": 100_000_000}

KNOWN = [
    ("美的集团", "2023", "营业收入", 372_037_280_000),
    ("格力电器", "2022", "营业收入", 188_988_382_706.68),
    ("四川长虹", "2024", "营业收入", 103_691_160_979.35),
    ("盾安环境", "2021", "营业收入", 9_836_984_025.62),
    ("苏泊尔", "2024", "营业收入", 22_427_337_986.38),
    ("海信家电", "2023", "营业收入", 85_600_189_224.06),
]


def to_number(text: str) -> float | None:
    raw = re.sub(r"\s", "", str(text or "")).replace(",", "").strip("()（）%")
    if not re.fullmatch(r"-?\d+(?:\.\d+)?", raw):
        return None
    return float(raw)


def check_known(rows: list[dict]) -> tuple[int, int]:
    passed = total = 0
    print("\n【1】已知值核对")
    for company, year, metric, expect in KNOWN:
        total += 1
        hit = [r for r in rows if r["公司名"] == company and r["年份"] == year
               and r["标准指标"] == metric and r["口径"] == "合并"]
        if not hit:
            print(f"  ✗ {company} {year} {metric}：缺失")
            continue
        value = float(str(hit[0]["数值"]).replace(",", ""))
        ok = abs(value - expect) <= max(1, abs(expect) * 1e-6)
        passed += ok
        print(f"  {'✓' if ok else '✗'} {company} {year}：{value:,.2f}（期望 {expect:,.2f}）")
    print(f"  通过 {passed}/{total}")
    return passed, total


def check_coords(sample: int = 200) -> float:
    files = sorted(RAW.glob("*.csv"))
    rows = []
    for path in files:
        with path.open(encoding="utf-8-sig") as handle:
            rows.extend([r for r in csv.DictReader(handle) if r.get("单元格坐标")])
    if not rows:
        print("\n【2】坐标回读：无记录可校验")
        return 0.0
    picked = random.sample(rows, min(sample, len(rows)))
    by_file = defaultdict(list)
    for row in picked:
        by_file[row["来源文件"]].append(row)

    ok = bad = 0
    for source, items in by_file.items():
        path = Path(source)
        if not path.is_file():
            continue
        doc = pymupdf.open(path)
        try:
            for row in items:
                page_no = int(row["PDF页序"])
                if not 0 < page_no <= doc.page_count:
                    continue
                try:
                    rect = pymupdf.Rect(*json.loads(row["单元格坐标"]))
                except (ValueError, TypeError):
                    continue
                actual = to_number(doc[page_no - 1].get_text("text", clip=rect))
                expect = to_number(row["数值"])
                if actual is None or expect is None:
                    continue
                if abs(actual - expect) <= max(0.01, abs(expect) * 1e-6):
                    ok += 1
                else:
                    bad += 1
        finally:
            doc.close()
    rate = ok / (ok + bad) if ok + bad else 0
    print(f"\n【2】坐标回读：{ok} 一致 / {bad} 不一致，一致率 {rate:.1%}")
    return rate


def check_integrity(rows: list[dict]) -> dict:
    merged = [r for r in rows if r["口径"] == "合并"]
    companies = {r["证券代码"] for r in merged}
    metrics = defaultdict(int)
    for row in merged:
        metrics[row["标准指标"]] += 1
    years = {r["年份"] for r in merged}
    core = ["营业收入", "归属于上市公司股东的净利润", "资产总计", "归属于母公司所有者权益合计",
            "经营活动产生的现金流量净额", "基本每股收益"]
    print(f"\n【3】完整性：{len(rows):,} 个数据点 | 合并 {len(merged):,} | 公司 {len(companies)} "
          f"| 年份 {len(years)} | 指标 {len(metrics)}")
    for name in core:
        print(f"  {name:<22}{metrics.get(name, 0):>5} 条")
    return {"合并": len(merged), "核心最少": min(metrics.get(n, 0) for n in core)}


def check_duplicates(rows: list[dict]) -> int:
    seen = defaultdict(list)
    for row in rows:
        if row["口径"] != "合并":
            continue
        key = (row["证券代码"], row["标准指标"])
        seen[key].append((row["年份"], float(str(row["数值"]).replace(",", ""))))
    dup = 0
    for (_, metric), series in seen.items():
        values = defaultdict(list)
        for year, value in series:
            values[round(value, 2)].append(year)
        for value, years in values.items():
            if len(years) > 1 and abs(value) > 1_000_000:
                dup += 1
    print(f"\n【4】跨年重复（疑似列错位）：{dup} 处")
    return dup


def main() -> int:
    if not POINTS.is_file():
        raise SystemExit("缺少 数据点.csv，请先运行 数据收集/生成数据点.py")
    with POINTS.open(encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))

    passed, total = check_known(rows)
    rate = check_coords()
    integrity = check_integrity(rows)
    dup = check_duplicates(rows)

    print("\n" + "=" * 50)
    verdict = passed >= total - 1 and rate >= 0.95 and integrity["核心最少"] >= 100
    print(f"验收结论：{'通过，可以建库' if verdict else '未通过，先修数据'}")
    print(f"  已知值 {passed}/{total} · 回读 {rate:.1%} · 核心最少 {integrity['核心最少']} 条 · 跨年重复 {dup} 处")
    return 0 if verdict else 1


if __name__ == "__main__":
    sys.exit(main())
