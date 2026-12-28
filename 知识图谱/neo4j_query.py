"""Agent 的 Neo4j 数据入口。运行时研究数据只来自 Neo4j。"""
from __future__ import annotations
import os, re
from collections import defaultdict
from decimal import Decimal
from typing import Any
from neo4j import GraphDatabase

METRIC_TERMS = {
    "营业收入": ("营业收入",), "营业总收入": ("营业总收入",), "主营业务收入": ("主营业务收入",),
    "归母净利润": ("归母净利润", "归属于母公司所有者的净利润", "归属于母公司股东的净利润",
                  "归属于上市公司股东的净利润"),
    "扣非净利润": ("扣非净利润", "扣除非经常性损益后的净利润", "扣除非经常性损益的净利润",
                  "扣除非经常性损益后净利润"), "利润总额": ("利润总额",),
    "经营活动现金流净额": ("经营活动现金流净额", "经营活动产生的现金流量净额"),
    "总资产": ("总资产", "资产总计"), "归母净资产": ("归母净资产", "归属于母公司所有者权益"),
    "基本每股收益": ("基本每股收益",), "稀释每股收益": ("稀释每股收益",),
    "加权平均净资产收益率": ("加权平均净资产收益率",),
    "扣非加权平均净资产收益率": ("扣非加权平均净资产收益率",),
}

MONEY_UNITS = {"元": 1, "千元": 1000, "万元": 10_000, "百万元": 1_000_000, "亿元": 100_000_000}
UNIT_BY_NAME = (("亿元", 100_000_000), ("百万元", 1_000_000), ("万元", 10_000), ("千元", 1000), ("元", 1))

# 只保留合并报表口径。母公司单体表、分部/分地区/分产品表、季度表都不是公司年度合并数。
# 注意 "归属于母公司所有者权益" / "归属于母公司股东的净利润" 是合并口径，不能误杀。
REJECT_CONTEXT = re.compile(
    r"(?<!归属于)母公司|单体报表|本部报表|"
    r"分部|分地区|分产品|分行业|按地区|按产品|按行业|主营业务分|"
    r"季度|半年度|月度|第一季度|第二季度|第三季度|第四季度|"
    # 列名点名了某个法人主体（如 "…_四川长虹集团财务有限公司"），是子公司或关联方口径
    r"有限公司|股份有限|集团财务|子公司"
)
# 列项目写成"比上年增减/变动"的是变动量，不是指标水平值，任何指标都不该取。
CHANGE_CONTEXT = re.compile(r"比上年|比上期|增减|变动|涨幅|降幅")
# 金额类指标下，带这些字样的列是比率/变动，不是金额。
NON_AMOUNT_CONTEXT = re.compile(r"占.{0,6}比例|占比|变动比例|增减|比重|毛利率")
# 合并报表的年度金额不可能低于 100 万元；低于此值说明列绑定错了。
MONEY_FLOOR = Decimal(1_000_000)
# 只对规模类指标做量级体检：净利润、现金流可以合法地接近零或为负，放进来会全是误报。
AUDIT_METRICS = {"营业收入", "营业总收入", "主营业务收入", "总资产", "归母净资产"}


def _row_context(row: dict[str, Any]) -> str:
    """参与口径判断的文本：表名、行项目、列项目、调整口径。"""
    return " | ".join(str(row.get(key) or "") for key in ("title", "row_label", "column_name", "header"))


def _unit_in_label(text: str) -> str | None:
    """从 "营业收入（千元）" 这类表名或行项目里读出披露单位。"""
    flat = re.sub(r"\s+", "", text or "")
    for name, _ in UNIT_BY_NAME:
        if f"（{name}）" in flat or f"({name})" in flat:
            return name
    return None


def _effective_unit(row: dict[str, Any]) -> tuple[str, str]:
    """返回 (计价单位, 单位来源)。

    图谱的 指标.单位 是挂在指标节点上的，同一指标存在多种披露单位时会被写成单一值，
    因此行项目/表名括号里的单位更可信；只有图谱单位缺失或写成 "元" 时才用行项目覆盖。
    """
    unit = (row.get("unit") or "").strip()
    # "%"、"元/股" 这类非金额单位是可靠的，不能被行项目里的括号单位覆盖。
    if unit and unit not in MONEY_UNITS:
        return unit, "图谱"
    label_unit = _unit_in_label(row.get("row_label") or "") or _unit_in_label(row.get("title") or "")
    if label_unit and (unit not in MONEY_UNITS or unit == "元"):
        return label_unit, "行项目"
    return unit, "图谱"


