"""研报评分器：五维度 100 分制，单篇评分 + 两篇对比。

分数只看可复现的证据，不靠模型主观打分。输入支持：
  - 七层联调 JSON（信号最全，含证据包与质检结果）
  - PDF / Markdown（券商研报或外部报告，数据可追溯维度按标注密度估算）

用法：
    py 报告生成/研报评分器.py 报告生成/七层联调_xxx.json
    py 报告生成/研报评分器.py A.json B.json
    py 报告生成/研报评分器.py 咱们的.json 券商研报.pdf --detail
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from 报告生成.表述校验器 import check as check_style, score as score_style  # noqa: E402

# ---------- 维度权重 ----------
WEIGHTS = {
    "数据可追溯": 30,
    "分析深度": 25,
    "结构完整": 20,
    "表述合规": 15,
    "边界意识": 10,
}

# ---------- 特征词典 ----------
NUM_2DP = re.compile(r"\d+\.\d{2,4}")                     # 两位以上小数＝实质数据（章节号 1.1 自动排除）
HEAD_LINE = re.compile(r"^\s*(?:#{1,6}\s|\d+(?:\.\d+)*[、.]|[一二三四五六]、)")
COMPARE = re.compile(r"高于|低于|超过|不及|排名|对比|相比|领先|落后|第一|首位|最大|最小|增长最快|居中|分化")
CAUSE = re.compile(r"因为|由于|源于|驱动|主要来自|归因|原因|得益于|受.{0,8}影响|因素|受制于")
METHOD = re.compile(r"线性趋势|增长率|外推|回归|预测方法|模型估计|平均增长率|口径|计算方法|加权|同比|环比")
JUDGE = re.compile(r"综上|结论|表明|显示|说明|建议|应关注|需关注|判断")
DERIVED = re.compile(r"推算值|模型估计|预测值|外推|测算值|非披露值|不是.{0,4}披露")
DISCLAIM = re.compile(r"不构成投资建议|不构成对股价|不能外推|仅限样本|不能扩展为|不等同于|样本边界")
RANGE = re.compile(r"20\d{2}\s*[—\-~至到]\s*20\d{2}|20\d{2}[—\-]20\d{2}")


def read_report(path: Path) -> dict:
    """统一读成 {标题, 正文, JSON原文, 来源类型}。"""
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        report = data.get("第7层报告") or {}
        body = report.get("正文") or ""
        if not body:  # 兼容直接存第7层报告的 JSON
            body = data.get("正文") or ""
        return {"标题": report.get("标题") or data.get("标题") or path.stem,
                "正文": body, "原文": data, "类型": "json", "报告": report}
    if path.suffix.lower() == ".pdf":
        import pymupdf
        doc = pymupdf.open(path)
        try:
            body = "\n".join(p.get_text() for p in doc)
        finally:
            doc.close()
        return {"标题": path.stem, "正文": body, "原文": None, "类型": "pdf", "报告": {}}
    body = path.read_text(encoding="utf-8", errors="replace")
    return {"标题": path.stem, "正文": body, "原文": None, "类型": "md", "报告": {}}


def body_lines(text: str) -> str:
    """去掉标题行，避免 1.1 之类章节号混进实质数字。"""
    return "\n".join(l for l in text.split("\n") if not HEAD_LINE.match(l))


def number_forms(value: float) -> set[str]:
    """同一数字的元/万元/亿元表示都算同一证据（报告写亿元，证据存原始元）。"""
    forms: set[str] = set()
    for factor in (1, 1e4, 1e8, 1e-4, 1e-8):
        v = value * factor
        if v >= 0.01:
            forms.add(f"{v:.2f}")
    return forms


def collect_numbers(obj) -> set[str]:
    """递归收集任意结构里的两位小数，并做单位归一化。"""
    found: set[str] = set()
    if isinstance(obj, dict):
        for v in obj.values():
            found |= collect_numbers(v)
    elif isinstance(obj, list):
        for v in obj:
            found |= collect_numbers(v)
    elif isinstance(obj, str):
        for s in NUM_2DP.findall(obj):
            found |= number_forms(float(s))
    elif isinstance(obj, (float, int)):
        found |= number_forms(float(obj))
    return found


def score_data_trace(r: dict) -> tuple[int, str]:
    """维度1：数字有多少能在证据包里找到。"""
    text = body_lines(r["正文"])
    claimed = set(NUM_2DP.findall(text))
    if not claimed:
        return 8, "未提取到两位小数，无法核验数据"

    raw = r["原文"]
    if r["类型"] == "json" and raw:
        evidence: set[str] = set()
        for key in ("第5层检索", "第6层统一结果", "证据包", "生成的报告"):
            if key in raw:
                evidence |= collect_numbers(raw[key])
        if not evidence:
            evidence |= collect_numbers(raw)
        coverage = len(claimed & evidence) / len(claimed)
        derived_ok = bool(DERIVED.search(r["正文"]))
        hits = f"{len(claimed & evidence)}/{len(claimed)} 个数字有出处 = {coverage:.0%}"
        if coverage >= 0.90 and derived_ok:
            return 30, f"{hits}；≥90%档(25分) + 推算已标注(+5) = 30"
        if coverage >= 0.90:
            return 25, f"{hits}；≥90%档 = 25（推算未标注，少 5 分）"
        if coverage >= 0.75:
            return 20, f"{hits}；≥75%档 = 20"
        if coverage >= 0.50:
            return 13, f"{hits}；≥50%档 = 13"
        return 6, f"{hits}；<50%档 = 6"

    # PDF / Markdown 无证据包：用数字标注密度代理，明确标注为估算
    annotated = len(re.findall(r"\d+\.\d{2,}\s*(?:亿|万|%|元)", text))
    ratio = annotated / len(claimed)
    return (18 if ratio >= 0.8 else 14 if ratio >= 0.5 else 9,
            f"无证据包可核，按单位标注密度 {ratio:.0%} 估算（此维度可信度低）")


def score_depth(text: str) -> tuple[int, str]:
    """维度2：是否做了比较、归因、方法透明、判断。"""
    body = body_lines(text)
    sub = {
        "对比": (8, len(COMPARE.findall(body))),
        "归因": (7, len(CAUSE.findall(body))),
        "方法": (5, len(METHOD.findall(body))),
        "判断": (5, len(JUDGE.findall(body))),
    }
    got, notes = 0, []
    for name, (full, hits) in sub.items():
        if hits >= 3:
            point = full
            how = "≥3处→满分"
        elif hits >= 1:
            point = round(full * 0.6)
            how = f"1-2处→{full}×60%"
        else:
            point = 0
            how = "0处→0分"
        got += point
        notes.append(f"{name}{hits}处[{how}]={point}/{full}")
    return got, " ".join(notes)


def score_structure(r: dict) -> tuple[int, str]:
    """维度3：标题、提纲、章节、结论、边界声明。"""
    report = r["报告"]
    text = r["正文"]
    got, notes = 0, []
    has_title = bool(r["标题"]) and ("：" in r["标题"] or len(r["标题"]) >= 8)
    heading_lines = re.findall(r"^#{1,6}\s+\S+", text, re.M)
    items = [
        (3, has_title, "标题"),
        (3, len(report.get("提纲") or []) >= 3 or len(re.findall(r"^[一二三四五六]、", text, re.M)) >= 3, "提纲"),
        (5, len(report.get("章节") or []) >= 3 or len(heading_lines) >= 3, "分章"),
        (5, bool(JUDGE.search(text[-1200:])), "结论段"),
        (4, bool(DISCLAIM.search(text)), "边界声明"),
    ]
    for full, ok, name in items:
        if ok:
            got += full
        notes.append(f"{name}{'+'+str(full) if ok else '+0'}")
    return got, " ".join(notes) + f" = {got}/20"


def score_expression(r: dict) -> tuple[int, str]:
    """维度4：复用现有表述校验器，折算到 15 分。"""
    quality = r["报告"].get("表述质检") or {}
    final = quality.get("终稿得分")
    if final is None:
        final = score_style(check_style(r["正文"]))
    got = round(int(final) * 15 / 100)
    notes = f"表述质检得分 {final}/100 × 15/100 = {got}/15（8条规则扣分制）"
    if quality.get("是否采用修订稿") is not None:
        notes += f"（初稿{quality.get('初稿得分')}）"
    return got, notes


def score_boundary(text: str) -> tuple[int, str]:
    """维度5：区分披露与推算、免责、数据区间。"""
    got, notes = 0, []
    items = [
        (4, bool(DERIVED.search(text)), "推算标注"),
        (3, bool(DISCLAIM.search(text)), "免责声明"),
        (3, bool(RANGE.search(text)), "数据区间"),
    ]
    for full, ok, name in items:
        if ok:
            got += full
        notes.append(f"{name}{'+'+str(full) if ok else '+0'}")
    return got, " ".join(notes) + f" = {got}/10"


# 完整度量表：--rules 打印，让每个分值来源可查。
RULES_TEXT = """
╔══════════════════════════════════════════════════════════════════╗
  研报评分度量表（五维度 100 分制）— 每个分值怎么算出来的
