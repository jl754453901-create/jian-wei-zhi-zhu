"""将第七层生成的 Markdown 风格报告导出为中文 PDF。"""
from __future__ import annotations

import html
import re
import time
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.graphics.shapes import Drawing
from reportlab.graphics.charts.barcharts import VerticalBarChart
from reportlab.graphics.charts.linecharts import HorizontalLineChart
from reportlab.graphics.charts.textlabels import Label

from 报告生成.图表绘制器 import draw_chart


def _register_font() -> str:
    candidates = [
        ("MicrosoftYaHei", Path(r"C:\Windows\Fonts\msyh.ttc")),
        ("SimHei", Path(r"C:\Windows\Fonts\simhei.ttf")),
    ]
    for name, path in candidates:
        if path.exists():
            try:
                if path.suffix.lower() == ".ttc":
                    pdfmetrics.registerFont(TTFont(name, str(path), subfontIndex=0))
                else:
                    pdfmetrics.registerFont(TTFont(name, str(path)))
                return name
            except Exception:
                continue
    return "Helvetica"


def _inline(text: str) -> str:
    text = html.escape(text, quote=False)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"`(.+?)`", r"<font name='Courier'>\1</font>", text)
    return text


def _weight(text: str) -> int:
    return sum(2 if ord(ch) > 127 else 1 for ch in text)


def _parse_number(text: str) -> float | None:
    clean = text.replace(",", "").strip()
    if not re.fullmatch(r"[+]?\d+(?:\.\d+)?", clean):
        return None
    return float(clean)


