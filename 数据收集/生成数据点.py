"""把抽取结果合成数据点：五段数据名去重，调整前只留调整后。

数据名 = 公司 ｜ 标准指标 ｜ 年份 ｜ 维度 ｜ 口径
规则：
1. 同一数据名若存在「调整后」，丢弃「调整前」
2. 同级多条取页码最小；若同级数值不同 → 写冲突清单，不静默选
3. 金额统一换算为元

用法：
    py 数据收集/生成数据点.py --report    # 只看统计
    py 数据收集/生成数据点.py             # 输出 CSV
"""
from __future__ import annotations

import argparse
import csv
import re
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "数据收集" / "年报表格_v6"
OUT = ROOT / "数据收集" / "数据点"
MONEY = {"元": 1, "千元": 1_000, "万元": 10_000, "百万元": 1_000_000, "亿元": 100_000_000}
PRIMARY = re.compile(r"主要会计数据|主要财务指标")
STATEMENT = re.compile(r"合并资产负债表|合并利润表|合并现金流量表|营业收入构成")


QUARTER = re.compile(r"季度|半年|上半年|下半年")


def kind_of(metric: str) -> str:
    if "每股收益" in metric:
        return "每股"
    if metric.endswith(("率", "比率", "占比", "同比增长率")):
        return "比率"
    return "金额"


def sane(row: dict) -> bool:
    """按指标类型做量级与单位体检，挡掉增长列、占比列冒充金额。"""
    unit = row.get("单位") or ""
    try:
        value = float((row.get("数值") or "").replace(",", ""))
    except ValueError:
        return False
    kind = kind_of(row["标准指标"])
    if kind == "金额":
        if unit == "%":
            return False
        if unit in MONEY:
            value *= MONEY[unit]
        return abs(value) >= 100_000
    if kind == "每股":
        return unit != "%" and 0 < abs(value) < 2_000
    return 0 <= value <= 1_000


def is_quarter(row: dict) -> bool:
    return bool(QUARTER.search((row.get("表格标题") or "") + (row.get("原列项目") or "")))


def priority(title: str) -> int:
    if PRIMARY.search(title or ""):
        return 0
    if STATEMENT.search(title or ""):
        return 1
    return 2


def load() -> list[dict]:
    rows = []
    for path in sorted(SOURCE.glob("*.csv")):
        with path.open(encoding="utf-8-sig") as handle:
            rows.extend(csv.DictReader(handle))
    return rows


def to_yuan(value: str, unit: str) -> float | None:
    try:
        number = float(value.replace(",", ""))
    except ValueError:
        return None
    if unit in MONEY:
        return number * MONEY[unit]
    return number


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()

    rows = load()
    print(f"原始记录 {len(rows):,} 条")
    before = len(rows)
    rows = [row for row in rows if not is_quarter(row)]
    print(f"剔除季度/半年表 {before - len(rows):,} 条（季度值不能当年度值）")
    before = len(rows)
    rows = [row for row in rows if sane(row)]
    print(f"剔除单位/量级异常 {before - len(rows):,} 条（增长率列冒充金额等）")

    # 1) 调整前：同组存在调整后就丢
    adjusted = {(r["证券代码"], r["标准指标"], r["年份"], r["维度"], r["口径"])
                for r in rows if r.get("调整状态") == "调整后"}
    kept, dropped_adjust = [], 0
    for row in rows:
        key = (row["证券代码"], row["标准指标"], row["年份"], row["维度"], row["口径"])
        if row.get("调整状态") == "调整前" and key in adjusted:
            dropped_adjust += 1
            continue
        kept.append(row)
    print(f"丢弃「调整前」{dropped_adjust} 条（同组已有调整后）")

    # 2) 五段去重
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for row in kept:
        groups[(row["证券代码"], row["标准指标"], row["年份"], row["维度"], row["口径"])].append(row)

    chosen, conflicts = [], []
    for key, candidates in groups.items():
        base = min(priority(r["表格标题"]) for r in candidates)
        pool = [r for r in candidates if priority(r["表格标题"]) == base]
        pool.sort(key=lambda r: int(r["PDF页序"] or 9999))
        values = {round(to_yuan(r["数值"], r["单位"]) or 0, 2) for r in pool}
        if len(values) > 1:
            detail = " | ".join(f"{x['数值']}{x['单位']}@第{x['PDF页序']}页" for x in pool[:4])
            conflicts.append({"数据名": "｜".join(map(str, key)), "候选值": detail})
        chosen.append(pool[0])

    # 跨年重复 = 疑似列错位（如格力 2022 混入 2021 的营业收入）
    by_series = defaultdict(list)
    for row in chosen:
        by_series[(row["证券代码"], row["标准指标"], row["口径"])].append(row)
    suspects = 0
    for (code, metric, scope), series in by_series.items():
        seen = {}
        for row in sorted(series, key=lambda r: r["年份"]):
            value = to_yuan(row["数值"], row["单位"])
            if value is None:
                continue
            key = round(value, 2)
            if key in seen and abs(value) > 1_000_000:
                suspects += 1
                conflicts.append({"数据名": f"{code}｜{metric}｜{scope}",
                                  "候选值": f"{row['年份']}与{seen[key]}年数值相同({value:,.2f})，疑似列错位"})
            seen[key] = row["年份"]

    print(f"数据点 {len(chosen):,} 个 | 冲突 {len(conflicts)} 组 | 疑似错位 {suspects} 处")
    merged = Counter(r["口径"] for r in chosen)
    print(f"口径分布：{dict(merged)}")
    coverage = Counter(r["标准指标"] for r in chosen)
    print(f"指标覆盖：{len(coverage)} 个 | 中位覆盖 {sorted(coverage.values())[len(coverage)//2]} 条")

    if args.report:
        return 0

    OUT.mkdir(parents=True, exist_ok=True)
    fields = ["证券代码", "公司名", "标准指标", "年份", "维度", "口径", "数值", "单位",
              "原行项目", "原列项目", "表格标题", "调整状态", "年份依据", "PDF页序", "单元格坐标", "来源文件"]
    with (OUT / "数据点.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in chosen:
            yuan = to_yuan(row["数值"], row["单位"])
            out = dict(row)
            out["数值"] = f"{yuan:.2f}" if yuan is not None else row["数值"]
            out["单位"] = "元" if row["单位"] in MONEY else row["单位"]
            writer.writerow(out)

    with (OUT / "冲突清单.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["数据名", "候选值"])
        writer.writeheader()
        writer.writerows(conflicts)

    with (OUT / "指标覆盖.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["标准指标", "数据点数", "覆盖公司数", "覆盖年份数"])
        for metric, count in coverage.most_common():
            subset = [r for r in chosen if r["标准指标"] == metric]
            writer.writerow([metric, count, len({r["证券代码"] for r in subset}),
                             len({r["年份"] for r in subset})])
    print(f"已输出到 {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