╚══════════════════════════════════════════════════════════════════╝

【维度1 数据可追溯 30分】报告里两位小数，有多少能在证据包找到
  · 证据覆盖率 = 报告数字 ∩ 证据包数字 / 报告数字
    （自动做元/万元/亿元单位归一化，同一数值不同写法算同一个）
  · ≥90% 且推算值已标注 → 25 + 5 = 30
  · ≥90% 但推算未标注   → 25
  · ≥75% → 20   |   ≥50% → 13   |   <50% → 6
  · 无证据包（券商PDF）→ 按数字带单位比例估算 18/14/9，标注"可信度低"
  · 为什么占30分：数据是研报的生命线，编造数字是一票否决项，权重最高。

【维度2 分析深度 25分】四个子项各自命中关键词，按次数分档
  · 对比分析 8分：命中≥3处→8分，1-2处→5分(8×60%)，0处→0
      关键词：高于/低于/超过/排名/对比/相比/领先/分化/增长最快…
  · 归因推理 7分：≥3处→7，1-2处→4，0处→0
      关键词：因为/由于/源于/驱动/主要来自/得益于/因素…
  · 方法透明 5分：≥3处→5，1-2处→3，0处→0
      关键词：线性趋势/增长率/外推/回归/口径/同比/环比…
  · 判断句   5分：≥3处→5，1-2处→3，0处→0
      关键词：综上/结论/表明/显示/说明/建议/应关注…
  · 8+7+5+5 = 25。为什么这样拆：对比是行业研报核心(8)，归因次之(7)，
    方法与判断是规范性要求(各5)。

