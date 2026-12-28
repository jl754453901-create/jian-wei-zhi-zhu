"""研报配图由大模型生成：图型、指标、公司、数值全由模型给出，本地只校验格式并画出来。

本地不做归一化、不算排名、不挑公司——模型返回什么就画什么，
只兜住格式（字段齐全、数值能转成数字、雷达按 0~100 分制截断）。
"""
from __future__ import annotations

import json
import re
from typing import Any

MAX_CHARTS = 6
KINDS = ("pie", "scatter", "histogram", "radar",
         "heatmap", "trend", "bubble", "dumbbell", "waterfall", "boxplot")

PROMPT = """你是这篇研报的图表编辑。下面是已经写好的报告章节和它们各自要说明的问题，
请为每一章配图，图必须服务于该章的论点，不能放与该章无关的漂亮图表。

【报告章节与要点】
{sections}

【用户的研究问题】
{question}

【可用数据（合并口径；金额单位为亿元，比值为百分数）】
{table}

【输出要求】
只输出 JSON 数组，不要解释、不要 Markdown 代码块。每张图一个对象，章节名必须与上面列出的章节名完全一致。
数值直接写数字，不带单位、不加百分号、不写成字符串。

可用图型（示例即字段格式）：

1 饼图 pie —— 份额结构
{{"类型":"pie","章节":"现象","标题":"20字内的判断","注释":"口径",
 "数据":{{"标签":["美的集团","海尔智家","其余26家"],"值":[30.7,20.3,20.5]}}}}

2 散点图 scatter —— 两个指标的关系
{{"类型":"scatter","章节":"机制","标题":"...","注释":"...",
 "数据":{{"x轴":"营收同比（%）","y轴":"经营现金流/净利润","点":[{{"名称":"美的集团","x":9.2,"y":1.6}}]}}}}

3 直方图 histogram —— 单指标分布
{{"类型":"histogram","章节":"现象","标题":"...","注释":"...",
 "数据":{{"标签":["0~5","5~10","10~15"],"计数":[3,8,11]}}}}

4 雷达图 radar —— 多维能力轮廓（0~100 分）
{{"类型":"radar","章节":"比较","标题":"...","注释":"...",
 "数据":{{"维度":["规模","增长","盈利","现金"],"名称":["美的集团","格力电器","样本中位"],
          "序列":[[95,40,70,60],[85,20,75,70],[50,50,50,50]]}}}}

5 热力图 heatmap —— 矩阵强弱，适合 公司×指标、指标×年份
{{"类型":"heatmap","章节":"比较","标题":"...","注释":"色深=数值高",
 "数据":{{"列轴":"2024 年","行":["美的集团","格力电器","海尔智家"],"列":["营收增速","净利率","现金含量"],
          "值":[[9.2,9.5,1.4],[7.1,13.2,1.1],[4.3,6.8,1.6]]}}}}

6 折线图 trend —— 多年演化，最多 6 条线
{{"类型":"trend","章节":"现象","标题":"...","注释":"单位：亿元",
 "数据":{{"年份":["2020","2021","2022","2023","2024"],"名称":["美的集团","格力电器"],
          "序列":[[2800,3400,3450,3700,4090],[1680,1890,1900,2050,1900]]}}}}

7 气泡图 bubble —— 三个指标（x、y、气泡大小）
{{"类型":"bubble","章节":"机制","标题":"...","注释":"...",
 "数据":{{"横轴":"营收同比（%）","纵轴":"净利率（%）","气泡":"营业收入",
          "点":[{{"名称":"美的集团","x":9.2,"y":9.5,"r":4090}}]}}}}

8 哑铃图 dumbbell —— 两期对比，看谁在进位、谁在退位
{{"类型":"dumbbell","章节":"比较","标题":"...","注释":"...",
 "数据":{{"起点":"2020 年","终点":"2024 年","行":[{{"名称":"美的集团","起":2857,"止":4090}}]}}}}

9 瀑布图 waterfall —— 差额拆解，看各因素贡献（第一项写期初绝对值，其余为增减）
{{"类型":"waterfall","章节":"机制","标题":"...","注释":"...",
 "数据":{{"标签":["2021 年营收","销量增长","价格下行","结构升级","并表影响"],
          "值":[2857,860,-210,150,40]}}}}

10 箱线图 boxplot —— 分布形态与离群（五数概括）
{{"类型":"boxplot","章节":"现象","标题":"...","注释":"...",
 "数据":{{"纵轴":"净利率（%）","组":[{{"名称":"家电","最小":2.1,"下四分位":5.4,"中位":8.2,"上四分位":11.6,
          "最大":16.3,"离群":[19.8]}}]}}}}

规则：
- 一共 {limit} 张图，章节不要重复；图型也不要重复。
- 其中至少 3 张必须选自第 5~10 类（热力图/折线/气泡/哑铃/瀑布/箱线），这是本报告的重点。
- 标题是判断句，不超过 20 字，要与该章正文的判断一致；注释写口径（年份、单位、样本数）。
- 散点图 8~15 点；饼图 5~7 个扇区，末项写"其余N家"；折线图 3~6 条线、4~6 个年份。
- 热力图 4~10 行、3~6 列；气泡图 6~14 点；哑铃图 5~10 行；箱线图 2~6 组。
- 瀑布图第一项是期初绝对值（正数），后面 3~5 项是增减量（带正负号），不要自己加"合计"（程序会补）。
"""


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).replace(",", "").replace("%", "").strip()
    try:
        return float(text)
    except ValueError:
        return None


