"""年报表格抽取 v6：156 份中文年报 → 纯数字单元格 → 五段式数据名去重。

数据名 = 公司 ｜ 标准指标 ｜ 年份 ｜ 维度 ｜ 口径
只保留纯阿拉伯数字单元格（含千分位、负号、括号负数、百分号）。

关键实现：
1. 合并表头横向补齐（年份常只写在最左一格）
2. 表名跳过页眉页脚（"XX年年度报告"、页码）
3. 单位三级取：页面"单位：" > 表头括号 > 行项目括号
4. 口径：表名含母公司→母公司，其余→合并
5. 维度：分产品/分地区/分行业的分组行 → 子项名，否则"全公司"

用法：
    py 数据收集/年报表格抽取_v6.py --pilot 3          # 试跑 3 份，看质量
    py 数据收集/年报表格抽取_v6.py --workers 4         # 全量
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
PDF_ROOT = ROOT / "公司年报"
SUPPLEMENT = ROOT / "数据收集" / "完整年报补件"
OUT = ROOT / "数据收集" / "年报表格_v6"

CJK = re.compile(r"[\u4e00-\u9fff]")
NUMBER = re.compile(r"^[（(]?-?\d[\d,]*(?:\.\d+)?[)）]?%?$")
YEAR = re.compile(r"(20\d{2})")
UNIT_DECL = re.compile(r"(?:金额)?单位\s*[:：]\s*(?:人民币)?\s*(千元|万元|百万元|亿元|元|元/股|%)")
UNIT_PAREN = re.compile(r"[（(](千元|万元|百万元|亿元|元/股|元|%)[）)]")
NOISE = re.compile(r"电话|传真|邮箱|电子信箱|网址|邮编|地址|身份证|账号|注册号|联系|序号|行次")
GROUP = re.compile(r"^(?:按|分)(行业|产品|地区|区域|业务|渠道|销售模式|客户|市场)")
HEADER_NOISE = re.compile(r"^\s*(?:\d{4}\s*年?年度报告|年度报告|第[一二三四五六七八九十]+节.*|\d+|公司是否.*|.*是否需.*|.*是否适用.*|适用|不适用)\s*$")
ENTITY = re.compile(r"有限公司|股份有限|集团|子公司|分公司")

# 标准指标：名称 -> 可接受写法（已去空格与括号）
METRICS: dict[str, tuple[str, ...]] = {
    "营业收入": ("营业收入", "营业总收入"),
    "营业成本": ("营业成本",),
    "税金及附加": ("税金及附加",),
    "销售费用": ("销售费用",),
    "管理费用": ("管理费用",),
    "研发费用": ("研发费用",),
    "财务费用": ("财务费用",),
    "其他收益": ("其他收益",),
    "投资收益": ("投资收益",),
    "营业利润": ("营业利润",),
    "利润总额": ("利润总额",),
    "所得税费用": ("所得税费用",),
    "净利润": ("净利润",),
    "归属于母公司股东的净利润": ("归属于母公司股东的净利润", "归属于上市公司股东的净利润"),
    "扣除非经常性损益的净利润": ("扣除非经常性损益的净利润", "扣除非经常性损益后净利润"),
    "基本每股收益": ("基本每股收益",),
    "稀释每股收益": ("稀释每股收益",),
    "加权平均净资产收益率": ("加权平均净资产收益率",),
    "货币资金": ("货币资金",),
    "应收账款": ("应收账款",),
    "应收票据": ("应收票据",),
    "预付款项": ("预付款项",),
    "其他应收款": ("其他应收款",),
    "存货": ("存货",),
    "流动资产合计": ("流动资产合计",),
    "固定资产": ("固定资产",),
    "在建工程": ("在建工程",),
    "使用权资产": ("使用权资产",),
    "无形资产": ("无形资产",),
    "商誉": ("商誉",),
    "非流动资产合计": ("非流动资产合计",),
    "资产总计": ("资产总计", "总资产"),
    "短期借款": ("短期借款",),
    "应付账款": ("应付账款",),
    "合同负债": ("合同负债",),
    "流动负债合计": ("流动负债合计",),
    "长期借款": ("长期借款",),
    "负债合计": ("负债合计",),
    "归属于母公司所有者权益合计": ("归属于母公司所有者权益合计", "归属于母公司股东权益合计",
                                    "归属于上市公司股东的所有者权益", "归属于上市公司股东的净资产"),
    "所有者权益合计": ("所有者权益合计", "股东权益合计"),
    "经营活动产生的现金流量净额": ("经营活动产生的现金流量净额", "经营活动现金流净额"),
    "投资活动产生的现金流量净额": ("投资活动产生的现金流量净额",),
    "筹资活动产生的现金流量净额": ("筹资活动产生的现金流量净额",),
    "销售商品提供劳务收到的现金": ("销售商品提供劳务收到的现金",),
    "购建固定资产无形资产支付的现金": ("购建固定资产无形资产和其他长期资产支付的现金",
                                        "购建固定资产无形资产和其他长期资产所支付的现金"),
    "现金及现金等价物净增加额": ("现金及现金等价物净增加额",),
    "期末现金及现金等价物余额": ("期末现金及现金等价物余额",),
}

BAD_LABEL = re.compile(r"扣除|增长率|同比|变动|占比|比重|其中|小计|减：|加：|比例|附注")
BAD_COLUMN = re.compile(r"同比|增减|变动|占比|比重|比例|上年同期数|期初余额|年初余额")


def flat(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def strip_unit(text: str) -> str:
    return re.sub(r"[（(][^）)]*[）)]", "", text)


DICT_PATH = ROOT / "数据收集" / "指标词典_100.json"
NOTE_TAIL = re.compile(r"[（(][^）)]*(?:号填列|以\"|以“|亏损|损失)[^）)]*[）)]")
PREFIX = re.compile(r"^(?:[一二三四五六七八九十]+[、.]|\d+[、.]|[（(]\d+[）)]|[（(][一二三四五六七八九十]+[）)])\s*")
REF_TAIL = re.compile(r"[一二三四五六七八九十]+[、.．]\s*\d+(?:[、.]\d+)*$|注\s*\d+$")
UNIT_PAREN = re.compile(r"[（(]\s*(?:人民币)?(千元|万元|百万元|亿元|元/股|元|%)\s*[）)]")

_DICT = json.loads(DICT_PATH.read_text(encoding="utf-8"))
_ALIAS = {}
for _name, _info in _DICT.items():
    for _alias in _info.get("别名", [_name]):
        _ALIAS[re.sub(r"\s+", "", _alias)] = _name


def normalize_label(text: str) -> str:
    value = NOTE_TAIL.sub("", PREFIX.sub("", flat(text)))
    value = re.sub(r"^(其中|减|加)[:：]", "", value)
    value = REF_TAIL.sub("", value)
    value = UNIT_PAREN.sub("", value)
    return value.replace("：", "").replace(":", "").strip()


def match_metric(label: str) -> str:
    name = normalize_label(label)
    if not name or BAD_LABEL.search(name):
        return ""
    if name in _ALIAS:
        return _ALIAS[name]
    for alias, standard in _ALIAS.items():
        if len(name) <= len(alias) + 3 and name.startswith(alias):
            return standard
    return ""


def parse_number(text: str) -> str:
    raw = flat(text)
    if not raw or not NUMBER.match(raw):
        return ""
    negative = raw.startswith("(") or raw.startswith("（")
    value = raw.strip("()（）%")
    if negative:
        value = "-" + value
    try:
        float(value.replace(",", ""))
    except ValueError:
        return ""
    return value.replace(",", "")


TITLE_HINT = re.compile(r"表|数据|指标|构成|情况|明细|变动|分析|说明|摘要")
TITLE_NOISE = re.compile(r"^\s*$|单位\s*[:：]|年度报告|第\s*\d+\s*节|√|□|适用|不适用|是否|^\(?\d+\)?$|\.{3,}")
HEADER_LINE = re.compile(r"^\s*(?:[\u4e00-\u9fff]{2,12}(?:股份有限公司|有限公司|集团))?\s*$")


def table_title(page, top: float) -> tuple[str, str]:
    """向上扫描全部文本块，跳过页眉/单位声明/勾选行，命中原标题特征才采用。"""
    height = page.rect.height
    blocks = [(b[1], b[3], flat(b[4])) for b in page.get_text("blocks")]
    candidates = sorted([b for b in blocks if b[1] <= top + 2], key=lambda x: -x[0])
    for y0, y1, text in candidates:
        if len(text) < 4 or not CJK.search(text):
            continue
        if y0 < 40 or y1 > height - 40:            # 页眉页脚
            continue
        if TITLE_NOISE.search(text):                # 单位声明 / 勾选行 / 页码 / 目录
            continue
        if HEADER_LINE.match(text) and len(text) <= 14 and not TITLE_HINT.search(text):
            continue                                # 公司名单独成行
        if TITLE_HINT.search(text) or len(text) >= 8:
            return text[:60], "标题"
    return "", ""


def fingerprint(grid: list[list[str]]) -> tuple[str, str]:
    """标题失效时用行项目指纹判定表种与口径。"""
    body = " ".join(flat(cell) for row in grid[:60] for cell in row[:2])
    if re.search(r"经营活动产生的现金流量净额", body):
        kind = "现金流量表"
    elif re.search(r"资产总计|负债合计", body):
        kind = "资产负债表"
    elif re.search(r"营业成本|净利润|营业收入", body):
        kind = "利润表"
    else:
        kind = ""
    return kind, "指纹"


def page_unit(page, top: float) -> str:
    """单位声明优先取表格上方最近的，其次取全页第一处。"""
    blocks = [(b[1], flat(b[4])) for b in page.get_text("blocks") if b[3] <= top + 4]
    blocks.sort(reverse=True)
    for _, text in blocks:
        match = UNIT_DECL.search(text)
        if match:
            return match.group(1)
    match = UNIT_DECL.search(flat(page.get_text("text")))
    return match.group(1) if match else ""


def fill_right(cells: list[str]) -> list[str]:
    """合并表头：空单元格继承左边一格（年份常只写在最左）。"""
    out, last = [], ""
    for cell in cells:
        text = flat(cell)
        if text:
            last = text
        out.append(last)
    return out


def column_boxes(table) -> list[list[str]]:
    boxes = []
    for row in table.rows:
        boxes.append(["" if not cell else f"[{cell[0]:.2f}, {cell[1]:.2f}, {cell[2]:.2f}, {cell[3]:.2f}]"
                      for cell in row.cells])
    return boxes


def extract_table(page, table, code, company, report_year, page_no, source) -> list[dict]:
    grid = table.extract()
    if not grid or len(grid) < 3:
        return []
    top = table.bbox[1]
    title, title_src = table_title(page, top)
    unit_decl = page_unit(page, top)
    if re.search(r"季度|半年", title):
        return []
    kind_fp, _ = fingerprint(grid)
    if not title and kind_fp:
        title = kind_fp

    first_data = len(grid)
    for i, row in enumerate(grid):
        if sum(1 for cell in row if cell and parse_number(cell)) >= 2:
            first_data = i
            break
    if first_data == 0 or first_data >= len(grid):
        return []

    width = max(len(row) for row in grid)
    # 行项目不一定在第 0 列：很多表第一列是空的（缩进列/序号列），取文字最多的前 3 列作为标签列
    scores = {}
    for j in range(min(3, width)):
        scores[j] = sum(1 for row in grid[first_data:]
                        if j < len(row) and row[j] and not parse_number(row[j]) and CJK.search(row[j] or ""))
    label_col = max(scores, key=scores.get) if scores else 0
    header_rows = [fill_right(list(row) + [""] * (width - len(row))) for row in grid[:first_data]]
    columns = []
    for j in range(width):
        parts = [row[j] for row in header_rows if j < len(row) and row[j]]
        columns.append(parts[-1] if parts else "")
    years, units, basis = [], [], []
    last_year, last_unit = "", ""
    for text in columns:
        match = YEAR.search(text)
        if match:
            last_year = match.group(1)
            last_basis = "表头年份"
        elif "期初" in text or "年初" in text or "上期" in text or "上年" in text:
            last_year = str(report_year - 1)
            last_basis = "期初推断"
        elif "本期" in text or "本年" in text or "期末" in text or "年末" in text:
            last_year = str(report_year)
            last_basis = "本期推断"
        else:
            last_year = str(report_year)
            last_basis = "按年报年份"
        years.append(last_year)
        basis.append(last_basis)
        found = UNIT_PAREN.search(text)
        if found:
            last_unit = found.group(1)
        units.append(last_unit or unit_decl)

    boxes = column_boxes(table)
    rows = []
    dimension = "全公司"
    for i in range(first_data, len(grid)):
        row = list(grid[i]) + [""] * (width - len(grid[i]))
        label = flat(row[label_col])
        if not label:
            continue
        group = GROUP.match(label)
        if group:
            dimension = label[:12]
            continue
        if len(label) > 60 or NOISE.search(label):
            continue
        metric = match_metric(label)
        if not metric:
            continue
        label_unit = UNIT_PAREN.search(label)
        label_unit = label_unit.group(1) if label_unit else ""
        for j in range(label_col + 1, width):
            value = parse_number(row[j])
            if not value:
                continue
            year = years[j] if j < len(years) else ""
            if not year or year not in {"2021", "2022", "2023", "2024", "2025"}:
                continue
            year_basis = basis[j] if j < len(basis) else ""
            column = columns[j] if j < len(columns) else ""
            if BAD_COLUMN.search(column):
                continue
            if re.search(r"有限公司|股份有限|分公司|子公司", column):
                continue
            adjust = "调整前" if "调整前" in column else "调整后" if "调整后" in column else ""
            unit = (units[j] if j < len(units) else "") or label_unit
            if not unit:
                unit = "元/股" if "每股收益" in metric else "%" if "收益率" in metric else ""
            rows.append({
                "证券代码": code,
                "公司名": company,
                "标准指标": metric,
                "年份": year,
                "维度": dimension,
                "口径": "母公司" if re.search(r"母公司", title + column) else "合并",
                "数值": value,
                "单位": unit,
                "调整状态": adjust,
                "年份依据": year_basis,
                "原行项目": label[:60],
                "原列项目": column[:50],
                "表格标题": title[:60],
                "PDF页序": page_no,
                "单元格坐标": boxes[i][j] if i < len(boxes) and j < len(boxes[i]) else "",
                "来源文件": source,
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
                tables = []
            if not tables:
                # 无框线表格：改用文本布局策略重试
                try:
                    tables = page.find_tables(strategy="text").tables
                except Exception:
                    tables = []
            for table in tables:
                rows.extend(extract_table(page, table, code, company, year, page_no, str(path)))
    finally:
        doc.close()
    OUT.mkdir(parents=True, exist_ok=True)
    target = OUT / f"{code}_{company}_{year}.csv"
    fields = ["证券代码", "公司名", "标准指标", "年份", "维度", "口径", "数值", "单位",
              "原行项目", "原列项目", "表格标题", "调整状态", "年份依据", "PDF页序", "单元格坐标", "来源文件"]
    with target.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    stats = Counter(row["标准指标"] for row in rows)
    return {"文件": path.name, "行数": len(rows), "指标数": len(stats), "错误": ""}


def pick_sources() -> list[Path]:
    """补件优先：同名文件用补件里的中文版。"""
    supplements = {path.name: path for path in SUPPLEMENT.glob("*.pdf")}
    files = []
    for path in sorted(PDF_ROOT.rglob("*.pdf")):
        files.append(supplements.get(path.name, path))
    return files


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pilot", type=int, default=0)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--code", action="append", default=[])
    args = parser.parse_args()
    files = pick_sources()
    if args.code:
        files = [path for path in files if path.name[:6] in set(args.code)]
    if args.pilot:
        files = files[:args.pilot]
    print(f"待处理 {len(files)} 份（补件优先）")
    total = 0
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(process, path): path for path in files}
        for done, future in enumerate(as_completed(futures), 1):
            result = future.result()
            total += result["行数"]
            print(f"[{done}/{len(files)}] {result['文件'][:38]:<40}{result['行数']:>6} 行  "
                  f"{result['指标数']:>3} 个指标 {result['错误']}", flush=True)
    print(f"\n合计 {total:,} 行，输出目录 {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