def _driver():
    password = os.environ.get("NEO4J_PASSWORD", "").strip()
    if not password:
        raise RuntimeError("未配置 Neo4j 密码。请在 Agent 窗口填写密码，或设置 NEO4J_PASSWORD。")
    return GraphDatabase.driver(os.environ.get("NEO4J_URI", "bolt://127.0.0.1:7687"),
                                auth=(os.environ.get("NEO4J_USERNAME", "neo4j"), password))

def _canonical_metric(name: str, value_kind: str, unit: str) -> str | None:
    text = re.sub(r"\s+", "", name or "")
    text = re.sub(r"[（(](?:人民币)?(?:亿元|百万元|万元|千元|元/股|元|%)[）)]$", "", text)
    if value_kind in {"同比增长率", "同比变动"}:
        return "营业收入同比增长率" if text == "营业收入" and unit == "%" else None
    if re.fullmatch(r"归属于.*股东的扣除非经常性损益(?:后|的)的?净利润", text):
        return "扣非净利润" if unit in MONEY_UNITS else None
    for metric, terms in METRIC_TERMS.items():
        if text not in terms:
            continue
        expected_units = ("%",) if metric.endswith("收益率") else ("元/股",) if metric.endswith("每股收益") else MONEY_UNITS
        if unit in expected_units and value_kind not in {"比率变动", "占比", "百分点"}:
            return metric
    return None

def _field_metric(field: str):
    metric, sep, year = field.rpartition("_")
    return (metric, int(year)) if sep and year.isdigit() else None

def _candidate_terms(metrics):
    terms = []
    for metric in metrics:
        if metric == "营业收入同比增长率":
            terms.append("营业收入")
        else:
            terms.extend(METRIC_TERMS.get(metric, (metric,)))
    return list(dict.fromkeys(terms))

def graph_catalog() -> dict[str, Any]:
    query = """
    MATCH (d:数据版本 {唯一键:'verified-coordinate-tables'}),
          (c:公司)-[:包含指标]->(m:指标)-[:包含年份]->(y:指标年份)
          -[:记录数值]->(v:数值)-[:来源于年报]->(r:年报)
    WHERE d.指标图谱就绪=true AND m.导入编号=d.当前导入编号 AND y.导入编号=d.当前导入编号
      AND v.导入编号=d.当前导入编号 AND y.年份 <= r.年份
    RETURN DISTINCT c.证券代码 AS code,c.名称 AS company,m.名称 AS metric_name,
           m.数值类型 AS value_kind,m.单位 AS unit,y.年份 AS year
    """
    with _driver() as driver, driver.session(database=os.environ.get("NEO4J_DATABASE", "neo4j")) as session:
        rows = session.run(query).data()
    companies, fields = {}, set()
    for row in rows:
        companies[row["code"]] = row["company"]
        metric = _canonical_metric(row["metric_name"], row["value_kind"], row["unit"])
        if metric: fields.add(f"{metric}_{row['year']}")
    return {"公司": sorted(companies.values()), "公司代码": companies, "字段": sorted(fields), "来源": "Neo4j"}

def _rows_query() -> str:
    return """
    MATCH (d:数据版本 {唯一键:'verified-coordinate-tables'}),
          (c:公司)-[:包含指标]->(m:指标)-[:包含年份]->(y:指标年份)
          -[:记录数值]->(v:数值)-[:来源于年报]->(r:年报)
    WHERE d.指标图谱就绪=true AND m.导入编号=d.当前导入编号 AND y.导入编号=d.当前导入编号
      AND v.导入编号=d.当前导入编号 AND ($companies=[] OR c.名称 IN $companies)
      AND y.年份 IN $years AND y.年份 <= r.年份
      AND any(term IN $terms WHERE m.名称 CONTAINS term)
    OPTIONAL MATCH (g:行业分类)-[:包含公司]->(c)
    RETURN c.证券代码 AS code,c.名称 AS company,m.名称 AS metric_name,
           m.数值类型 AS value_kind,m.单位 AS unit,y.年份 AS year,v.数值文本 AS value_text,
           v.报告年份 AS report_year,r.年份 AS report_report_year,v.PDF页序 AS pdf_page,
           v.来源文件 AS source_file,v.行项目 AS row_label,v.列项目 AS column_name,v.唯一键 AS value_key,
           m.表格标题 AS title,m.列指标 AS header,g.名称 AS category
    """