def _nums(values: Any, limit: int = 40) -> list[float]:
    if not isinstance(values, list):
        return []
    out = []
    for item in values[:limit]:
        number = _num(item)
        if number is None:
            return []
        out.append(number)
    return out


def _text(values: Any, limit: int = 40) -> list[str]:
    if not isinstance(values, list):
        return []
    return [str(v)[:18] for v in values[:limit]]


def _pie(payload: dict, base: dict) -> dict | None:
    labels, values = _text(payload.get("标签")), _nums(payload.get("值"))
    if len(labels) < 2 or len(labels) != len(values) or sum(values) <= 0:
        return None
    return {**base, "数据": {"值": values, "标签": labels}}


def _scatter(payload: dict, base: dict) -> dict | None:
    points = []
    for item in (payload.get("点") or [])[:20]:
        if not isinstance(item, dict):
            continue
        x, y = _num(item.get("x")), _num(item.get("y"))
        if x is None or y is None:
            continue
        points.append((str(item.get("名称") or item.get("公司") or "")[:12], (x, y)))
    if len(points) < 4:
        return None
    return {**base, "数据": {"点": points, "横轴": str(payload.get("x轴") or "")[:20],
                            "纵轴": str(payload.get("y轴") or "")[:20]}}


def _histogram(payload: dict, base: dict) -> dict | None:
    labels, counts = _text(payload.get("标签")), _nums(payload.get("计数"))
    if len(labels) < 3 or len(labels) != len(counts):
        return None
    return {**base, "数据": {"计数": counts, "标签": labels}}


def _radar(payload: dict, base: dict) -> dict | None:
    dims = _text(payload.get("维度"), 6)
    names = _text(payload.get("名称"), 6)
    raw = payload.get("序列") or []
    if len(dims) < 3 or not names:
        return None
    series = []
    for row in raw[:6]:
        values = _nums(row, 6)
        if len(values) < len(dims):
            return None
        series.append([max(0.0, min(100.0, v)) for v in values[:len(dims)]])
    if len(series) != len(names) or len(series) < 2:
        return None
    return {**base, "数据": {"维度": dims, "序列": series, "名称": names}}


