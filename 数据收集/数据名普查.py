"""数据名普查：把 156 份年报里的每一个数字格都登记下来（不做指标筛选）。

产出一份"原始数据名清单"，用于横向统计哪些数据名跨年报重复出现，
再据此挑出词典规模，避免手工拍脑袋定科目。

输出：
    数据收集/数据名普查/逐年/   {代码}_{公司}_{年}.csv   每份年报的数字格清单
    数据收集/数据名普查/汇总.csv                          全部数字格合并

用法：
    py 数据收集/数据名普查.py --pilot 3
    py 数据收集/数据名普查.py --workers 4
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
PDF_ROOT = ROOT / "公司年报"
SUPPLEMENT = ROOT / "数据收集" / "完整年报补件"
OUT = ROOT / "数据收集" / "数据名普查"

CJK = re.compile(r"[\u4e00-\u9fff]")
NUMBER = re.compile(r"^[（(]?-?\d[\d,]*(?:\.\d+)?[)）]?%?$")
YEAR = re.compile(r"(20\d{2})")
UNIT_PAREN = re.compile(r"[（(](千元|万元|百万元|亿元|元/股|元|%)[）)]")
NOISE = re.compile(r"电话|传真|邮箱|电子信箱|网址|邮编|地址|身份证|账号|注册号|联系")
HEADER_NOISE = re.compile(r"^\s*(?:\d{4}\s*年?年度报告|年度报告|第[一二三四五六七八九十]+节.*|\d+|公司是否.*|.*是否需.*|.*是否适用.*|适用|不适用)\s*$")
FIELDS = ["证券代码", "公司名", "报告年份", "行项目", "列项目", "数值", "单位", "数据年份",
          "调整状态", "PDF页序", "表格标题", "单元格坐标"]


def flat(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def number(text: str) -> str:
    raw = flat(text)
    if not raw or not NUMBER.match(raw):
        return ""
    value = raw.strip("()（）%")
    if raw.startswith(("(", "（")):
        value = "-" + value
    try:
        float(value.replace(",", ""))
    except ValueError:
        return ""
    return value.replace(",", "")


def title_of(page, top: float) -> str:
    blocks = [(b[1], flat(b[4])) for b in page.get_text("blocks") if b[3] < top + 3 and b[1] > top - 160]
    blocks.sort(reverse=True)
    for _, text in blocks:
        if len(text) >= 4 and CJK.search(text) and not HEADER_NOISE.match(text):
            return text[:60]
    return ""


def scan_table(page, table, code, company, report_year, page_no) -> list[dict]:
    grid = table.extract()
    if not grid or len(grid) < 3:
        return []
    width = max(len(row) for row in grid)
    first_data = len(grid)
    for i, row in enumerate(grid):
        if sum(1 for cell in row if cell and number(cell)) >= 2:
            first_data = i
            break
    if first_data == 0:
        first_data = 1

    scores = {}
    for j in range(min(3, width)):
        scores[j] = sum(1 for row in grid[first_data:]
                        if j < len(row) and row[j] and not number(row[j]) and CJK.search(row[j] or ""))
    label_col = max(scores, key=scores.get) if scores else 0

    headers = []
    for j in range(width):
        parts = [flat(grid[i][j]) for i in range(first_data) if i < len(grid) and j < len(grid[i]) and grid[i][j]]
        headers.append(parts[-1] if parts else "")
    years, last = [], ""
    for text in headers:
        match = YEAR.search(text)
        if match:
            last = match.group(1)
        elif "本期" in text or "本年" in text:
            last = str(report_year)
        elif "上期" in text or "上年" in text:
            last = str(report_year - 1)
        years.append(last)

    boxes = []
    for row in table.rows:
        boxes.append([f"[{c[0]:.1f},{c[1]:.1f},{c[2]:.1f},{c[3]:.1f}]" if c else "" for c in row.cells])

    title = title_of(page, table.bbox[1])
    rows = []
    for i in range(first_data, len(grid)):
        row = list(grid[i]) + [""] * (width - len(grid[i]))
        label = flat(row[label_col])
        if not label or len(label) > 40 or NOISE.search(label):
            continue
        for j in range(label_col + 1, width):
            value = number(row[j])
            if not value:
                continue
            unit = UNIT_PAREN.search(headers[j] if j < len(headers) else "")
            rows.append({
                "证券代码": code,
                "公司名": company,
                "报告年份": report_year,
                "行项目": label,
                "列项目": headers[j][:40] if j < len(headers) else "",
                "数值": value,
                "单位": unit.group(1) if unit else "",
                "数据年份": years[j] if j < len(years) else "",
                "调整状态": "调整前" if "调整前" in (headers[j] if j < len(headers) else "")
                           else "调整后" if "调整后" in (headers[j] if j < len(headers) else "") else "",
                "PDF页序": page_no,
                "表格标题": title,
                "单元格坐标": boxes[i][j] if i < len(boxes) and j < len(boxes[i]) else "",
            })
    return rows


def process(path: Path) -> dict:
    match = re.match(r"(\d{6})_(.+?)_(20\d{2})年", path.name)
    if not match:
        return {"文件": path.name, "行数": 0, "错误": "命名不符"}
    code, company, year = match.group(1), match.group(2), int(match.group(3))
    rows = []
    try:
        doc = pymupdf.open(path)
    except Exception as exc:
        return {"文件": path.name, "行数": 0, "错误": str(exc)[:50]}
    try:
        for page_no, page in enumerate(doc, 1):
            if not CJK.search(page.get_text("text")):
                continue
            try:
                tables = page.find_tables().tables
            except Exception:
                continue
            for table in tables:
                rows.extend(scan_table(page, table, code, company, year, page_no))
    finally:
        doc.close()
    target = OUT / "逐年"
    target.mkdir(parents=True, exist_ok=True)
    with (target / f"{code}_{company}_{year}.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return {"文件": path.name, "行数": len(rows), "错误": ""}


def pick_sources() -> list[Path]:
    supplements = {path.name: path for path in SUPPLEMENT.glob("*.pdf")}
    return [supplements.get(path.name, path) for path in sorted(PDF_ROOT.rglob("*.pdf"))]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pilot", type=int, default=0)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    files = pick_sources()
    if args.pilot:
        files = files[:args.pilot]
    print(f"普查 {len(files)} 份")
    total = 0
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(process, path): path for path in files}
        for done, future in enumerate(as_completed(futures), 1):
            result = future.result()
            total += result["行数"]
            print(f"[{done}/{len(files)}] {result['文件'][:36]:<38}{result['行数']:>6} 个数字格 {result['错误']}",
                  flush=True)
    print(f"\n合计 {total:,} 个数字格，输出 {OUT / '逐年'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