def _magnitude_audit(wide: dict[str, dict], fields: list[str], threshold: float = 100.0) -> dict[str, Any]:
    """同一字段内做量级体检，抓单位错标（差 10^n 倍）这类靠口径过滤抓不到的问题。"""
    issues = []
    for field in fields:
        metric = field.rsplit("_", 1)[0]
        if metric not in AUDIT_METRICS:
            continue
        values = [(name, abs(record[field])) for name, record in wide.items()
                  if isinstance(record.get(field), (int, float)) and record[field]]
        if len(values) < 3:
            continue
        ordered = sorted(value for _, value in values)
        median = ordered[len(ordered) // 2]
        if median <= 0:
            continue
        for name, value in values:
            ratio = value / median
            if ratio >= threshold or ratio <= 1 / threshold:
                issues.append({"公司名": name, "字段": field, "数值": value, "同字段中位数": median,
                               "偏离倍数": round(ratio, 2),
                               "说明": "与同字段中位数相差两个数量级以上，优先怀疑单位或列绑定错误"})
    return {"状态": "通过" if not issues else "存在量级异常", "异常": issues}


def metric_semantics() -> list[dict[str, Any]]:
    """语义层：指标定义按分类归组，带派生依赖。语义层未导入时返回空列表。"""
    query = """
    MATCH (d:指标定义)-[:属于]->(g:指标分类)
    OPTIONAL MATCH (d)-[dep:依赖]->(x:指标定义)
    RETURN g.名称 AS 分类, d.名称 AS 指标, d.单位 AS 单位, d.方向 AS 方向,
           coalesce(d.是否派生, false) AS 派生, d.口径 AS 口径,
           collect(CASE WHEN x IS NULL THEN null ELSE x.名称 + '(' + coalesce(dep.角色, '') + ')' END) AS 依赖
    ORDER BY 分类, 指标
    """
    with _driver() as driver, driver.session(database=os.environ.get("NEO4J_DATABASE", "neo4j")) as session:
        rows = session.run(query).data()
    return [{**row, "依赖": [item for item in row["依赖"] if item]} for row in rows]


def peer_companies(company: str) -> dict[str, Any]:
    """语义层：同业可比公司（同行业分类 + 同规模档）。没有语义层时回退到同行业分类。"""
    with _driver() as driver, driver.session(database=os.environ.get("NEO4J_DATABASE", "neo4j")) as session:
        sized = session.run(
            """
            MATCH (c:公司 {名称:$company})-[r:规模相近]->(p:公司)
            RETURN p.名称 AS 名称, r.规模档 AS 规模档, '同行业同规模档' AS 依据
            ORDER BY 名称
            """, company=company).data()
        if sized:
            return {"公司": company, "规模档": sized[0]["规模档"], "可比公司": [row["名称"] for row in sized], "依据": "同行业同规模档"}
        industry = session.run(
            """
            MATCH (g:行业分类)-[:包含公司]->(c:公司 {名称:$company})
            MATCH (g)-[:包含公司]->(p:公司)
            WHERE p.证券代码 <> c.证券代码
            RETURN p.名称 AS 名称 ORDER BY 名称
            """, company=company).data()
        return {"公司": company, "规模档": None, "可比公司": [row["名称"] for row in industry], "依据": "同行业分类"}


def derivation_status(metric: str, year: int, available_fields: list[str]) -> dict[str, Any]:
    """语义层：派生指标需要哪些基础指标，当前数据是否齐全。"""
    with _driver() as driver, driver.session(database=os.environ.get("NEO4J_DATABASE", "neo4j")) as session:
        rows = session.run(
            """
            MATCH (d:指标定义 {名称:$metric})-[r:依赖]->(x:指标定义)
            RETURN x.名称 AS 指标, r.角色 AS 角色
            """, metric=metric).data()
    required = [row["指标"] for row in rows]
    missing = [name for name in required if f"{name}_{year}" not in available_fields]
    return {"派生指标": metric, "年份": year, "依赖": rows, "缺失依赖": missing,
            "可计算": bool(required) and not missing}


def query_graph_records(fields: list[str], companies: list[str] | None = None,
                        *, include_disclosures: bool = False) -> dict[str, Any]:
    requested = [_field_metric(field) for field in fields]
    requested = [item for item in requested if item]
    requested_map = {(metric, year): f"{metric}_{year}" for metric, year in requested}
    if not requested_map: return {"状态":"字段缺失","缺失字段":fields,"数据":[],"数值来源":[]}
    years = sorted({year for _, year in requested})
    with _driver() as driver, driver.session(database=os.environ.get("NEO4J_DATABASE", "neo4j")) as session:
        raw = session.run(_rows_query(), companies=list(companies or []), years=years,
                          terms=_candidate_terms([metric for metric, _ in requested])).data()
    candidates = []
    rejected = {"母公司或分部口径": 0, "变动列当水平值": 0, "比率列混入金额": 0, "金额量级异常": 0}
    for row in raw:
        metric = _canonical_metric(row["metric_name"], row["value_kind"], row["unit"])
        if (metric, row["year"]) not in requested_map: continue
        try: number = Decimal(str(row["value_text"]))
        except Exception: continue
        if not number.is_finite():
            continue
        context = _row_context(row)
        if REJECT_CONTEXT.search(context):
            rejected["母公司或分部口径"] += 1
            continue
        if row["header"] in {"公司", "本公司"}:
            continue
        # 同比指标的数值本来就写在"本年比上年增减"列里，不能按变动列排除。
        is_change_metric = metric.endswith("同比增长率") or metric.endswith("同比变动")
        if not is_change_metric and CHANGE_CONTEXT.search(f"{row.get('column_name') or ''} | {row.get('header') or ''}"):
            rejected["变动列当水平值"] += 1
            continue
        unit, unit_source = _effective_unit(row)
        amount = number * MONEY_UNITS.get(unit, 1)
        if unit in MONEY_UNITS:
            if NON_AMOUNT_CONTEXT.search(context):
                rejected["比率列混入金额"] += 1
                continue
            if abs(amount) < MONEY_FLOOR:
                rejected["金额量级异常"] += 1
                continue
        candidates.append({**row, "metric": metric, "field": requested_map[(metric, row["year"])],
                           "number": number, "unit": unit, "unit_source": unit_source, "amount": amount})
    grouped = defaultdict(list)
    for row in candidates: grouped[(row["code"], row["field"])].append(row)
    selected = []
    for group in grouped.values():
        # 口径优先级：同年年报披露 > 主要会计数据表 > 未调整口径 > 最早披露（与核验长表一致）
        group.sort(key=lambda row: (
            (row["report_report_year"] or 0) == row["year"],
            bool(re.search(r"主要会计数据|主要财务指标", row["title"] or "")),
            "调整前" not in (row["header"] or ""),
            -(row["report_report_year"] or 0),
            row["value_key"],
        ), reverse=True)
        selected.append(group[0])
    wide = {}
    for row in selected:
        number = row["amount"]
        record = wide.setdefault(row["company"], {"公司名": row["company"], "分类": row["category"]})
        record[row["field"]] = int(number) if number == number.to_integral_value() else float(number)
    missing = [field for field in fields if not any(record.get(field) is not None for record in wide.values())]
    evidence = [{"证券代码":r["code"],"公司名":r["company"],"指标":r["metric"],"年份":r["year"],"数值":str(r["number"]),
                 "单位":r["unit"],"单位来源":r["unit_source"],"数值类别":r["value_kind"],
                 "来源年报":r["report_year"] or r["report_report_year"],
                 "PDF页序":r["pdf_page"],"来源文件":r["source_file"],"原表行项目":r["row_label"],"原表列名":r["column_name"],
                 "调整口径":r["header"], "分析数值":str(r["amount"]),
                 "分析单位":"元" if r["unit"] in MONEY_UNITS else r["unit"]} for r in selected]
    audit = _magnitude_audit(wide, fields)
    disclosures = []
    if include_disclosures:
        for row in candidates:
            disclosures.append({"公司名": row["company"], "指标": row["metric"], "数据年份": row["year"],
                                "来源年报": row["report_report_year"], "PDF页序": row["pdf_page"],
                                "数值": str(row["number"]), "单位": row["unit"], "调整口径": row["header"],
                                "分析数值": str(row["amount"])})
    return {"状态":"成功" if not missing else "部分成功","数据源":"Neo4j","公司字段":"公司名",
            "字段":["公司名",*fields],"请求公司":list(companies or []),"缺失字段":missing,"行数":len(wide),
            "数据":list(wide.values()),"数值来源":evidence,"披露记录":disclosures,
            "口径校验":audit,"口径过滤":{"剔除行数":rejected,"候选行数":len(candidates)},
            "图谱路径":"公司 → 指标 → 指标年份 → 数值"}

def stats() -> dict[str, Any]:
    with _driver() as driver, driver.session(database=os.environ.get("NEO4J_DATABASE","neo4j")) as session:
        return {"节点":session.run("MATCH (n) UNWIND labels(n) AS label RETURN label,count(n) AS count ORDER BY label").data(),
                "关系":session.run("MATCH ()-[r]->() RETURN type(r) AS relation,count(r) AS count ORDER BY relation").data()}

def health() -> dict[str, Any]:
    with _driver() as driver, driver.session(database=os.environ.get("NEO4J_DATABASE","neo4j")) as session:
        return {"状态":"成功" if session.run("RETURN 1 AS ok").single()["ok"] == 1 else "失败"}

