"""生成 Neo4j 查看入口页：库概况 + 常用查询 + 一键跳转。

用法：py 知识图谱/生成Neo4j入口.py
"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from neo4j import GraphDatabase

OUT = Path(__file__).resolve().parent / "Neo4j查看入口.html"

QUERIES = [
    ("看全部标签与数量", "MATCH (n) UNWIND labels(n) AS 标签 RETURN 标签, count(*) AS 数量 ORDER BY 数量 DESC"),
    ("2024 年营业收入排名", "MATCH (x:指标年度 {指标:'营业收入', 年份:2024, 口径:'合并'})-[:包含]->(v:数据点)<-[:披露]-(c:公司) RETURN c.名称 AS 公司, round(toFloat(v.数值)/1e8,2) AS 亿元 ORDER BY toFloat(v.数值) DESC"),
    ("某公司五年趋势（美的）", "MATCH (q:指标序列 {证券代码:'000333', 指标:'营业收入', 口径:'合并'})-[:包含]->(v:数据点) RETURN v.年份 AS 年份, round(toFloat(v.数值)/1e8,2) AS 亿元 ORDER BY v.年份"),
    ("某公司某年全部指标（美的 2024）", "MATCH (y:公司年度 {证券代码:'000333', 年份:2024})-[:包含]->(v:数据点)-[:属于指标]->(m:指标定义) WHERE v.口径='合并' RETURN m.名称 AS 指标, v.数值 AS 数值, v.单位 AS 单位 ORDER BY toFloat(v.数值) DESC"),
    ("一条数据的证据链", "MATCH (v:数据点 {唯一键:'000333|营业收入|2024|全公司|合并'})-[r:来源于年报]->(y:年报) RETURN v.数值, v.单位, v.PDF页序, v.单元格坐标, v.年份依据, y.来源文件"),
    ("任务需要哪些指标", "MATCH (t:分析任务)-[:需要指标]->(m:指标定义) RETURN t.任务ID AS 任务, collect(m.名称) AS 指标 ORDER BY 任务"),
]


def main() -> int:
    driver = GraphDatabase.driver(os.environ["NEO4J_URI"],
                                  auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]))
    with driver.session(database=os.environ.get("NEO4J_DATABASE", "neo4j")) as session:
        version = session.run("CALL dbms.components() YIELD versions RETURN versions[0] AS v LIMIT 1").single()["v"]
        nodes = session.run("MATCH (n) RETURN count(n) AS n").single()["n"]
        rels = session.run("MATCH ()-[r]->() RETURN count(r) AS n").single()["n"]
        points = session.run("MATCH (v:数据点) RETURN count(v) AS n").single()["n"]
        companies = session.run("MATCH (c:公司) RETURN count(c) AS n").single()["n"]
        metrics = session.run("MATCH (m:指标定义) RETURN count(m) AS n").single()["n"]
        years = [r["y"] for r in session.run("MATCH (v:数据点) RETURN DISTINCT v.年份 AS y ORDER BY y").data()]
        labels = session.run("MATCH (n) UNWIND labels(n) AS l RETURN l, count(*) AS c ORDER BY c DESC").data()
    driver.close()

    label_rows = "".join(f"<tr><td>{r['l']}</td><td class='n'>{r['c']:,}</td></tr>" for r in labels)
    q_cards = "".join(
        f"""<div class="q"><div class="qt">{i}. {name}</div>
        <pre onclick="navigator.clipboard.writeText(this.innerText);this.classList.add('ok')">{cy}</pre>
        <div class="tip">点击代码块复制，粘到 Neo4j Browser 执行</div></div>"""
        for i, (name, cy) in enumerate(QUERIES, 1))

    html = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>见微知著 · Neo4j 查看入口</title>
<style>
:root{{--ink:#17212b;--muted:#5b6b7f;--line:#e2e8f0;--brand:#1e4fa8;--bg:#f5f7fb}}
*{{box-sizing:border-box}}
body{{margin:0;padding:34px 40px;background:var(--bg);color:var(--ink);font-family:"Microsoft YaHei",system-ui,sans-serif}}
h1{{margin:0 0 4px;font-size:26px}} .sub{{color:var(--muted);font-size:13px;margin-bottom:22px}}
.bar{{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:26px}}
a.btn{{display:inline-block;padding:10px 18px;border-radius:8px;text-decoration:none;font-size:14px}}
a.primary{{background:var(--brand);color:#fff}} a.ghost{{background:#fff;color:var(--brand);border:1px solid #c9d8ef}}
.cards{{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin-bottom:26px}}
.card{{background:#fff;border:1px solid var(--line);border-radius:10px;padding:14px 16px}}
.card .k{{font-size:12px;color:var(--muted)}} .card .v{{font-size:24px;font-weight:600;color:var(--brand);font-variant-numeric:tabular-nums}}
h2{{font-size:16px;margin:24px 0 10px;padding-left:10px;border-left:4px solid var(--brand)}}
table{{border-collapse:collapse;background:#fff;width:100%;font-size:13px;border:1px solid var(--line)}}
th,td{{padding:7px 12px;border-bottom:1px solid #eef2f7;text-align:left}} th{{background:#eef3fb}}
.n{{text-align:right;font-variant-numeric:tabular-nums}}
.q{{background:#fff;border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin-bottom:10px}}
.qt{{font-size:13px;font-weight:600;margin-bottom:6px}}
pre{{margin:0;padding:10px;background:#0f1a2a;color:#d6e2f5;border-radius:6px;font-size:12px;
  overflow-x:auto;cursor:pointer;white-space:pre-wrap;word-break:break-all}}
pre.ok{{outline:2px solid #3d7bd9}} .tip{{font-size:11px;color:var(--muted);margin-top:6px}}
</style></head><body>
<h1>见微知著 · Neo4j 查看入口</h1>
<div class="sub">Neo4j {version}　库名 neo4j　生成于 {datetime.now():%Y-%m-%d %H:%M}</div>

<div class="bar">
  <a class="btn primary" href="http://localhost:7474/browser/" target="_blank">打开 Neo4j Browser</a>
  <a class="btn ghost" href="file:///E:/贺欣龙存档文件/见微知著/知识图谱/图谱概览.html">图谱概览（PPT 用）</a>
  <a class="btn ghost" href="file:///E:/贺欣龙存档文件/见微知著/知识图谱/图谱概览.html" target="_blank">刷新统计</a>
</div>

<div class="cards">
  <div class="card"><div class="k">节点</div><div class="v">{nodes:,}</div></div>
  <div class="card"><div class="k">关系</div><div class="v">{rels:,}</div></div>
  <div class="card"><div class="k">数据点</div><div class="v">{points:,}</div></div>
  <div class="card"><div class="k">公司</div><div class="v">{companies}</div></div>
  <div class="card"><div class="k">指标</div><div class="v">{metrics}</div></div>
</div>

<h2>节点分布</h2>
<table><tr><th>标签</th><th class="n">数量</th></tr>{label_rows}</table>

<h2>常用查询（点击复制）</h2>
{q_cards}
<div class="sub">年份覆盖：{'、'.join(str(y) for y in years)}　口径：合并 / 母公司</div>
</body></html>"""
    OUT.write_text(html, encoding="utf-8")
    print(f"已生成 {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
