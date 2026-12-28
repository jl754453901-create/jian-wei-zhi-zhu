"""年报数据体检：用普查数据对 156 份做一致性诊断，不重新解析 PDF。

检查六项：
1. 每份年报的数字格数与年份/单位覆盖
2. 100 词典命中率（按公司分布）
3. 行项目自带单位括号（如"营业收入（千元）"）的匹配情况
4. 表名是否抓到页眉/单位声明
5. 未命中的高频行项目（用于补词典）
6. 口径可疑：列名点名法人主体

用法：py 数据校验/年报数据体检.py
"""
from __future__ import annotations

import csv
import glob
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CENSUS = ROOT / "数据收集" / "数据名普查" / "逐年"
DICT = ROOT / "数据收集" / "数据名普查" / "指标词典_100.json"
OUT = ROOT / "数据校验" / "对账输出"

PREFIX = re.compile(r"^(?:[一二三四五六七八九十]+[、.]|\d+[、.]|[（(]\d+[）)]|[（(][一二三四五六七八九十]+[）)])\s*")
NOTE = re.compile(r"[（(][^）)]*(?:号填列|以\"|以“|亏损|损失)[^）)]*[）)]")
UNIT_PAREN = re.compile(r"[（(]\s*(?:人民币)?(?:千元|万元|百万元|亿元|元/股|元|%)\s*[）)]")
REF_TAIL = re.compile(r"[一二三四五六七八九十]+[、.．]\s*\d+(?:[、.]\d+)*$|注\s*\d+$")
BAD_TITLE = re.compile(r"^\s*$|单位\s*[:：]|年度报告(全文)?$|有限公司|^\d+$|是否|适用")
ENTITY = re.compile(r"有限公司|股份有限|分公司|子公司")


def normalize(text: str) -> str:
    value = NOTE.sub("", PREFIX.sub("", str(text or "")))
    value = re.sub(r"^(其中|减|加)[:：]", "", value)
    value = REF_TAIL.sub("", value)
    value = UNIT_PAREN.sub("", value)
    return value.replace("：", "").replace(":", "").strip()


def main() -> int:
    meta = json.loads(DICT.read_text(encoding="utf-8"))
    alias = {}
    for name, info in meta.items():
        for item in info.get("别名", [name]):
            alias[re.sub(r"\s+", "", item)] = name

    per_report = []
    unmatched = Counter()
    unit_paren_miss = 0
    unit_paren_hit = 0
    entity_hit = 0
    total_cells = 0

    for path in sorted(CENSUS.glob("*.csv")):
        cells = year_ok = has_unit = matched = bad_title = 0
        with path.open(encoding="utf-8-sig") as handle:
            for row in csv.DictReader(handle):
                cells += 1
                total_cells += 1
                if row["数据年份"] in {"2021", "2022", "2023", "2024", "2025"}:
                    year_ok += 1
                if row["单位"]:
                    has_unit += 1
                key = normalize(row["行项目"])
                hit = key in alias
                if hit:
                    matched += 1
                    if UNIT_PAREN.search(row["行项目"]):
                        unit_paren_hit += 1
                else:
                    if UNIT_PAREN.search(row["行项目"]):
                        unit_paren_miss += 1
                    unmatched[normalize(row["行项目"])] += 1
                if BAD_TITLE.search(row["表格标题"] or ""):
                    bad_title += 1
                if ENTITY.search(row["列项目"] or ""):
                    entity_hit += 1
        per_report.append({"文件": path.stem, "数字格": cells, "有年份": year_ok, "有单位": has_unit,
                           "命中词典": matched, "命中率": round(matched / cells, 3) if cells else 0,
                           "表名可疑": bad_title})

    per_report.sort(key=lambda r: r["命中率"])
    rates = sorted(r["命中率"] for r in per_report)
    print(f"【总览】156 份，{total_cells:,} 个数字格")
    print(f"  命中率：最低 {rates[0]:.1%} / 中位 {rates[len(rates)//2]:.1%} / 最高 {rates[-1]:.1%}")
    print(f"  行项目自带单位括号：命中 {unit_paren_hit:,} 格，未命中 {unit_paren_miss:,} 格")
    print(f"  列名点名法人主体（子公司列）：{entity_hit:,} 格")

    print("\n【命中率最低 10 份】")
    print(f"  {'文件':<34}{'数字格':>7}{'命中':>7}{'命中率':>8}{'表名可疑':>9}")
    for row in per_report[:10]:
        print(f"  {row['文件'][:32]:<34}{row['数字格']:>7}{row['命中词典']:>7}{row['命中率']:>8.1%}{row['表名可疑']:>9}")

    print("\n【未命中高频行项目 Top 20】")
    for name, count in unmatched.most_common(20):
        print(f"  {count:>5}  {name[:34]}")

    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "年报体检_逐份.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(per_report[0].keys()))
        writer.writeheader()
        writer.writerows(per_report)
    print(f"\n逐份明细已写 {OUT / '年报体检_逐份.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