def _column_unit(columns: list[list[str]]) -> list[str | None]:
    """整列统一单位：一列里既有一千亿又有三千万，混排会让读者误判量级。"""
    units: list[str | None] = []
    for cells in columns:
        numbers = [_parse_number(cell) for cell in cells]
        values = [v for v in numbers if v is not None]
        if len(values) < max(2, len(cells) // 2):
            units.append(None)
            continue
        peak = max(abs(v) for v in values)
        units.append("亿" if peak >= 1e8 else ("万" if peak >= 1e4 else None))
    return units


def _format_cell(text: str, unit: str | None) -> str:
    if unit is None:
        return text
    value = _parse_number(text)
    if value is None:
        return text
    scale = 1e8 if unit == "亿" else 1e4
    digits = 2 if unit == "亿" else 0
    return f"{value / scale:,.{digits}f} {unit}"


def _table_from_lines(lines: list[str], font_name: str):
    raw_rows = []
    for line in lines:
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells and all(re.fullmatch(r"[-: ]+", cell or " ") for cell in cells):
            continue
        raw_rows.append(cells)
    if not raw_rows:
        return None
    count = max(len(row) for row in raw_rows)
    for row in raw_rows:
        row.extend([""] * (count - len(row)))
    units = _column_unit([[row[i] for row in raw_rows[1:]] for i in range(count)])
    body_rows = [raw_rows[0]] + [[_format_cell(cell, units[i]) for i, cell in enumerate(row)]
                                 for row in raw_rows[1:]]

    rows = [[Paragraph(_inline(cell), ParagraphStyle("cell", fontName=font_name, fontSize=8.2, leading=11))
             for cell in row] for row in body_rows]

    weights = []
    for index in range(count):
        widths = [_weight(row[index]) for row in body_rows]
        weights.append(max(6, min(max(widths or [6]), 24)))
    total = sum(weights)
    available = 493.0
    col_widths = [max(46.0, available * w / total) for w in weights]
    scale = available / sum(col_widths)
    col_widths = [round(w * scale, 1) for w in col_widths]
    table = Table(rows, repeatRows=1, hAlign="LEFT", colWidths=col_widths)
_NUM_CELL = re.compile(r"^[+\-]?\d[\d,]*\.?\d*$")


def _parse_table_rows(table_lines: list[str]) -> tuple[list[str], list[list[str]]]:
    """从 Markdown 表格行里解析出表头与数据行。"""
    rows = []
    for line in table_lines:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells and all(re.fullmatch(r"[-: ]+", c or " ") for c in cells):
            continue
        rows.append(cells)
    if len(rows) < 2:
        return [], []
    return rows[0], rows[1:]


def _chart_from_table(table_lines: list[str], font_name: str):
    """把数据表格自动绘成柱状图：图源于表、表源于证据包，天然同源不瞎编。

    要求：≥2 个数据行、恰好能找到一列可绘制的数值。一行数字或纯文字表不画图。
    """
    try:
        header, rows = _parse_table_rows(table_lines)
        if len(rows) < 2 or not header:
            return None
        # 找数值列：该列 ≥2 行能解析成数字，且列名含数值意味（营业收入/利润/增长率/得分等）
        candidates = []
        for col in range(len(header)):
            values = []
            for row in rows:
                if col >= len(row):
                    values = []
                    break
                cell = row[col].replace("+", "").replace(",", "")
                m = re.match(r"^([+\-]?\d+(?:\.\d+)?)\s*(亿|万)?", cell)
                if m:
                    val = float(m.group(1))
                    if m.group(2) == "万":
                        val /= 10000
                    values.append(val)
                else:
                    values = []
                    break
            if len(values) >= 2:
                candidates.append((col, values))
        if not candidates:
            return None
        col, values = candidates[0]
        label_col = 0 if col != 0 else min(1, len(header) - 1)
        labels = [(r[label_col][:8] if label_col < len(r) else f"项{i+1}") for i, r in enumerate(rows)]

        drawing = Drawing(460, 175)
        chart = VerticalBarChart()
        chart.x, chart.y = 42, 38
        chart.height, chart.width = 118, 400
        chart.data = [values]
        chart.categoryAxis.categoryNames = labels
        chart.categoryAxis.labels.fontName = font_name
        chart.categoryAxis.labels.fontSize = 7
        chart.categoryAxis.labels.angle = 20
        chart.categoryAxis.labels.boxAnchor = "ne"
        chart.valueAxis.valueMin = min(0, min(values))
        chart.valueAxis.labels.fontName = font_name
        chart.valueAxis.labels.fontSize = 7
        chart.bars[0].fillColor = colors.HexColor("#2F5597")
        chart.bars[0].strokeColor = None
        chart.barWidth = 6
        chart.groupSpacing = 8
        drawing.add(chart)

        title = Label()
        title.setText(f"图表：{header[col][:26]}（数据来自本页表格）")
        title.setFont(font_name, 8)
        title.setOrigin(42, 165)
        drawing.add(title)
        return drawing
    except Exception:
        return None


def _split_sections(lines: list[str]) -> list[tuple[str, list[str]]]:
    """按 ## 标题切段：图要挂在对应章节末尾，而不是堆到文末。"""
    blocks: list[tuple[str, list[str]]] = []
    heading, buffer = "", []
    for line in lines:
        if line.strip().startswith("## ") and not line.strip().startswith("### "):
            if buffer or heading:
                blocks.append((heading, buffer))
            heading, buffer = line.strip()[3:].strip(), [line]
        else:
            buffer.append(line)
    blocks.append((heading, buffer))
    return blocks


def _render_lines(lines: list[str], story: list, styles: dict, font_name: str) -> None:
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line:
            i += 1
            continue
        if line.startswith("|") and "|" in line[1:]:
            table_lines = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                table_lines.append(lines[i].strip())
                i += 1
            table = _table_from_lines(table_lines, font_name)
            if table:
                chart = _chart_from_table(table_lines, font_name)
                if chart:
                    story.extend([Spacer(1, 3), chart, Spacer(1, 2)])
                story.extend([table, Spacer(1, 7)])
            continue
        if line.startswith("# "):
            story.append(Paragraph(_inline(line[2:]), styles["title"]))
        elif line.startswith("## "):
            story.append(Paragraph(_inline(line[3:]), styles["h1"]))
        elif line.startswith("### "):
            story.append(Paragraph(_inline(line[4:]), styles["h2"]))
        elif line.startswith(("- ", "* ")) or re.match(r"^\d+[.)]\s+", line):
            text = re.sub(r"^(?:[-*]|\d+[.)])\s+", "", line)
            story.append(Paragraph("• " + _inline(text), styles["body"]))
        else:
            story.append(Paragraph(_inline(line), styles["body"]))
        i += 1


def export_report_pdf(report: str, output_path: str | Path, charts: list[dict] | None = None) -> Path:
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    font_name = _register_font()
    sample = getSampleStyleSheet()
    styles = {
        "title": ParagraphStyle("title", parent=sample["Title"], fontName=font_name, fontSize=18,
                                leading=24, alignment=TA_CENTER, spaceAfter=12),
        "h1": ParagraphStyle("h1", parent=sample["Heading1"], fontName=font_name, fontSize=15.5,
                             leading=21, spaceBefore=10, spaceAfter=6, textColor=colors.HexColor("#17365D")),
        "h2": ParagraphStyle("h2", parent=sample["Heading2"], fontName=font_name, fontSize=12,
                             leading=17, spaceBefore=8, spaceAfter=4, textColor=colors.HexColor("#2F5597")),
        "body": ParagraphStyle("body", parent=sample["BodyText"], fontName=font_name, fontSize=10.5,
                               leading=17, alignment=TA_LEFT, spaceAfter=7),
    }
    story: list = []
    used: set[int] = set()
    fig_no = 0
    for heading, body in _split_sections(report.replace("\r\n", "\n").split("\n")):
        _render_lines(body, story, styles, font_name)
        for spec in charts or []:
            if id(spec) in used:
                continue
            target = str(spec.get("章节") or "")
            if heading and target and (target == heading or target in heading or heading in target):
                fig_no += 1
                drawing = draw_chart({**spec, "序号": fig_no}, font_name)
                used.add(id(spec))
                if drawing:
                    story.extend([Spacer(1, 5), drawing, Spacer(1, 8)])

    leftovers = [spec for spec in (charts or []) if id(spec) not in used]
    for spec in leftovers:  # 章节名对不上的图放到文末，不丢图
        fig_no += 1
        drawing = draw_chart({**spec, "序号": fig_no}, font_name)
        if drawing:
            story.extend([Spacer(1, 5), drawing, Spacer(1, 8)])

    while story and isinstance(story[-1], Spacer):  # 尾部 Spacer 溢出会多出一张空白页
        story.pop()

    doc = SimpleDocTemplate(
        str(output), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
        topMargin=16 * mm, bottomMargin=16 * mm, title="见微知著企业年报经营分析报告",
        author="见微知著",
    )
    doc.build(story)
    return output


def export_report_pdf_with_retry(report: str, output_path: str | Path, on_retry=None,
                                 charts: list[dict] | None = None) -> Path:
    """Retry temporary file-system failures while keeping the generated report text."""
    for attempt in range(1, 4):
        try:
            return export_report_pdf(report, output_path, charts)
        except OSError as exc:
            if attempt == 3:
                raise RuntimeError("PDF 导出失败，已自动重试两次，请检查输出目录后重新生成。") from exc
            if on_retry:
                on_retry(attempt + 1, 3)
            time.sleep(attempt)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("report")
    parser.add_argument("output")
    args = parser.parse_args()
    export_report_pdf(Path(args.report).read_text(encoding="utf-8"), args.output)
    print(args.output)
