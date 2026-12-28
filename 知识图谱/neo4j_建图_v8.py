"""v8 建图：四层结构，让分析入口成为图上的实体。

    实体层   公司 -[:属于]-> 行业分类；公司 -[:规模相近]-> 公司
    数据层   数据点 -[:属于指标]-> 指标定义 -[:属于]-> 指标分类
             数据点 -[:来源于年报]-> 年报；-[:维度]-> 维度值
             指标定义 -[:依赖]-> 指标定义（公式，不存值）
    对比轴   公司年度 / 指标序列 / 指标年度 -[:包含]-> 数据点
             公司年度 -[:下一年]-> 公司年度
    知识层   分析任务 -[:需要指标]-> 指标定义；-[:适用工具]-> 分析工具

用法：
    py 知识图谱/neo4j_建图_v8.py --dry-run
    py 知识图谱/neo4j_建图_v8.py --write
    py 知识图谱/neo4j_建图_v8.py --drop
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

from dotenv import load_dotenv
from neo4j import GraphDatabase

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env")

from 指标命名 import SHORT_TO_GRAPH  # noqa: E402  (根目录口径表，需先修正 sys.path)

POINTS = ROOT / "数据收集" / "数据点" / "数据点.csv"
DICT = ROOT / "数据收集" / "数据名普查" / "指标词典_100.json"
TASKS = ROOT / "意图识别" / "复杂问题库" / "任务目录.json"
BATCH = 2000

CATEGORY = {
    "规模": ["营业收入", "营业总收入", "资产总计", "归属于母公司所有者权益合计", "所有者权益合计"],
    "盈利": ["营业成本", "税金及附加", "销售费用", "管理费用", "研发费用", "财务费用", "营业利润",
             "利润总额", "所得税费用", "净利润", "归属于上市公司股东的净利润", "扣除非经常性损益的净利润",
             "其他收益", "投资收益", "信用减值损失", "资产减值损失", "营业外收入", "营业外支出",
             "基本每股收益", "稀释每股收益", "利息收入", "利息费用", "综合收益总额"],
    "营运": ["应收账款", "应收票据", "预付款项", "其他应收款", "存货", "合同负债", "应付账款",
             "应付票据", "应付职工薪酬", "其他应付款", "流动资产合计", "流动负债合计",
             "非流动资产合计", "非流动负债合计", "负债合计", "货币资金", "应交税费"],
    "产能": ["固定资产", "在建工程", "使用权资产", "无形资产", "商誉", "长期待摊费用",
             "交易性金融资产", "其他流动资产", "其他流动负债", "其他非流动资产", "递延所得税资产",
             "递延所得税负债", "递延收益", "短期借款", "长期借款", "租赁负债", "应收款项融资",
             "一年内到期的非流动负债"],
    "现金流": ["经营活动产生的现金流量净额", "投资活动产生的现金流量净额", "筹资活动产生的现金流量净额",
               "现金及现金等价物净增加额", "销售商品、提供劳务收到的现金", "购买商品、接受劳务支付的现金",
               "收到的税费返还", "支付的各项税费"],
}
METRIC_CATEGORY = {m: cat for cat, items in CATEGORY.items() for m in items}

DERIVED = [
    ("净利率", "盈利", "归属于上市公司股东的净利润 / 营业收入"),
    ("毛利率", "盈利", "(营业收入 - 营业成本) / 营业收入"),
    ("费用率", "盈利", "(销售费用 + 管理费用 + 研发费用 + 财务费用) / 营业收入"),
    ("现金流收入比", "现金流", "经营活动产生的现金流量净额 / 营业收入"),
    ("资产负债率", "营运", "负债合计 / 资产总计"),
]

# 四类核心改名的唯一来源见根目录 指标命名.py；这里只补建图专用的口语叫法。
TASK_ALIAS = {
    **SHORT_TO_GRAPH,
    "净利润": "净利润",
    "ROE": "加权平均净资产收益率",
    "净资产收益率": "加权平均净资产收益率",
    "经营现金流": "经营活动产生的现金流量净额",
    "现金流": "经营活动产生的现金流量净额",
    "净资产": "归属于母公司所有者权益合计",
    "毛利率": "毛利率",
}

CONSTRAINTS = [
    "CREATE CONSTRAINT 数据点键 IF NOT EXISTS FOR (n:数据点) REQUIRE n.唯一键 IS UNIQUE",
    "CREATE CONSTRAINT 指标定义键 IF NOT EXISTS FOR (n:指标定义) REQUIRE n.唯一键 IS UNIQUE",
    "CREATE CONSTRAINT 公司代码 IF NOT EXISTS FOR (n:公司) REQUIRE n.证券代码 IS UNIQUE",
    "CREATE CONSTRAINT 公司年度键 IF NOT EXISTS FOR (n:公司年度) REQUIRE n.唯一键 IS UNIQUE",
    "CREATE CONSTRAINT 指标序列键 IF NOT EXISTS FOR (n:指标序列) REQUIRE n.唯一键 IS UNIQUE",
    "CREATE CONSTRAINT 指标年度键 IF NOT EXISTS FOR (n:指标年度) REQUIRE n.唯一键 IS UNIQUE",
    "CREATE CONSTRAINT 分析任务键 IF NOT EXISTS FOR (n:分析任务) REQUIRE n.任务ID IS UNIQUE",
    "CREATE CONSTRAINT 分析工具名 IF NOT EXISTS FOR (n:分析工具) REQUIRE n.名称 IS UNIQUE",
]


def load_points() -> list[dict]:
    with POINTS.open(encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def load_tasks() -> list[dict]:
    if not TASKS.is_file():
        return []
    data = json.loads(TASKS.read_text(encoding="utf-8"))
    return data if isinstance(data, list) else data.get("任务", [])


def build(rows: list[dict], tasks: list[dict]):
    points = []
    yearly = {}
    series = {}
    cross = {}
    for row in rows:
        code, metric, year, dim, scope = (row["证券代码"], row["标准指标"], row["年份"],
                                          row["维度"], row["口径"])
        key = "|".join([code, metric, year, dim, scope])
        points.append({
            "key": key, "code": code, "company": row["公司名"], "metric": metric,
            "year": int(year), "dimension": dim, "scope": scope,
            "value": row["数值"], "unit": row["单位"], "basis": row["年份依据"],
            "row_label": row["原行项目"][:80], "column_label": row["原列项目"][:60],
            "title": row["表格标题"][:80], "page": int(row["PDF页序"]) if row["PDF页序"].isdigit() else 0,
            "coords": row["单元格坐标"][:60], "source": row["来源文件"],
        })
        yearly[(code, year)] = {"key": f"{code}|{year}", "code": code,
                                "company": row["公司名"], "year": int(year)}
        series[(code, metric, scope)] = {"key": f"{code}|{metric}|{scope}", "code": code,
                                         "metric": metric, "scope": scope}
        cross[(metric, year, scope)] = {"key": f"{metric}|{year}|{scope}", "metric": metric,
                                        "year": int(year), "scope": scope}

    metrics = [{"name": name, "key": f"定义:{name}",
                "category": METRIC_CATEGORY.get(name, "其他")} for name in sorted({p["metric"] for p in points})]

    # 行业分类：从来源路径 公司年报/<分类>/<公司>/ 解析
    industry = {}
    for row in rows:
        parts = Path(row["来源文件"]).parts
        if "公司年报" in parts:
            index = parts.index("公司年报")
            if index + 2 < len(parts):
                industry[row["公司名"]] = parts[index + 1]
    # 规模档：按最新年度合并营业收入四分位
    revenue = {}
    for row in rows:
        if row["标准指标"] == "营业收入" and row["口径"] == "合并":
            try:
                revenue[row["公司名"]] = (int(row["年份"]), float(str(row["数值"]).replace(",", "")))
            except ValueError:
                pass
    ordered = sorted(revenue.items(), key=lambda kv: kv[1][1], reverse=True)
    tier = {}
    for index, (name, _) in enumerate(ordered):
        tier[name] = "千亿级" if index < max(1, len(ordered) // 4) else \
                     "百亿级" if index < len(ordered) // 2 else \
                     "十亿级" if index < len(ordered) * 3 // 4 else "十亿以下"
    companies = [{"code": code, "name": name, "industry": industry.get(name, "未分类"),
                  "tier": tier.get(name, "未知")} for code, name in
                 {row["证券代码"]: row["公司名"] for row in rows}.items()]
    # 年报按「证券代码+年份」唯一：同一公司年份可能既有正文又有补件，只留一个节点
    reports = {}
    for row in rows:
        key = f"{row['证券代码']}|{row['年份']}"
        reports.setdefault(key, {"key": key, "year": int(row["年份"]),
                                 "code": row["证券代码"], "source": row["来源文件"]})
    return points, list(yearly.values()), list(series.values()), list(cross.values()), metrics, \
        companies, list(reports.values())


def write(session, points, yearly, series, cross, metrics, companies, reports, tasks) -> Counter:
    done = Counter()
    for statement in CONSTRAINTS:
        session.run(statement).consume()

    session.run("UNWIND $items AS x MERGE (d:指标定义 {唯一键:x.key}) "
                "SET d.名称=x.name, d.分类=x.category, d.派生=false", items=metrics).consume()
    session.run("UNWIND $items AS x MERGE (c:指标分类 {名称:x.category}) WITH c,x "
                "MATCH (d:指标定义 {唯一键:x.key}) MERGE (d)-[:属于]->(c)", items=metrics).consume()

    derived = [{"key": f"定义:{n}", "name": n, "category": c, "formula": f} for n, c, f in DERIVED]
    session.run("UNWIND $items AS x MERGE (d:指标定义 {唯一键:x.key}) "
                "SET d.名称=x.name, d.分类=x.category, d.公式=x.formula, d.派生=true", items=derived).consume()
    for name, _, formula in DERIVED:
        deps = [token for token in formula.replace("(", "").replace(")", "").split("/")
                for token in token.split("+") if token.strip() in {m["name"] for m in metrics}]
        session.run("UNWIND $deps AS dep MATCH (d:指标定义 {名称:$name}), (b:指标定义 {名称:dep}) "
                    "MERGE (d)-[:依赖]->(b)", name=name, deps=[d.strip() for d in deps]).consume()

    for start in range(0, len(points), BATCH):
        batch = points[start:start + BATCH]
        session.run(
            """
            UNWIND $items AS x
            MERGE (c:公司 {证券代码:x.code}) SET c.名称 = x.company
            MERGE (m:指标定义 {名称:x.metric})
            MERGE (v:数据点 {唯一键:x.key})
            SET v.年份 = x.year, v.数值 = x.value, v.单位 = x.unit, v.口径 = x.scope,
                v.维度 = x.dimension, v.行项目 = x.row_label, v.列项目 = x.column_label,
                v.表格标题 = x.title, v.年份依据 = x.basis, v.PDF页序 = x.page,
                v.单元格坐标 = x.coords, v.来源文件 = x.source
            MERGE (c)-[:披露]->(v)
            MERGE (v)-[:属于指标]->(m)
            """, items=batch).consume()
        session.run(
            """
            UNWIND $items AS x
            MATCH (v:数据点 {唯一键:x.key})
            MERGE (y:公司年度 {唯一键: x.code + '|' + toString(x.year)})
            SET y.年份 = x.year, y.证券代码 = x.code, y.公司名 = x.company
            MERGE (y)-[:包含]->(v)
            MERGE (s:指标序列 {唯一键: x.code + '|' + x.metric + '|' + x.scope})
            SET s.证券代码 = x.code, s.指标 = x.metric, s.口径 = x.scope
            MERGE (s)-[:包含]->(v)
            MERGE (t:指标年度 {唯一键: x.metric + '|' + toString(x.year) + '|' + x.scope})
            SET t.指标 = x.metric, t.年份 = x.year, t.口径 = x.scope
            MERGE (t)-[:包含]->(v)
            """, items=batch).consume()
        done["数据点"] += len(batch)

    session.run("MATCH (y:公司年度) WITH y ORDER BY y.证券代码, y.年份 "
                "WITH y.证券代码 AS code, collect(y) AS ys "
                "UNWIND range(0, size(ys)-2) AS i "
                "WITH ys[i] AS a, ys[i+1] AS b WHERE b.年份 = a.年份 + 1 "
                "MERGE (a)-[:下一年]->(b)").consume()

    for task in tasks:
        session.run(
            "MERGE (t:分析任务 {任务ID:$id}) SET t.定义=$definition, t.计算方式=$way",
            id=task.get("任务ID"), definition=task.get("定义", ""), way=task.get("计算方式", "")).consume()
        session.run("MATCH (t:分析任务 {任务ID:$id}) MERGE (w:分析工具 {名称:$tool}) "
                    "MERGE (t)-[:适用工具]->(w)",
                    id=task.get("任务ID"), tool=task.get("计算工具", "")).consume()
        session.run("UNWIND $metrics AS name MATCH (t:分析任务 {任务ID:$id}), (m:指标定义 {名称:name}) "
                    "MERGE (t)-[:需要指标]->(m)",
                    id=task.get("任务ID"),
                    metrics=[TASK_ALIAS.get(m, m) for m in task.get("原始指标", [])]).consume()
        done["分析任务"] += 1

    session.run("UNWIND $items AS x MERGE (c:公司 {证券代码:x.code}) "
                "SET c.名称=x.name, c.规模档=x.tier", items=companies).consume()
    session.run("UNWIND $items AS x MERGE (i:行业 {名称:'家电行业'}) "
                "MERGE (g:行业分类 {名称:x.industry}) MERGE (i)-[:包含分类]->(g) "
                "WITH g,x MATCH (c:公司 {证券代码:x.code}) MERGE (g)-[:包含公司]->(c)",
                items=companies).consume()
    # 规模相近：同行业分类 + 同规模档，两两相连
    same = defaultdict(list)
    for item in companies:
        same[(item["industry"], item["tier"])].append(item["code"])
    tier_of = {item["code"]: item["tier"] for item in companies}
    pairs = [{"a": a, "b": b, "tier": tier_of.get(a, "")}
             for group in same.values() for i, a in enumerate(group) for b in group[i + 1:]]
    session.run("UNWIND $items AS x MATCH (a:公司 {证券代码:x.a}), (b:公司 {证券代码:x.b}) "
                "MERGE (a)-[r1:规模相近]->(b) SET r1.规模档 = x.tier "
                "MERGE (b)-[r2:规模相近]->(a) SET r2.规模档 = x.tier", items=pairs).consume()

    session.run("UNWIND $items AS x MERGE (r:年报 {年报键:x.key}) "
                "SET r.年份=x.year, r.证券代码=x.code, r.来源文件=x.source", items=reports).consume()
    session.run("MATCH (c:公司)-[:披露]->(v:数据点) "
                "MERGE (r:年报 {年报键: c.证券代码 + '|' + toString(v.年份)}) "
                "SET r.年份 = v.年份, r.证券代码 = c.证券代码, r.公司名 = c.名称 "
                "MERGE (v)-[:来源于年报]->(r)").consume()
    session.run("MATCH (v:数据点) MERGE (d:维度值 {名称:v.维度}) "
                "SET d.类型 = CASE WHEN v.维度='全公司' THEN '整体' ELSE '业务' END "
                "MERGE (v)-[:维度]->(d)").consume()

    done.update({"公司年度": len(yearly), "指标序列": len(series), "指标年度": len(cross),
                 "公司": len(companies), "年报": len(reports), "规模相近": len(pairs)})
    return done


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--drop", action="store_true")
    args = parser.parse_args()

    if not POINTS.is_file():
        raise SystemExit(f"缺少数据点文件：{POINTS}（先跑 生成数据点.py）")
    rows = load_points()
    tasks = load_tasks()
    points, yearly, series, cross, metrics, companies, reports = build(rows, tasks)
    print(f"数据点 {len(points):,} | 公司年度 {len(yearly):,} | 指标序列 {len(series):,} "
          f"| 指标年度 {len(cross):,} | 指标定义 {len(metrics)} | 分析任务 {len(tasks)}")
    print(f"口径：{dict(Counter(row['口径'] for row in rows))}")

    if not args.write and not args.drop:
        print("试运行结束，未写库。")
        return 0

    password = os.environ.get("NEO4J_PASSWORD", "").strip()
    if not password:
        raise SystemExit("未配置 NEO4J_PASSWORD")
    driver = GraphDatabase.driver(os.environ.get("NEO4J_URI", "bolt://127.0.0.1:7687"),
                                  auth=(os.environ.get("NEO4J_USERNAME", "neo4j"), password))
    with driver.session(database=os.environ.get("NEO4J_DATABASE", "neo4j")) as session:
        if args.drop:
            total = 0
            while True:
                n = session.run("MATCH (x) WITH x LIMIT 5000 DETACH DELETE x RETURN count(x) AS n").single()["n"]
                total += n
                if not n:
                    break
            print(f"已清空 {total:,} 个节点")
            return 0
        done = write(session, points, yearly, series, cross, metrics, companies, reports, tasks)
        print(f"导入完成：{dict(done)}")
    driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
