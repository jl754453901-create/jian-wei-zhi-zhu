"""数据点质量审计（只读）。
用法：py 数据收集/数据点/质量审计.py
输出：控制台摘要 + 校验清单.csv（待核记录，可直接用于 W2 修复）
"""
import csv, io, collections
from pathlib import Path

HERE = Path(__file__).resolve().parent
rows = list(csv.DictReader(io.open(HERE / "数据点.csv", encoding="utf-8-sig")))


def num(r):
    try:
        return float(str(r["数值"]).replace(",", ""))
    except Exception:
        return None


idx = collections.defaultdict(dict)
for r in rows:
    v = num(r)
    if v is not None:
        idx[(r["证券代码"], r["年份"], r["口径"])].update({r["标准指标"]: (v, r)})
name = {r["证券代码"]: r["公司名"] for r in rows}
company_years = sorted(idx)
issues = []


def add(kind, k, metric, note, rec, expect=None):
    issues.append({
        "类型": kind, "证券代码": k[0], "公司名": name.get(k[0], ""),
        "年份": k[1], "口径": k[2], "指标": metric,
        "解析值": rec["数值"], "应为": expect if expect is not None else "",
        "PDF页序": rec["PDF页序"], "单元格坐标": rec["单元格坐标"],
        "原行项目": rec["原行项目"], "原列项目": rec["原列项目"],
        "来源文件": rec["来源文件"], "说明": note,
    })


def val(k, m):
    v = idx.get(k, {}).get(m)
    return v[0] if v else None


# 1 合计 = 分项之和
for total, parts, label in [
    ("资产总计", ["流动资产合计", "非流动资产合计"], "资产总计≠流动+非流动"),
    ("负债合计", ["流动负债合计", "非流动负债合计"], "负债合计≠流动+非流动"),
]:
    for k in company_years:
        t, ps = val(k, total), [val(k, p) for p in parts]
        if t is None or any(p is None for p in ps):
            continue
        rhs = sum(ps)
        if abs(t - rhs) / max(abs(t), abs(rhs), 1.0) > 0.01:
            add("恒等式", k, total, label, idx[k][total][1], "%.2f" % rhs)

# 2 资产 = 负债 + 权益（权益用归母+少数股东替代）
for k in company_years:
    a, l = val(k, "资产总计"), val(k, "负债合计")
    eq, mi = val(k, "归属于母公司所有者权益合计"), val(k, "少数股东权益")
    if None in (a, l, eq, mi):
        continue
    rhs = l + eq + mi
    if abs(a - rhs) / max(abs(a), abs(rhs), 1.0) > 0.01:
        add("恒等式", k, "资产总计", "资产总计≠负债+归母权益+少数股东权益",
            idx[k]["资产总计"][1], "%.2f" % rhs)

# 3 资产负债率异常
for k in company_years:
    a, l = val(k, "资产总计"), val(k, "负债合计")
    if a and l and a > 0 and not (0.05 <= l / a <= 1.0):
        add("比率", k, "负债合计", "资产负债率 %.1f%%" % (100 * l / a), idx[k]["负债合计"][1])

# 4 量级异常
for k in company_years:
    a = val(k, "资产总计")
    if a is not None and (a < 1e7 or a > 1e13):
        add("量级", k, "资产总计", "资产总计量级异常", idx[k]["资产总计"][1])

# 5 净利 > 收入
for k in company_years:
    n, rev = val(k, "净利润"), val(k, "营业收入")
    if n is not None and rev and rev > 0 and n > rev:
        add("逻辑", k, "净利润", "净利润>营业收入", idx[k]["净利润"][1])

# 6 时序跳变
for c in sorted({k[0] for k in company_years}):
    ys = [k for k in company_years if k[0] == c and k[2] == "合并"]
    ys.sort(key=lambda x: x[1])
    for a, b in zip(ys, ys[1:]):
        x, y = val(a, "资产总计"), val(b, "资产总计")
        if x and y and abs(y - x) / max(x, y) > 0.5:
            add("时序", a, "资产总计", "相邻年跳变 %.0f%% → %s 年 %.4g" %
                (100 * abs(y - x) / max(x, y), b[1], y), idx[a]["资产总计"][1], "%.2f" % y)

# 7 覆盖缺口（公司年度）
covered = {(k[0], k[1]) for k in company_years if "资产总计" in idx[k]}
for c in sorted(name):
    for y in ["2021", "2022", "2023", "2024", "2025"]:
        if (c, y) not in covered:
            rec = next((r for r in rows if r["证券代码"] == c and r["年份"] == y), None)
            if rec:
                add("缺失", (c, y, "合并"), "资产总计", "资产负债表未抽到资产总计", rec)

out = HERE / "校验清单.csv"
with io.open(out, "w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(issues[0].keys()))
    w.writeheader()
    w.writerows(issues)

print("数据点 %d，公司年度 %d，问题记录 %d" % (len(rows), len(company_years), len(issues)))
for t, n in collections.Counter(i["类型"] for i in issues).most_common():
    print("  %-4s %d" % (t, n))
print("清单 ->", out)