def _heatmap(payload: dict, base: dict) -> dict | None:
    rows, cols = _text(payload.get("行"), 14), _text(payload.get("列"), 8)
    raw = payload.get("值") or []
    if len(rows) < 2 or len(cols) < 2:
        return None
    matrix = []
    for row in raw[:len(rows)]:
        values = _nums(row, len(cols))
        if len(values) < len(cols):
            return None
        matrix.append(values)
    if len(matrix) != len(rows):
        return None
    return {**base, "数据": {"行": rows, "列": cols, "值": matrix,
                            "列轴": str(payload.get("列轴") or "")[:16]}}


def _trend(payload: dict, base: dict) -> dict | None:
    years = _text(payload.get("年份"), 8)
    names = _text(payload.get("名称"), 6)
    raw = payload.get("序列") or []
    if len(years) < 2 or len(names) < 1:
        return None
    series = []
    for row in raw[:6]:
        values = _nums(row, len(years))
        if len(values) < len(years):
            return None
        series.append(values)
    if len(series) != len(names) or not series:
        return None
    return {**base, "数据": {"年份": years, "名称": names, "序列": series,
                            "纵轴": str(payload.get("纵轴") or "")[:20]}}


def _bubble(payload: dict, base: dict) -> dict | None:
    points = []
    for item in (payload.get("点") or [])[:14]:
        if not isinstance(item, dict):
            continue
        x, y, r = _num(item.get("x")), _num(item.get("y")), _num(item.get("r"))
        if x is None or y is None or r is None:
            continue
        points.append((str(item.get("名称") or "")[:10], (x, y, max(0.0, r))))
    if len(points) < 4:
        return None
    return {**base, "数据": {"点": points, "横轴": str(payload.get("横轴") or "")[:20],
                            "纵轴": str(payload.get("纵轴") or "")[:20],
                            "气泡": str(payload.get("气泡") or "")[:16]}}


def _dumbbell(payload: dict, base: dict) -> dict | None:
    rows = []
    for item in (payload.get("行") or [])[:10]:
        if not isinstance(item, dict):
            continue
        a, b = _num(item.get("起")), _num(item.get("止"))
        if a is None or b is None:
            continue
        rows.append({"名称": str(item.get("名称") or "")[:10], "起": a, "止": b})
    if len(rows) < 3:
        return None
    return {**base, "数据": {"行": rows, "起点": str(payload.get("起点") or "起")[:10],
                            "终点": str(payload.get("终点") or "止")[:10]}}


def _waterfall(payload: dict, base: dict) -> dict | None:
    labels, values = _text(payload.get("标签"), 8), _nums(payload.get("值"), 8)
    if len(labels) < 3 or len(labels) != len(values):
        return None
    return {**base, "数据": {"标签": labels, "值": values}}


def _boxplot(payload: dict, base: dict) -> dict | None:
    groups = []
    for item in (payload.get("组") or [])[:6]:
        if not isinstance(item, dict):
            continue
        keys = ("最小", "下四分位", "中位", "上四分位", "最大")
        numbers = [_num(item.get(k)) for k in keys]
        if any(v is None for v in numbers):
            return None
        low, q1, mid, q3, high = numbers
        groups.append({"名称": str(item.get("名称") or "")[:8], "最小": low, "下四分位": q1,
                       "中位": mid, "上四分位": q3, "最大": high,
                       "离群": [v for v in (_num(x) for x in (item.get("离群") or [])) if v is not None][:6]})
    if len(groups) < 2:
        return None
    return {**base, "数据": {"组": groups, "纵轴": str(payload.get("纵轴") or "")[:20]}}


_BUILDERS = {"pie": _pie, "scatter": _scatter, "histogram": _histogram, "radar": _radar,
             "heatmap": _heatmap, "trend": _trend, "bubble": _bubble,
             "dumbbell": _dumbbell, "waterfall": _waterfall, "boxplot": _boxplot}


