"""研报配图：基础四类（饼 / 散点 / 直方 / 雷达）+ 进阶六类（热力 / 折线 / 气泡 / 哑铃 / 瀑布 / 箱线）。

图型与数值由第七层模型按正文章节给出（见 图表规划器.py）；
本模块只负责把 spec 画成 reportlab 图形对象，并保证坐标轴、刻度、标签不会互相压住。
规则兜底 build_charts() 也复用同一套绘制函数。

对外两个函数：
    build_charts(retrieval)  -> list[spec]   数据不足时按可用字段拼几张基础图
    draw_chart(spec, font)   -> Drawing      reportlab 图形对象，可直接塞进 PDF story
"""
from __future__ import annotations

import math
from typing import Any

from reportlab.graphics.charts.barcharts import VerticalBarChart
from reportlab.graphics.charts.piecharts import Pie
from reportlab.graphics.charts.spider import SpiderChart
from reportlab.graphics.shapes import Circle, Drawing, Line, Rect, String
from reportlab.lib import colors

PALETTE = ["#2F5597", "#C0504D", "#9BBB59", "#8064A2", "#4BACC6", "#F79646", "#7F7F7F"]
GRID = "#D6DEE7"
INK = "#1F2937"
MUTED = "#7A8794"

REVENUE_KEYS = ("营业收入", "营业总收入")
PROFIT_KEYS = ("归属于上市公司股东的净利润", "净利润")
CASH_KEYS = ("经营活动产生的现金流量净额", "经营活动现金流净额")


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(float(value)) else None
    text = str(value).replace(",", "").strip()
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _name_col(rows: list[dict]) -> str | None:
    return next((c for c in rows[0] if any(k in c for k in ("公司名", "公司", "名称"))), None)


def _columns(rows: list[dict], keywords: tuple[str, ...]) -> list[tuple[int, str]]:
    """按指标名+年份挑列，返回 [(年份, 列名)]，年份升序。"""
    found = []
    for key in rows[0]:
        for keyword in keywords:
            if key.startswith(keyword):
                tail = key[len(keyword):].lstrip("_")
                if tail.isdigit():
                    found.append((int(tail), key))
                break
    return sorted(set(found))


def _latest(rows: list[dict], keywords: tuple[str, ...]) -> tuple[int, str] | None:
    cols = _columns(rows, keywords)
    return cols[-1] if cols else None


def _metric_map(rows: list[dict], name_col: str, column: str) -> dict[str, float]:
    out = {}
    for row in rows:
        name, value = row.get(name_col), _num(row.get(column))
        if name and value is not None:
            out[str(name)] = value
    return out


def _ratio_map(numerator: dict[str, float], denominator: dict[str, float]) -> dict[str, float]:
    return {k: numerator[k] / denominator[k] for k in numerator
            if k in denominator and denominator[k] not in (0, None)}


def _ranks(values: dict[str, float]) -> dict[str, float]:
    """分位归一：规模类指标量级悬殊，min-max 会把 30 家压到 0 附近，改成分位。"""
    if not values:
        return {}
    ordered = sorted(values.items(), key=lambda kv: kv[1])
    total = max(len(ordered) - 1, 1)
    return {key: index / total * 100 for index, (key, _) in enumerate(ordered)}


def _clip(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _pct(value: float, digits: int = 1) -> str:
    return f"{value * 100:.{digits}f}%"


def _five(values: list[float], name: str) -> dict[str, Any]:
    """五数概括（最小值/四分位/中位/上四分位/最大值），用于箱线图。"""
    ordered = sorted(values)

    def quantile(p: float) -> float:
        pos = (len(ordered) - 1) * p
        low = int(pos)
        high = min(low + 1, len(ordered) - 1)
        return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)

    return {"名称": name, "最小": quantile(0), "下四分位": quantile(0.25),
            "中位": quantile(0.5), "上四分位": quantile(0.75), "最大": quantile(1), "离群": []}


