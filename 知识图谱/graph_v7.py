"""v7 图谱查询：数据点是唯一事实，一年一值，不再需要查询层猜口径。

对外契约与旧版一致：返回 数据 / 数值来源 / 缺失字段 / 状态，上层无需改动。
"""
from __future__ import annotations

import os
from collections import defaultdict
from typing import Any

from neo4j import GraphDatabase

MONEY = {"元": 1, "千元": 1_000, "万元": 10_000, "百万元": 1_000_000, "亿元": 100_000_000}


def _driver():
    return GraphDatabase.driver(os.environ.get("NEO4J_URI", "bolt://127.0.0.1:7687"),
                                auth=(os.environ.get("NEO4J_USERNAME", "neo4j"),
                                      os.environ.get("NEO4J_PASSWORD", "")))


def _session():
    return _driver().session(database=os.environ.get("NEO4J_DATABASE", "neo4j"))


def catalog_v7() -> dict[str, Any]:
    driver = _driver()
    with driver.session(database=os.environ.get("NEO4J_DATABASE", "neo4j")) as session:
        rows = session.run(
            "MATCH (c:公司)-[:披露]->(v:数据点)-[:属于指标]->(m:指标定义) "
            "RETURN DISTINCT c.证券代码 AS code, c.名称 AS company, m.名称 AS metric, v.年份 AS year"
        ).data()
    driver.close()
    companies = {row["code"]: row["company"] for row in rows}
    fields = sorted({f"{row['metric']}_{row['year']}" for row in rows})
    return {"公司": sorted(companies.values()), "公司代码": companies, "字段": fields, "来源": "Neo4j-v7"}


def query_v7(fields: list[str], companies: list[str] | None = None, *,
             include_disclosures: bool = False, scope: str = "合并") -> dict[str, Any]:
    requested = {}
    for field in fields:
        metric, _, year = field.rpartition("_")
        if metric and year.isdigit():
            requested[(metric, int(year))] = field
    if not requested:
        return {"状态": "字段缺失", "缺失字段": fields, "数据": [], "数值来源": []}

    driver = _driver()
    with driver.session(database=os.environ.get("NEO4J_DATABASE", "neo4j")) as session:
        rows = session.run(
            """
            MATCH (c:公司)-[:披露]->(v:数据点)-[:属于指标]->(m:指标定义)
            WHERE v.年份 IN $years AND m.名称 IN $metrics AND v.口径 = $scope
              AND ($companies = [] OR c.名称 IN $companies)
            RETURN c.证券代码 AS code, c.名称 AS company, m.名称 AS metric, v.年份 AS year,
                   v.数值 AS value, v.单位 AS unit, v.年份依据 AS basis, v.PDF页序 AS page,
                   v.来源文件 AS source, v.行项目 AS row_label, v.表格标题 AS title
            """,
            years=sorted({y for _, y in requested}), metrics=sorted({m for m, _ in requested}),
            companies=list(companies or []), scope=scope).data()
    driver.close()

    wide: dict[str, dict] = {}
    evidence = []
    for row in rows:
        field = requested.get((row["metric"], row["year"]))
        if not field:
            continue
        try:
            value = float(str(row["value"]).replace(",", ""))
        except ValueError:
            continue
        unit = row["unit"] or ""
        if unit in MONEY:
            value *= MONEY[unit]
        record = wide.setdefault(row["company"], {"公司名": row["company"]})
        record[field] = int(value) if value == int(value) else round(value, 4)
        evidence.append({"公司名": row["company"], "指标": row["metric"], "年份": row["year"],
                         "数值": row["value"], "单位": unit, "PDF页序": row["page"],
                         "来源文件": row["source"], "原表行项目": row["row_label"],
                         "年份依据": row["basis"], "口径": scope})

    missing = [f for f in fields if not any(rec.get(f) is not None for rec in wide.values())]
    return {
        "状态": "成功" if not missing else "部分成功", "数据源": "Neo4j-v7",
        "公司字段": "公司名", "字段": ["公司名", *fields], "请求公司": list(companies or []),
        "缺失字段": missing, "行数": len(wide), "数据": list(wide.values()),
        "数值来源": evidence, "口径": scope,
        "图谱路径": "公司 → 披露 → 数据点 → 属于指标 → 指标定义",
    }