def _prompt_table(retrieval: dict, limit: int = 26) -> str:
    rows = retrieval.get("数据") or []
    if not rows:
        return "（无检索结果）"
    keys = [k for k in rows[0] if k != "公司名"][:12]
    lines = ["| 公司 | " + " | ".join(keys) + " |", "|" + "---|" * (len(keys) + 1)]
    for row in rows[:limit]:
        cells = [str(row.get("公司名", ""))[:10]]
        for key in keys:
            value = _num(row.get(key))
            if value is None:
                cells.append("")
            elif abs(value) > 1e6:
                cells.append(f"{value / 1e8:,.2f}")
            else:
                cells.append(f"{value:.2f}")
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _metrics(retrieval: dict) -> tuple[list[str], list[int], int]:
    rows = retrieval.get("数据") or []
    if not rows:
        return [], [], 0
    metrics, years = [], set()
    for key in rows[0]:
        metric, _, year = str(key).rpartition("_")
        if metric and year.isdigit():
            if metric not in metrics:
                metrics.append(metric)
            years.add(int(year))
    return metrics, sorted(years), len(rows)


def _sections(report: str | None) -> list[tuple[str, str]]:
    """从正文里读出「章节名 + 该章开头」，让模型知道每张图要支撑哪句话。"""
    if not report:
        return []
    parts, current, buffer = [], None, []
    for line in report.splitlines():
        if line.startswith("## ") and not line.startswith("### "):
            if current:
                parts.append((current, "".join(buffer)))
            current, buffer = line[3:].strip(), []
        elif current:
            buffer.append(line.strip())
    if current:
        parts.append((current, "".join(buffer)))
    return [(name, body[:220]) for name, body in parts]


def plan_charts(retrieval: dict | None, report: str | None = None,
                question: str = "", use_model: bool = True) -> list[dict[str, Any]]:
    """让模型按正文出图；模型不可用或格式不合格时退回确定性取数，保证报告里一定有图。"""
    from 报告生成.图表绘制器 import build_charts

    retrieval = retrieval or {}
    rows = retrieval.get("数据") or []
    if len(rows) < 6:
        return []
    if not use_model:
        return build_charts(retrieval)

    from 大模型适配.ark_client import get_client

    metrics, years, company_count = _metrics(retrieval)
    sections = _sections(report)
    if not sections:
        return build_charts(retrieval)
    outline = "\n".join(f"- {name}：{body}" for name, body in sections)
    prompt = PROMPT.format(
        sections=outline, question=question or "家电行业经营质量比较",
        table=_prompt_table(retrieval), limit=MAX_CHARTS)
    try:
        text = get_client("report").generate_text("你是券商研报的图表编辑，只输出 JSON。", prompt)
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
        match = re.search(r"\[.*\]", text, flags=re.DOTALL)
        if not match:
            return build_charts(retrieval)
        choices = json.loads(match.group(0))
    except Exception:
        return build_charts(retrieval)

    specs, seen = [], set()
    for choice in choices if isinstance(choices, list) else []:
        if not isinstance(choice, dict):
            continue
        kind = str(choice.get("类型", "")).strip()
        builder = _BUILDERS.get(kind)
        if not builder or kind in seen:
            continue
        base = {"类型": kind, "章节": str(choice.get("章节") or "现象")[:8],
                "标题": str(choice.get("标题") or "")[:40],
                "注释": str(choice.get("注释") or "")[:80], "来源": "模型生成"}
        if not base["标题"]:
            continue
        base["章节"] = _match_section(base["章节"], sections)
        spec = builder(choice.get("数据") or {}, base)
        if spec:
            specs.append(spec)
            seen.add(kind)
    return specs if len(specs) >= 2 else build_charts(retrieval)


def _match_section(raw: str, sections: list[tuple[str, str]]) -> str:
    """模型给的章节名可能少几个字，按包含关系对齐到正文的真实标题。"""
    names = [name for name, _ in sections]
    if raw in names:
        return raw
    for name in names:
        if raw and (raw in name or name in raw):
            return name
    for name in names:
        if any(token and token in name for token in raw.replace("：", " ").split()):
            return name
    return names[0] if names else raw