【维度3 结构完整 20分】五项硬结构，有就给分，没有就0
  · 标题 3分（含冒号或≥8字）
  · 提纲 3分（≥3章 或 正文有3个中文编号章节）
  · 分章 5分（≥3个 Markdown 标题 ##）
  · 结论段 5分（末尾1200字内有判断词）
  · 边界声明 4分（含不构成投资建议/不能外推等）
  · 3+3+5+5+4 = 20。

【维度4 表述合规 15分】复用现有「表述质检」100分制，线性折算
  · 得分 = 表述质检分 × 15 ÷ 100
  · 例：质检79分 → 79×0.15 = 11.85 → 四舍五入 12分
  · 表述质检的100分来自8条规则的扣分累计（超长小数/软化词/段落超长等），
    每条规则有扣分上限，避免同类问题把分数刷到0。

【维度5 边界意识 10分】三项声明，有就给分
  · 推算值标注 4分（推算值/模型估计/非披露值等）
  · 免责声明   3分（不构成投资建议/不能外推等）
  · 数据区间   3分（2021—2025这类年份区间）
  · 4+3+3 = 10。为什么占10分：预测类产品必须说清哪些是推算、边界在哪。

【等级】≥85 优秀  |  ≥75 良好  |  ≥60 合格  |  <60 待改进

【公道话】这些阈值是"可复现的客观标尺"，不是权威真理。
  · 分值权重按项目目标设定（防编数→数据可追溯权重最高）；
  · 关键词命中是"有没有写到"的代理指标，不等于"写得好不好"；
  · 所以评分卡同时显示算式，你可以逐项核对、质疑阈值、自行调整。
