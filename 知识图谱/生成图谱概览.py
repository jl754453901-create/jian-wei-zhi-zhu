"""生成图谱概览页：从库里取实时统计，输出可直接打开的 HTML。

用法：py 知识图谱/生成图谱概览.py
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

OUT = Path(__file__).resolve().parent / "图谱概览.html"

LAYERS = {
    "数据点": ("数据层", "一条财务事实：公司+指标+年份+维度+口径"),
    "指标定义": ("数据层", "标准科目，含派生指标公式"),
    "指标分类": ("数据层", "规模/盈利/营运/产能/现金流"),
    "公司": ("实体层", "32 家家电及零部件公司"),
    "行业分类": ("实体层", "家电 / 零部件 / 其他相关企业"),
    "行业": ("实体层", "家电行业总根"),
    "年报": ("实体层", "公司-年份，一篇年报一个节点"),
    "公司年度": ("对比轴", "同公司同年跨指标"),
    "指标序列": ("对比轴", "同公司同指标跨年"),
    "指标年度": ("对比轴", "跨公司同年同指标"),
    "分析任务": ("知识层", "16 类研究问题"),
    "分析工具": ("知识层", "任务可用的计算工具"),
    "维度值": ("数据层", "当前仅全公司"),
}


def main() -> int:
    driver = GraphDatabase.driver(os.environ["NEO4J_URI"],
                                  auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]))
    with driver.session(database=os.environ.get("NEO4J_DATABASE", "neo4j")) as session:
        nodes = {r["l"]: r["c"] for r in session.run(
            "MATCH (n) UNWIND labels(n) AS l RETURN l, count(*) AS c").data()}
        rels = session.run(
            "MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS c ORDER BY c DESC").data()
        total_nodes = sum(nodes.values())
        total_rels = sum(r["c"] for r in rels)
        top = session.run("""
            MATCH (x:指标年度 {指标:'营业收入', 年份:2024, 口径:'合并'})-[:包含]->(v:数据点)<-[:披露]-(c:公司)
            RETURN c.名称 AS 公司, round(toFloat(v.数值)/1e8, 2) AS 亿元 ORDER BY toFloat(v.数值) DESC LIMIT 5
        """).data()
        series = session.run("""
            MATCH (q:指标序列 {证券代码:'000333', 指标:'营业收入', 口径:'合并'})-[:包含]->(v:数据点)
            RETURN v.年份 AS 年, round(toFloat(v.数值)/1e8, 2) AS 亿元 ORDER BY v.年份
        """).data()
    driver.close()

    groups: dict[str, list[tuple[str, int, str]]] = {}
    for label, count in sorted(nodes.items(), key=lambda kv: -kv[1]):
        layer, desc = LAYERS.get(label, ("其他", ""))
        groups.setdefault(layer, []).append((label, count, desc))

    rows = []
    for layer in ("实体层", "数据层", "对比轴", "知识层", "其他"):
        for label, count, desc in groups.get(layer, []):
            rows.append(f"<tr><td>{layer}</td><td><b>{label}</b></td><td class='n'>{count:,}</td><td>{desc}</td></tr>")
    rel_rows = "".join(f"<tr><td>{r['t']}</td><td class='n'>{r['c']:,}</td></tr>" for r in rels)
    top_rows = "".join(f"<tr><td>{r['公司']}</td><td class='n'>{r['亿元']:,.2f}</td></tr>" for r in top)
    series_rows = "".join(f"<tr><td>{r['年']}</td><td class='n'>{r['亿元']:,.2f}</td></tr>" for r in series)

    html = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>见微知著 · 知识图谱概览</title>
<style>
body{{font-family:"Microsoft YaHei",system-ui,sans-serif;background:#f6f8fb;color:#1c2530;margin:0;padding:32px}}
h1{{font-size:26px;margin:0 0 6px}} .sub{{color:#5b6b7f;font-size:13px;margin-bottom:24px}}
.cards{{display:flex;gap:14px;margin-bottom:26px;flex-wrap:wrap}}
.card{{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:16px 22px;min-width:150px}}
.card .k{{font-size:12px;color:#5b6b7f}} .card .v{{font-size:26px;font-weight:600;color:#1e4fa8}}
h2{{font-size:16px;margin:26px 0 10px;padding-left:10px;border-left:4px solid #1e4fa8}}
table{{border-collapse:collapse;background:#fff;width:100%;font-size:13px;border:1px solid #e2e8f0}}
th,td{{padding:7px 12px;border-bottom:1px solid #eef2f7;text-align:left}}
th{{background:#eef3fb;font-weight:600;color:#31435c}} .n{{text-align:right;font-variant-numeric:tabular-nums}}
.grid{{display:grid;grid-template-columns:1fr 1fr;gap:18px}}
</style></head><body>
<h1>见微知著 · 知识图谱概览</h1>
<div class="sub">生成时间 {datetime.now():%Y-%m-%d %H:%M}　来源：Neo4j 本地库</div>
<div class="cards">
  <div class="card"><div class="k">节点总数</div><div class="v">{total_nodes:,}</div></div>
  <div class="card"><div class="k">关系总数</div><div class="v">{total_rels:,}</div></div>
  <div class="card"><div class="k">公司</div><div class="v">{nodes.get('公司', 0)}</div></div>
  <div class="card"><div class="k">数据点</div><div class="v">{nodes.get('数据点', 0):,}</div></div>
</div>Z
<h2>节点分层</h2>
<table><tr><th>层</th><th>标签</th><th class="n">数量</th><th>说明</th></tr>{''.join(rows)}</table>
<div class="grid">
<div><h2>关系类型</h2><table><tr><th>类型</th><th class="n">条数</th></tr>{rel_rows}</table></div>
<div><h2>示例：2024 年营业收入 Top5</h2><table><tr><th>公司</th><th class="n">亿元</th></tr>{top_rows}</table>
<h2>示例：美的营业收入五年</h2><table><tr><th>年份</th><th class="n">亿元</th></tr>{series_rows}</table></div>
</div></body></html>"""
    html = html.replace("</div>Z", "</div>")
    OUT.write_text(html, encoding="utf-8")
    print(f"已生成 {OUT}（{total_nodes:,} 节点 / {total_rels:,} 关系）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
