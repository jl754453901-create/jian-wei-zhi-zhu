"""坐标回读校验：按抽取记录回到 PDF 原位，逐格比对。

比"数值看着合理"硬得多——它验证的是「这条记录指向的 PDF 单元格里，确实写着这个数」。
抽样默认 300 条，可指定 --all。

用法：
    py 数据校验/坐标回读校验.py --sample 300
    py 数据校验/坐标回读校验.py --dir 数据收集/年报表格_v6
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import re
from collections import defaultdict
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "数据校验" / "对账输出"


def number(text: str) -> float | None:
    raw = re.sub(r"\s", "", str(text or "")).replace(",", "")
    raw = raw.strip("()（）%")
    if not raw or not re.fullmatch(r"-?\d+(?:\.\d+)?", raw):
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", default="数据收集/年报表格_v6")
    parser.add_argument("--sample", type=int, default=300)
    args = parser.parse_args()

    files = sorted((ROOT / args.dir).glob("*.csv"))
    if not files:
        raise SystemExit(f"{args.dir} 下没有 CSV")

    rows = []
    for path in files:
        with path.open(encoding="utf-8-sig") as handle:
            for row in csv.DictReader(handle):
                if row.get("单元格坐标"):
                    rows.append(row)
    print(f"可校验记录 {len(rows):,} 条，来自 {len(files)} 份年报")
    sample = random.sample(rows, min(args.sample, len(rows)))

    by_file = defaultdict(list)
    for row in sample:
        by_file[row["来源文件"]].append(row)

    ok = bad = missing = 0
    failures = []
    for source, items in by_file.items():
        path = Path(source)
        if not path.is_file():
            missing += len(items)
            continue
        doc = pymupdf.open(path)
        try:
            for row in items:
                page_no = int(row["PDF页序"])
                if not 0 < page_no <= doc.page_count:
                    missing += 1
                    continue
                page = doc[page_no - 1]
                try:
                    rect = pymupdf.Rect(*json.loads(row["单元格坐标"]))
                except (ValueError, TypeError):
                    missing += 1
                    continue
                text = page.get_text("text", clip=rect)
                actual = number(text)
                expect = number(row["数值"])
                if actual is None or expect is None:
                    missing += 1
                    continue
                if abs(actual - expect) <= max(0.01, abs(expect) * 1e-6):
                    ok += 1
                else:
                    bad += 1
                    failures.append({"文件": path.name, "页": page_no, "指标": row["标准指标"],
                                     "记录值": row["数值"], "回读值": text.strip()[:24],
                                     "坐标": row["单元格坐标"]})
        finally:
            doc.close()

    total = ok + bad
    rate = ok / total if total else 0
    print(f"校验 {len(sample)} 条：一致 {ok}，不一致 {bad}，无法回读 {missing}")
    print(f"回读一致率：{rate:.1%}")
    if failures:
        print("\n不一致样例（前 10 条）：")
        for item in failures[:10]:
            print(f"  {item['文件'][:26]} 第{item['页']}页 {item['指标']} "
                  f"记录 {item['记录值']} / 回读 {item['回读值']}")

    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "坐标回读校验.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["文件", "页", "指标", "记录值", "回读值", "坐标"])
        writer.writeheader()
        writer.writerows(failures)
    print(f"\n不一致明细已写 {OUT / '坐标回读校验.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