"""


def evaluate(path: Path) -> dict:
    r = read_report(path)
    scores = {
        "数据可追溯": score_data_trace(r),
        "分析深度": score_depth(r["正文"]),
        "结构完整": score_structure(r),
        "表述合规": score_expression(r),
        "边界意识": score_boundary(r["正文"]),
    }
    detail = {k: {"得分": v[0], "满分": WEIGHTS[k], "依据": v[1]} for k, v in scores.items()}
    total = sum(v[0] for v in scores.values())
    return {"文件": str(path), "标题": r["标题"], "类型": r["类型"],
            "总分": total, "维度": detail, "正文字数": len(r["正文"])}


def grade(total: int) -> str:
    if total >= 85:
        return "优秀"
    if total >= 75:
        return "良好"
    if total >= 60:
        return "合格"
    return "待改进"


def print_card(ev: dict, detail: bool = False) -> None:
    print(f"\n{'='*56}")
    print(f"  {ev['标题']}  [{ev['类型']}]")
    print(f"  总分 {ev['总分']}/100  {grade(ev['总分'])}   正文 {ev['正文字数']:,} 字")
    print(f"{'='*56}")
    for name, item in ev["维度"].items():
        bar = "█" * round(item["得分"] / item["满分"] * 12)
        print(f"  {name:<6} {item['得分']:>2}/{item['满分']:<2} {bar:<12} {item['依据']}")
        if detail and item["得分"] < item["满分"]:
            print(f"         ↑ 距满分 {item['满分'] - item['得分']} 分")


def short_name(ev: dict) -> str:
    """用文件名（含时间戳）区分，避免两篇报告标题相同分不清。"""
    name = Path(ev["文件"]).stem
    m = re.search(r"(\d{8}_\d{6})", name)
    return (m.group(1) if m else name)[:18]


def print_compare(a: dict, b: dict) -> None:
    print(f"\n{'='*72}")
    print("  两篇研报对比")
    print(f"{'='*72}")
    print(f"  A = {Path(a['文件']).name}")
    print(f"  B = {Path(b['文件']).name}")
    print(f"  {'维度':<8}{'满分':>4}{'A: '+short_name(a):>18}{'B: '+short_name(b):>18}{'差值':>8}")
    print(f"  {'-'*60}")
    for name, full in WEIGHTS.items():
        av = a["维度"][name]["得分"]
        bv = b["维度"][name]["得分"]
        diff = av - bv
        mark = "A胜" if diff > 0 else "B胜" if diff < 0 else "持平"
        print(f"  {name:<8}{full:>4}{av:>18}{bv:>18}{diff:>+5} {mark}")
    print(f"  {'-'*60}")
    print(f"  {'总分':<8}{100:>4}{a['总分']:>18}{b['总分']:>18}{a['总分']-b['总分']:>+5} "
          f"{'A胜' if a['总分']>b['总分'] else 'B胜' if b['总分']<a['总分'] else '持平'}")
    print(f"\n  结论：{'A（'+short_name(a)+'）' if a['总分']>b['总分'] else 'B（'+short_name(b)+'）' if b['总分']<a['总分'] else '两篇持平'}"
          f"综合更优（{grade(max(a['总分'], b['总分']))}）。")
    wins_a = [k for k in WEIGHTS if a["维度"][k]["得分"] > b["维度"][k]["得分"]]
    wins_b = [k for k in WEIGHTS if b["维度"][k]["得分"] > a["维度"][k]["得分"]]
    if wins_a:
        print(f"  A 占优维度：{'、'.join(wins_a)}")
    if wins_b:
        print(f"  B 占优维度：{'、'.join(wins_b)}")
    print("  注：数据可追溯维度对无证据包的报告为估算值，对比时请以有证据包的一方为准。")


def main() -> int:
    p = argparse.ArgumentParser(description="研报评分器：五维度 100 分，单篇评分或两篇对比")
    p.add_argument("paths", nargs="*", help="JSON / PDF / Markdown 路径，1 篇出评分卡，2 篇出对比")
    p.add_argument("--detail", action="store_true", help="显示每维度距满分的差距")
    p.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    p.add_argument("--rules", action="store_true", help="打印完整度量表：每个分值怎么算出来的")
    args = p.parse_args()

    if args.rules:
        print(RULES_TEXT)
        if not args.paths:
            return 0
    paths = [Path(x) for x in args.paths]
    for path in paths:
        if not path.is_file():
            p.error(f"文件不存在：{path}")
    if len(paths) > 2:
        p.error("最多对比两篇研报")

    results = [evaluate(path) for path in paths]
    if args.json:
        print(json.dumps(results if len(results) == 2 else results[0], ensure_ascii=False, indent=2))
        return 0
    for ev in results:
        print_card(ev, args.detail)
    if len(results) == 2:
        print_compare(*results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