def build_charts(retrieval: dict[str, Any] | None, limit: int = 6) -> list[dict[str, Any]]:
    """按数据可用性组装图表清单；每张图都带结论式标题与所在章节。"""
    rows = (retrieval or {}).get("数据") or []
    if len(rows) < 3:
        return []
    name_col = _name_col(rows)
    if not name_col:
        return []
    revenue = _latest(rows, REVENUE_KEYS)
    profit = _latest(rows, PROFIT_KEYS)
    cash = _latest(rows, CASH_KEYS)
    specs: list[dict[str, Any]] = []

    revenue_cols = _columns(rows, REVENUE_KEYS)
    rev = _metric_map(rows, name_col, revenue[1]) if revenue else {}
    pro = _metric_map(rows, name_col, profit[1]) if profit else {}
    csh = _metric_map(rows, name_col, cash[1]) if cash else {}

    growth: dict[str, float] = {}
    if len(revenue_cols) >= 2:
        prev = _metric_map(rows, name_col, revenue_cols[-2][1])
        growth = {k: (v - prev[k]) / prev[k] for k, v in rev.items()
                  if k in prev and prev[k] not in (0, None)}

    # 图1 饼图：最新年度收入份额（头部集中度）
    if len(rev) >= 5:
        ordered = sorted(rev.items(), key=lambda kv: kv[1], reverse=True)
        head, tail = ordered[:6], ordered[6:]
        total = sum(v for _, v in ordered)
        data = [v / total for _, v in head]
        labels = [k for k, _ in head]
        if tail:
            data.append(sum(v for _, v in tail) / total)
            labels.append(f"其余{len(tail)}家")
        specs.append({
            "类型": "pie", "章节": "现象",
            "标题": f"收入向头部集中：前 {len(head)} 家占样本 {_pct(sum(data[:len(head)]))}",
            "注释": f"按 {revenue[0]} 年营业收入（合并口径）计算，样本 {len(ordered)} 家",
            "数据": {"值": data, "标签": labels},
        })

    # 图2 折线图：头部公司多年营收走势
    if len(revenue_cols) >= 3 and len(rev) >= 4:
        top_names = [k for k, _ in sorted(rev.items(), key=lambda kv: kv[1], reverse=True)[:5]]
        lookup = {str(row.get(name_col)): row for row in rows}
        series = []
        names = []
        for company in top_names:
            row = lookup.get(company)
            if not row:
                continue
            series.append([round((_num(row.get(col)) or 0.0) / 1e8, 1) for _, col in revenue_cols])
            names.append(company)
        if len(series) >= 3:
            specs.append({
                "类型": "trend", "章节": "现象",
                "标题": f"头部{len(series)}家五年营收走势：规模位次基本稳定",
                "注释": f"单位：亿元；{revenue_cols[0][0]}—{revenue_cols[-1][0]} 年营业收入",
                "数据": {"年份": [str(y) for y, _ in revenue_cols], "名称": names, "序列": series,
                         "纵轴": "营业收入（亿元）"},
            })

    # 图3 热力图：头部公司 × 增长/盈利/现金三项
    cash_ratio = _ratio_map(csh, pro) if csh and pro else {}
    margin = _ratio_map(pro, rev) if pro and rev else {}
    heat_names = [n for n, _ in sorted(rev.items(), key=lambda kv: kv[1], reverse=True)[:8]
                  if n in growth and n in margin and n in cash_ratio]
    if len(heat_names) >= 4:
        specs.append({
            "类型": "heatmap", "章节": "比较",
            "标题": "规模靠前的公司，增长与现金含量并不齐步",
            "注释": f"{revenue[0]} 年；增速与净利率为百分数，现金含量为倍数",
            "数据": {"列轴": f"{revenue[0]} 年", "行": heat_names,
                     "列": ["营收增速", "净利率", "现金含量"],
                     "值": [[round(growth[n] * 100, 1), round(margin[n] * 100, 1), round(cash_ratio[n], 2)]
                            for n in heat_names]},
        })

    # 图4 散点图：收入增速 × 现金含量
    pairs = {}
    for company, g in growth.items():
        if company in cash_ratio:
            pairs[company] = (_clip(g, -0.5, 1.0) * 100, _clip(cash_ratio[company], -2.0, 4.0))
    if len(pairs) >= 6:
        low_cash = sum(1 for _, y in pairs.values() if y < 1.0)
        specs.append({
            "类型": "scatter", "章节": "机制",
            "标题": f"增长与现金含量并不同步：{low_cash}/{len(pairs)} 家增速为正但现金含量低于 1",
            "注释": f"横轴 {revenue_cols[-2][0]}→{revenue[0]} 营业收入同比（%），纵轴 {cash[0]} 经营现金流/净利润",
            "数据": {"点": list(pairs.items())},
        })

    # 图5 箱线图：净利率分布（全样本 vs 头部）
    if len(margin) >= 6:
        head = [margin[n] for n in sorted(rev, key=rev.get, reverse=True)[:6] if n in margin]
        groups = [_five([v * 100 for v in margin.values()], "全样本")]
        if len(head) >= 4:
            groups.append(_five([v * 100 for v in head], "头部 6 家"))
        specs.append({
            "类型": "boxplot", "章节": "现象",
            "标题": "净利率分布右偏，头部公司与样本中位差距明显",
            "注释": f"{profit[0]} 年归母净利率（%），五数概括",
            "数据": {"组": groups, "纵轴": "净利率（%）"},
        })

    # 图6 雷达图：头部公司与样本中位的五项能力轮廓
    if rev and pro and growth:
        dims = {
            "收入规模": _ranks(rev),
            "利润规模": _ranks(pro),
            "收入增长": _ranks(growth),
            "净利率": _ranks(margin) if margin else {},
            "现金含量": _ranks({k: _clip(v, -2, 4) for k, v in cash_ratio.items()}) if cash_ratio else {},
        }
        dims = {k: v for k, v in dims.items() if v}
        if len(dims) >= 3:
            top = [k for k, _ in sorted(rev.items(), key=lambda kv: kv[1], reverse=True)[:3]]
            axes = list(dims)
            series = []
            for company in top:
                if all(company in dims[a] for a in axes):
                    series.append([dims[a][company] for a in axes])
            median = []
            for axis in axes:
                ordered_values = sorted(dims[axis].values())
                median.append(ordered_values[len(ordered_values) // 2])
            series.append(median)
            names = [c for c in top if c in dims[axes[0]]] + ["样本中位"]
            ref_line = "、".join(
                f"{axis}{median[i]:.0f}分" for i, axis in enumerate(axes[:2]))
            specs.append({
                "类型": "radar", "章节": "比较",
                "标题": "头部三家的能力轮廓：规模领先，增长与现金含量分化",
                "注释": f"各维度在样本内做 0–100 分位归一；参考：{ref_line}（中位）",
                "数据": {"维度": axes, "序列": series, "名称": names},
            })

    return specs[:limit]


def _frame(width: float = 468, height: float = 196) -> Drawing:
    return Drawing(width, height)


def _caption(drawing: Drawing, title: str, note: str, font_name: str, width: float = 468) -> None:
    drawing.add(String(0, 15, title, fontName=font_name, fontSize=8.4, fillColor=colors.HexColor(INK)))
    if note:
        drawing.add(String(0, 4, note, fontName=font_name, fontSize=6.4, fillColor=colors.HexColor(MUTED)))


def _draw_pie(spec: dict, font_name: str) -> Drawing:
    drawing = _frame()
    pie = Pie()
    pie.x, pie.y = 148, 42
    pie.width = pie.height = 110
    raw = [max(0.0, float(v)) for v in spec["数据"]["值"]]
    total = sum(raw) or 1.0
    fractions = [v / total for v in raw]
    pie.data = fractions
    pie.labels = ["" for _ in pie.data]  # 标签统一放右侧图例，避免引线压住图例
    pie.slices.strokeColor = colors.white
    pie.slices.strokeWidth = 0.8
    pie.sideLabels = 0
    pie.simpleLabels = 1
    for index in range(len(pie.data)):
        pie.slices[index].fillColor = colors.HexColor(PALETTE[index % len(PALETTE)])
    drawing.add(pie)
    # 右侧图例：颜色块 + 占比，比扇区标签更好读
    labels = spec["数据"]["标签"]
    top = 140
    for index, (label, value) in enumerate(zip(labels, fractions)):
        y = top - index * 14
        drawing.add(String(306, y, "■", fontName=font_name, fontSize=8,
                           fillColor=colors.HexColor(PALETTE[index % len(PALETTE)])))
        drawing.add(String(318, y, f"{label}  {_pct(value)}", fontName=font_name,
                           fontSize=7.2, fillColor=colors.HexColor(INK)))
    _caption(drawing, spec["标题"], spec["注释"], font_name)
    return drawing


def _draw_histogram(spec: dict, font_name: str) -> Drawing:
    """柱状直方图手绘：ReportLab 的柱图会把柱子从刻度线往右推半个槽位。"""
    drawing = _frame(height=190)
    counts = [max(0.0, float(c)) for c in spec["数据"]["计数"]]
    labels = spec["数据"]["标签"]
    x0, y0, width, height = 54, 50, 388, 96
    top = max(counts) if counts else 1
    step = max(1, math.ceil(top / 4))
    value_max = step * 4
    slot = width / max(len(counts), 1)

    for index in range(5):
        value = step * index
        y = y0 + height * value / value_max
        drawing.add(Line(x0, y, x0 + width, y, strokeColor=colors.HexColor(GRID), strokeWidth=0.4))
        drawing.add(String(x0 - 5, y - 2, f"{value:g}", fontName=font_name, fontSize=6,
                           fillColor=colors.HexColor(MUTED), textAnchor="end"))
    drawing.add(Line(x0, y0, x0, y0 + height, strokeColor=colors.HexColor(GRID), strokeWidth=0.7))
    drawing.add(Line(x0, y0, x0 + width, y0, strokeColor=colors.HexColor(GRID), strokeWidth=0.7))

    bar_width = slot * 0.56
    for index, count in enumerate(counts):
        bar_height = height * count / value_max
        left = x0 + slot * index + (slot - bar_width) / 2
        if bar_height > 0:
            drawing.add(Rect(left, y0, bar_width, bar_height, fillColor=colors.HexColor(PALETTE[0]),
                             strokeColor=None))
        drawing.add(String(left + bar_width / 2, y0 - 11, labels[index] if index < len(labels) else "",
                           fontName=font_name, fontSize=6.2, fillColor=colors.HexColor(MUTED),
                           textAnchor="middle"))

    drawing.add(String(x0 - 8, y0 + height + 9, "公司数（家）", fontName=font_name, fontSize=6.4,
                       fillColor=colors.HexColor(MUTED)))
    _caption(drawing, spec["标题"], spec["注释"], font_name)
    return drawing


def _nice(lo: float, hi: float, ticks: int = 4) -> tuple[float, float, float]:
    """把坐标范围凑成 1/2/5 的整数刻度，避免出现 -48、-17、13 这种读数。"""
    span = max(hi - lo, 1e-6)
    raw = span / ticks
    power = 10 ** math.floor(math.log10(raw))
    for factor in (1, 2, 5, 10):
        step = factor * power
        if raw <= step:
            break
    low = math.floor(lo / step) * step
    high = math.ceil(hi / step) * step
    if high == low:
        high = low + step
    return low, high, step


def _draw_scatter(spec: dict, font_name: str) -> Drawing:
    """散点图手绘坐标轴：ReportLab 5 的 ScatterPlot 不再支持散点标记样式。"""
    drawing = _frame(height=200)
    points = spec["数据"]["点"]
    x0, y0, width, height = 58, 52, 382, 98
    xs = [x for _, (x, _) in points]
    ys = [y for _, (_, y) in points]
    x_lo, x_hi, x_step = _axis(min(xs), max(xs))
    y_lo, y_hi, y_step = _axis(min(min(ys), 1.0), max(max(ys), 1.0))

    def mx(value: float) -> float:
        return x0 + (value - x_lo) / (x_hi - x_lo) * width

    def my(value: float) -> float:
        return y0 + (value - y_lo) / (y_hi - y_lo) * height

    grid = colors.HexColor(GRID)
    value = y_lo
    while value <= y_hi + 1e-9:
        y = my(value)
        drawing.add(Line(x0, y, x0 + width, y, strokeColor=grid, strokeWidth=0.4))
        drawing.add(String(x0 - 5, y - 2, f"{value:.1f}", fontName=font_name, fontSize=6,
                           fillColor=colors.HexColor(MUTED), textAnchor="end"))
        value += y_step
    value = x_lo
    while value <= x_hi + 1e-9:
        drawing.add(String(mx(value), y0 - 10, f"{value:.0f}", fontName=font_name, fontSize=6,
                           fillColor=colors.HexColor(MUTED), textAnchor="middle"))
        value += x_step

    drawing.add(Line(x0, y0, x0, y0 + height, strokeColor=grid, strokeWidth=0.7))
    drawing.add(Line(x0, y0, x0 + width, y0, strokeColor=grid, strokeWidth=0.7))

    if y_lo < 1 < y_hi:
        y = my(1)
        drawing.add(Line(x0, y, x0 + width, y, strokeColor=colors.HexColor(PALETTE[1]),
                         strokeWidth=0.7, strokeDashArray=[3, 2]))
        drawing.add(String(x0 + 4, y + 3, "现金含量=1", fontName=font_name, fontSize=6,
                           fillColor=colors.HexColor(PALETTE[1])))

    for _, (x, y) in points:
        drawing.add(Circle(mx(x), my(y), 2.7, fillColor=colors.HexColor(PALETTE[0]),
                           strokeColor=colors.white, strokeWidth=0.5))

    drawing.add(String(x0 - 8, y0 + height + 9, spec["数据"].get("纵轴") or "经营现金流/净利润",
                       fontName=font_name, fontSize=6.4, fillColor=colors.HexColor(MUTED)))
    drawing.add(String(x0 + width, y0 - 24, spec["数据"].get("横轴") or "营收同比（%）",
                       fontName=font_name, fontSize=6.4,
                       fillColor=colors.HexColor(MUTED), textAnchor="end"))
    _caption(drawing, spec["标题"], spec["注释"], font_name)
    return drawing


def _draw_radar(spec: dict, font_name: str) -> Drawing:
    drawing = _frame(height=214)
    chart = SpiderChart()
    chart.x, chart.y = 116, 42
    chart.width, chart.height = 236, 150
    chart.data = spec["数据"]["序列"]
    dims = spec["数据"]["维度"]
    chart.labels = ["" for _ in dims]  # 轴标签自己画，避免 ReportLab 默认位置互相压住
    chart.startAngle = 90
    chart.direction = "clockwise"
    for index in range(len(chart.data)):
        color = colors.HexColor(PALETTE[index % len(PALETTE)])
        chart.strands[index].strokeColor = color
        chart.strands[index].strokeWidth = 0.9
        chart.strands[index].fillColor = colors.Color(
            color.red, color.green, color.blue, alpha=0.10)
    drawing.add(chart)

    cx = chart.x + chart.width / 2
    cy = chart.y + chart.height / 2
    radius = min(chart.width, chart.height) / 2 + 8
    for index, label in enumerate(dims):
        angle = math.radians(90 - index * 360 / len(dims))
        x = cx + math.cos(angle) * radius
        y = cy + math.sin(angle) * radius
        anchor = "middle" if abs(math.cos(angle)) < 0.35 else ("start" if math.cos(angle) > 0 else "end")
        drawing.add(String(x, y - 2, label, fontName=font_name, fontSize=6.6,
                           fillColor=colors.HexColor(INK), textAnchor=anchor))

    for index, name in enumerate(spec["数据"]["名称"]):
        y = 176 - index * 13
        drawing.add(String(372, y, "■", fontName=font_name, fontSize=8,
                           fillColor=colors.HexColor(PALETTE[index % len(PALETTE)])))
        drawing.add(String(384, y, name, fontName=font_name, fontSize=7.2,
                           fillColor=colors.HexColor(INK)))
    _caption(drawing, spec["标题"], spec["注释"], font_name)
    return drawing


def _heat(value: float, low: float, high: float) -> colors.Color:
    """有正负时用发散色（低=蓝、0=白、高=红），全正时用单色渐变。"""
    if low < 0 < high:
        span = max(abs(low), abs(high)) or 1.0
        ratio = _clip(value / span, -1.0, 1.0)
        target = (0xC0, 0x50, 0x4D) if ratio >= 0 else (0x2F, 0x55, 0x97)
        mix = [255 + (c - 255) * abs(ratio) for c in target]
        return colors.Color(*[v / 255 for v in mix])
    span = high - low
    t = 0.0 if span <= 0 else _clip((value - low) / span, 0.0, 1.0)
    cold, hot = (0xF1, 0xF5, 0xFA), (0x1F, 0x4E, 0x79)
    return colors.Color(*[(c + (h - c) * t) / 255 for c, h in zip(cold, hot)])


def _is_dark(color: colors.Color) -> bool:
    return 0.299 * color.red + 0.587 * color.green + 0.114 * color.blue < 0.55


def _axis(lo: float, hi: float, ticks: int = 4) -> tuple[float, float, float]:
    """坐标范围：贴近 0 时才把 0 拉进来，否则按数据本身取值，避免点全挤在中间。"""
    span = max(hi - lo, 1e-6)
    if lo > 0 and lo <= span * 0.6:
        lo = 0.0
    if hi < 0 and -hi <= span * 0.6:
        hi = 0.0
    return _nice(lo, hi, ticks)


def _draw_heatmap(spec: dict, font_name: str) -> Drawing:
    """公司×指标（或指标×年份）矩阵图：颜色深浅看强弱，格内保留数值。"""
    rows = spec["数据"]["行"][:14]
    cols = spec["数据"]["列"][:10]
    matrix = spec["数据"]["值"][:len(rows)]
    col_label = spec["数据"].get("列轴") or ""
    flat = [v for row in matrix for v in row]
    low, high = (min(flat), max(flat)) if flat else (0.0, 1.0)
    left, top = 84.0, 44.0
    cell_w = (468.0 - left - 6) / max(len(cols), 1)
    cell_h = 16.0
    height = top + len(rows) * cell_h + 30

    drawing = _frame(height=height)
    for index, label in enumerate(cols):
        drawing.add(String(left + cell_w * (index + 0.5), top + len(rows) * cell_h + 6,
                           label[:7], fontName=font_name, fontSize=6.0,
                           fillColor=colors.HexColor(MUTED), textAnchor="middle"))

    for r, name in enumerate(rows):
        y = top + (len(rows) - 1 - r) * cell_h
        drawing.add(String(left - 5, y + 5, name[:9], fontName=font_name, fontSize=6.4,
                           fillColor=colors.HexColor(INK), textAnchor="end"))
        for c in range(len(cols)):
            value = matrix[r][c] if c < len(matrix[r]) else 0.0
            tint = _heat(value, low, high)
            drawing.add(Rect(left + cell_w * c, y, cell_w - 0.8, cell_h - 0.8,
                             fillColor=tint, strokeColor=colors.white, strokeWidth=0.6))
            text = f"{value:,.0f}" if abs(value) >= 1000 else f"{value:,.1f}"
            drawing.add(String(left + cell_w * (c + 0.5), y + 5, text, fontName=font_name,
                               fontSize=5.6, textAnchor="middle",
                               fillColor=colors.white if _is_dark(tint) else colors.HexColor(INK)))

    # 底部色阶条放在图注上方，说明深色代表高值
    bar_x, bar_y, bar_w = left, 27, 96
    span = max(abs(low), abs(high)) if low < 0 < high else 0
    for i in range(24):
        sample = (-span + 2 * span * i / 23) if span else (low + (high - low) * i / 23)
        drawing.add(Rect(bar_x + bar_w * i / 24, bar_y, bar_w / 24 + 0.3, 4,
                         fillColor=_heat(sample, low, high), strokeColor=None))
    drawing.add(String(bar_x + bar_w + 5, bar_y, f"{low:,.0f} → {high:,.0f}", fontName=font_name,
                       fontSize=5.8, fillColor=colors.HexColor(MUTED)))
    if col_label:
        drawing.add(String(468, bar_y, f"列：{col_label}"[:24], fontName=font_name,
                           fontSize=5.8, fillColor=colors.HexColor(MUTED), textAnchor="end"))
    _caption(drawing, spec["标题"], spec["注释"], font_name)
    return drawing


def _draw_trend(spec: dict, font_name: str) -> Drawing:
    """多序列折线：看多年演化与公司之间的收敛/分化。"""
    labels = [str(v)[:8] for v in spec["数据"]["年份"]]
    series = [list(map(float, row)) for row in spec["数据"]["序列"]]
    names = spec["数据"]["名称"]
    drawing = _frame(height=206)
    x0, y0, width, height = 58, 52, 322, 100
    flat = [v for row in series for v in row]
    lo, hi, step = _nice(min(flat), max(flat), 4)
    count = max(len(labels), 2)

    def mx(i: int) -> float:
        return x0 + (width * i / (count - 1) if count > 1 else width / 2)

    def my(v: float) -> float:
        return y0 + (v - lo) / (hi - lo) * height

    grid = colors.HexColor(GRID)
    value = lo
    while value <= hi + 1e-9:
        drawing.add(Line(x0, my(value), x0 + width, my(value), strokeColor=grid, strokeWidth=0.4))
        drawing.add(String(x0 - 5, my(value) - 2, f"{value:,.0f}", fontName=font_name, fontSize=6,
                           fillColor=colors.HexColor(MUTED), textAnchor="end"))
        value += step
    for i, label in enumerate(labels):
        drawing.add(String(mx(i), y0 - 11, label, fontName=font_name, fontSize=6,
                           fillColor=colors.HexColor(MUTED), textAnchor="middle"))
    drawing.add(Line(x0, y0, x0, y0 + height, strokeColor=grid, strokeWidth=0.7))
    drawing.add(Line(x0, y0, x0 + width, y0, strokeColor=grid, strokeWidth=0.7))

    for index, row in enumerate(series):
        color = colors.HexColor(PALETTE[index % len(PALETTE)])
        points = [(mx(i), my(v)) for i, v in enumerate(row[:count])]
        for (px, py), (qx, qy) in zip(points, points[1:]):
            drawing.add(Line(px, py, qx, qy, strokeColor=color, strokeWidth=1.1))
        for px, py in points:
            drawing.add(Circle(px, py, 1.9, fillColor=color, strokeColor=colors.white, strokeWidth=0.4))

    for index, name in enumerate(names[:6]):
        y = 190 - index * 12
        drawing.add(String(392, y, "—", fontName=font_name, fontSize=9,
                           fillColor=colors.HexColor(PALETTE[index % len(PALETTE)])))
        drawing.add(String(402, y, name[:10], fontName=font_name, fontSize=6.6,
                           fillColor=colors.HexColor(INK)))
    axis = spec["数据"].get("纵轴") or ""
    if axis:
        drawing.add(String(x0 - 8, y0 + height + 8, axis[:22], fontName=font_name, fontSize=6.2,
                           fillColor=colors.HexColor(MUTED)))
    _caption(drawing, spec["标题"], spec["注释"], font_name)
    return drawing


def _draw_bubble(spec: dict, font_name: str) -> Drawing:
    """气泡图：x、y 之外用气泡面积编码第三个指标，适合规模-增长-盈利一起看。"""
    points = spec["数据"]["点"]
    drawing = _frame(height=212)
    x0, y0, width, height = 58, 54, 322, 100
    xs = [x for _, (x, _, _) in points]
    ys = [y for _, (_, y, _) in points]
    rs = [r for _, (_, _, r) in points]
    x_lo, x_hi, x_step = _axis(min(xs), max(xs))
    y_lo, y_hi, y_step = _axis(min(ys), max(ys), 4)
    r_lo, r_hi = min(rs), max(rs)
    labelled = {name for name, _ in sorted(points, key=lambda p: p[1][2], reverse=True)[:3]}

    def mx(v: float) -> float:
        return x0 + (v - x_lo) / (x_hi - x_lo) * width

    def my(v: float) -> float:
        return y0 + (v - y_lo) / (y_hi - y_lo) * height

    grid = colors.HexColor(GRID)
    value = y_lo
    while value <= y_hi + 1e-9:
        drawing.add(Line(x0, my(value), x0 + width, my(value), strokeColor=grid, strokeWidth=0.4))
        drawing.add(String(x0 - 5, my(value) - 2, f"{value:,.1f}", fontName=font_name, fontSize=6,
                           fillColor=colors.HexColor(MUTED), textAnchor="end"))
        value += y_step
    value = x_lo
    while value <= x_hi + 1e-9:
        drawing.add(String(mx(value), y0 - 11, f"{value:,.0f}", fontName=font_name, fontSize=6,
                           fillColor=colors.HexColor(MUTED), textAnchor="middle"))
        value += x_step
    drawing.add(Line(x0, y0, x0, y0 + height, strokeColor=grid, strokeWidth=0.7))
    drawing.add(Line(x0, y0, x0 + width, y0, strokeColor=grid, strokeWidth=0.7))

    pending = []
    for name, (x, y, r) in points:
        span = r_hi - r_lo
        scale = 0.0 if span <= 0 else math.sqrt(_clip((r - r_lo) / span, 0, 1))
        radius = 3.0 + scale * 8.0
        drawing.add(Circle(mx(x), my(y), radius, fillColor=colors.HexColor(PALETTE[0]),
                           strokeColor=colors.white, strokeWidth=0.7,
                           fillOpacity=0.55, strokeOpacity=1))
        if name in labelled:
            pending.append([mx(x) + radius + 3, my(y) - 2, name[:8]])

    # 标签竖向避让，避免相邻两点（如海尔与海信）的名字叠在一起
    pending.sort(key=lambda item: item[1])
    for i in range(1, len(pending)):
        if pending[i][1] - pending[i - 1][1] < 9.0:
            pending[i][1] = pending[i - 1][1] + 9.0
    for lx, ly, label in pending:
        drawing.add(Rect(lx - 1.5, ly - 1.5, len(label) * 6.1 + 3, 8.6, fillColor=colors.white,
                         strokeColor=None, fillOpacity=0.85))
        drawing.add(String(lx, ly, label, fontName=font_name, fontSize=5.8,
                           fillColor=colors.HexColor(INK)))

    drawing.add(String(x0 - 8, y0 + height + 9, spec["数据"].get("纵轴") or "", fontName=font_name,
                       fontSize=6.2, fillColor=colors.HexColor(MUTED)))
    drawing.add(String(x0 + width, y0 - 25, spec["数据"].get("横轴") or "", fontName=font_name,
                       fontSize=6.2, fillColor=colors.HexColor(MUTED), textAnchor="end"))
    size_label = spec["数据"].get("气泡") or "规模"
    drawing.add(String(468, y0 + height + 9, f"气泡面积＝{size_label}", fontName=font_name,
                       fontSize=6.0, fillColor=colors.HexColor(MUTED), textAnchor="end"))
    _caption(drawing, spec["标题"], spec["注释"], font_name)
    return drawing


def _draw_dumbbell(spec: dict, font_name: str) -> Drawing:
    """哑铃图：同一家公司两期（或两家公司同指标）之间的位移，比双柱更省版面。"""
    rows = spec["数据"]["行"][:10]
    start_label = spec["数据"].get("起点") or "起"
    end_label = spec["数据"].get("终点") or "止"
    drawing = _frame(height=96 + len(rows) * 16)
    left, right = 104.0, 352.0
    top = 56 + len(rows) * 16
    values = [v for row in rows for v in (row["起"], row["止"])]
    lo, hi, step = _nice(min(values), max(values), 4)

    def mx(v: float) -> float:
        return left + (v - lo) / (hi - lo) * (right - left)

    grid = colors.HexColor(GRID)
    value = lo
    while value <= hi + 1e-9:
        drawing.add(Line(mx(value), 44, mx(value), top, strokeColor=grid, strokeWidth=0.4))
        drawing.add(String(mx(value), 32, f"{value:,.0f}", fontName=font_name, fontSize=6,
                           fillColor=colors.HexColor(MUTED), textAnchor="middle"))
        value += step

    # 图例独占顶部一行，避免和第一家公司名挤在一起
    drawing.add(Circle(left, top + 24, 2.4, fillColor=colors.white,
                       strokeColor=colors.HexColor(PALETTE[6]), strokeWidth=0.9))
    drawing.add(String(left + 6, top + 22, start_label[:10], fontName=font_name, fontSize=6.2,
                       fillColor=colors.HexColor(MUTED)))
    drawing.add(Circle(left + 92, top + 24, 2.8, fillColor=colors.HexColor(PALETTE[0]),
                       strokeColor=colors.white, strokeWidth=0.5))
    drawing.add(String(left + 98, top + 22, end_label[:10], fontName=font_name, fontSize=6.2,
                       fillColor=colors.HexColor(MUTED)))
    drawing.add(String(right + 12, top + 22, "变化", fontName=font_name, fontSize=6.2,
                       fillColor=colors.HexColor(MUTED)))

    for index, row in enumerate(rows):
        y = top - 10 - index * 16
        a, b = row["起"], row["止"]
        drawing.add(String(left - 8, y - 2, row["名称"][:10], fontName=font_name, fontSize=6.4,
                           fillColor=colors.HexColor(INK), textAnchor="end"))
        drawing.add(Line(mx(a), y, mx(b), y, strokeColor=colors.HexColor("#B8C4D4"), strokeWidth=1.6))
        drawing.add(Circle(mx(a), y, 2.4, fillColor=colors.white, strokeColor=colors.HexColor(PALETTE[6]),
                           strokeWidth=0.9))
        drawing.add(Circle(mx(b), y, 2.8, fillColor=colors.HexColor(PALETTE[1] if b < a else PALETTE[0]),
                           strokeColor=colors.white, strokeWidth=0.5))
        change = (b - a) / abs(a) * 100 if a else 0.0
        drawing.add(String(right + 12, y - 2, f"{change:+.1f}%", fontName=font_name, fontSize=6.0,
                           fillColor=colors.HexColor(PALETTE[1] if change < 0 else PALETTE[0])))

    _caption(drawing, spec["标题"], spec["注释"], font_name)
    return drawing


def _draw_waterfall(spec: dict, font_name: str) -> Drawing:
    """瀑布图：从期初到期末，把差额逐项拆开，看谁在贡献、谁在拖累。"""
    labels = [str(v)[:9] for v in spec["数据"]["标签"]]
    values = [float(v) for v in spec["数据"]["值"]]
    drawing = _frame(height=206)
    x0, y0, width, height = 58, 56, 388, 96

    steps, cursor = [], 0.0
    for value in values:
        steps.append((cursor, cursor + value))
        cursor += value
    totals = [s for s in steps] + [(0.0, cursor)]
    flat = [v for pair in totals for v in pair] + [0.0]
    lo, hi, step_v = _nice(min(flat), max(flat), 4)

    def my(v: float) -> float:
        return y0 + (v - lo) / (hi - lo) * height

    grid = colors.HexColor(GRID)
    value = lo
    while value <= hi + 1e-9:
        drawing.add(Line(x0, my(value), x0 + width, my(value), strokeColor=grid, strokeWidth=0.4))
        drawing.add(String(x0 - 5, my(value) - 2, f"{value:,.0f}", fontName=font_name, fontSize=6,
                           fillColor=colors.HexColor(MUTED), textAnchor="end"))
        value += step_v
    drawing.add(Line(x0, my(0.0), x0 + width, my(0.0), strokeColor=colors.HexColor("#9AA6B4"),
                     strokeWidth=0.8))

    slot = width / (len(steps) + 1)
    bar = slot * 0.58
    previous = None
    for index, (low, high) in enumerate(steps):
        left = x0 + slot * index + (slot - bar) / 2
        positive = high >= low
        color = colors.HexColor(PALETTE[0] if positive else PALETTE[1])
        drawing.add(Rect(left, my(min(low, high)), bar, abs(my(high) - my(low)),
                         fillColor=color, strokeColor=None, fillOpacity=0.85))
        if abs(high - low) > 1e-9:  # 基数为 0 时不写 +0.0，避免柱顶悬一个空标签
            delta = high - low
            text = f"{max(low, high):,.1f}" if index == 0 else f"{delta:+,.1f}"
            drawing.add(String(left + bar / 2, my(max(low, high)) + 3, text,
                               fontName=font_name, fontSize=5.8, textAnchor="middle",
                               fillColor=colors.HexColor(INK)))
        if previous is not None:
            drawing.add(Line(previous, my(low), left, my(low), strokeColor=colors.HexColor("#B8C4D4"),
                             strokeWidth=0.6, strokeDashArray=[2, 2]))
        previous = left + bar

    left = x0 + slot * len(steps) + (slot - bar) / 2
    drawing.add(Rect(left, my(min(0.0, cursor)), bar, abs(my(cursor) - my(0.0)),
                     fillColor=colors.HexColor(PALETTE[4]), strokeColor=None, fillOpacity=0.9))
    drawing.add(String(left + bar / 2, my(max(0.0, cursor)) + 3, f"{cursor:,.1f}", fontName=font_name,
                       fontSize=5.8, textAnchor="middle", fillColor=colors.HexColor(INK)))

    for index, label in enumerate(labels + ["合计"]):
        drawing.add(String(x0 + slot * index + slot / 2, y0 - 12, label, fontName=font_name,
                           fontSize=6.0, textAnchor="middle", fillColor=colors.HexColor(MUTED)))
    _caption(drawing, spec["标题"], spec["注释"], font_name)
    return drawing


def _draw_boxplot(spec: dict, font_name: str) -> Drawing:
    """箱线图：一列五数概括看分布形态，离群点单独标出来。"""
    groups = spec["数据"]["组"][:6]
    drawing = _frame(height=182)
    x0, y0, width, height = 54, 52, 388, 98
    flat = []
    for group in groups:
        flat += [group["最小"], group["下四分位"], group["中位"], group["上四分位"], group["最大"]]
        flat += list(group.get("离群") or [])
    lo, hi, step = _nice(min(flat), max(flat), 4)

    def my(v: float) -> float:
        return y0 + (v - lo) / (hi - lo) * height

    grid = colors.HexColor(GRID)
    value = lo
    while value <= hi + 1e-9:
        drawing.add(Line(x0, my(value), x0 + width, my(value), strokeColor=grid, strokeWidth=0.4))
        drawing.add(String(x0 - 5, my(value) - 2, f"{value:,.1f}", fontName=font_name, fontSize=6,
                           fillColor=colors.HexColor(MUTED), textAnchor="end"))
        value += step

    slot = width / max(len(groups), 1)
    box_w = min(slot * 0.40, 34)
    for index, group in enumerate(groups):
        cx = x0 + slot * (index + 0.5)
        tone = colors.HexColor(PALETTE[index % len(PALETTE)])
        q1, mid, q3 = group["下四分位"], group["中位"], group["上四分位"]
        drawing.add(Line(cx, my(group["最小"]), cx, my(q1), strokeColor=colors.HexColor("#8C99A8"),
                         strokeWidth=0.8))
        drawing.add(Line(cx, my(q3), cx, my(group["最大"]), strokeColor=colors.HexColor("#8C99A8"),
                         strokeWidth=0.8))
        for edge in (group["最小"], group["最大"]):
            drawing.add(Line(cx - box_w * 0.28, my(edge), cx + box_w * 0.28, my(edge),
                             strokeColor=colors.HexColor("#8C99A8"), strokeWidth=0.8))
        drawing.add(Rect(cx - box_w / 2, my(q1), box_w, max(my(q3) - my(q1), 1.0),
                         fillColor=tone, strokeColor=tone,
                         strokeWidth=0.6, fillOpacity=0.26))
        drawing.add(Line(cx - box_w / 2, my(mid), cx + box_w / 2, my(mid),
                         strokeColor=tone, strokeWidth=1.4))
        for out in (group.get("离群") or [])[:6]:
            drawing.add(Circle(cx, my(out), 1.8, fillColor=colors.white,
                               strokeColor=tone, strokeWidth=0.7))
        drawing.add(String(cx, y0 - 12, str(group["名称"])[:8], fontName=font_name, fontSize=6.0,
                           textAnchor="middle", fillColor=colors.HexColor(MUTED)))

    drawing.add(String(x0 - 8, y0 + height + 9, spec["数据"].get("纵轴") or "", fontName=font_name,
                       fontSize=6.2, fillColor=colors.HexColor(MUTED)))
    _caption(drawing, spec["标题"], spec["注释"], font_name)
    return drawing


_DRAWERS = {
    "pie": _draw_pie, "histogram": _draw_histogram, "scatter": _draw_scatter, "radar": _draw_radar,
    "heatmap": _draw_heatmap, "trend": _draw_trend, "bubble": _draw_bubble,
    "dumbbell": _draw_dumbbell, "waterfall": _draw_waterfall, "boxplot": _draw_boxplot,
}


def draw_chart(spec: dict[str, Any], font_name: str) -> Drawing | None:
    drawer = _DRAWERS.get(spec.get("类型", ""))
    if not drawer:
        return None
    if spec.get("序号"):
        spec = {**spec, "标题": f"图 {spec['序号']}｜{spec.get('标题', '')}"}
    try:
        return drawer(spec, font_name)
    except Exception:  # 单张图画不出来不该拖垮整份 PDF
        return None
