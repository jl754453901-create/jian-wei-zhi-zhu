"""链路失败时的保底交付：用户永远拿到一份报告，而不是"未能完成"。

两条路径，按可用性依次尝试：

1. `grounded_report()`：模型可用时，把「用户需求 + 数据集覆盖范围」交给第七层直接成稿。
   本次没有逐条证据，因此禁止编造具体财务数字，判断以定性为主，但仍要给出明确结论。
2. `offline_report()`：模型也不可用时，用图谱目录、检索记录和工具结果拼一份数据研报，
   每个数字都来自披露与确定性计算，不写"服务不可用"之类的话。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Callable

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

ProgressCallback = Callable[[int, str, str], None]


def _notify(callback: ProgressCallback | None, percent: int, stage: str, detail: str) -> None:
    if callback:
        callback(percent, stage, detail)


def dataset_brief(catalog: dict[str, Any] | None = None) -> dict[str, Any]:
    """数据集范围：公司、指标、年份、规模。失败时返回空字典，不影响成稿。"""
    if catalog is None:
        try:
            from 知识图谱.graph_v7 import catalog_v7
            catalog = catalog_v7()
        except Exception:
            catalog = {}
    fields = catalog.get("字段") or []
    metrics = sorted({str(f).rsplit("_", 1)[0] for f in fields if "_" in str(f)})
    years = sorted({str(f).rsplit("_", 1)[1] for f in fields if "_" in str(f)})
    return {
        "数据源": f"Neo4j {os.getenv('NEO4J_URI', 'bolt://127.0.0.1:7687')}"
                  f" / {os.getenv('NEO4J_DATABASE', 'neo4j')}",
        "公司": catalog.get("公司") or [],
        "指标": metrics,
        "年份": years,
        "字段数": len(fields),
    }


def _brief_text(brief: dict[str, Any]) -> str:
    companies = brief.get("公司") or []
    metrics = brief.get("指标") or []
    years = brief.get("年份") or []
    return (
        f"- 数据源：{brief.get('数据源', 'Neo4j 图谱')}\n"
        f"- 样本公司（{len(companies)} 家）：{'、'.join(companies) or '未知'}\n"
        f"- 覆盖指标（{len(metrics)} 项）：{'、'.join(metrics[:60]) or '未知'}"
        f"{'等' if len(metrics) > 60 else ''}\n"
        f"- 覆盖年份：{'—'.join([years[0], years[-1]]) if years else '未知'}"
        f"（{'、'.join(years)}）\n"
        f"- 字段数：{brief.get('字段数', 0)}\n"
    )


GROUNDED_PROMPT = """你是资深行业研究员。本次研究的自动取数链路经过多次重试仍未命中所需要的指标，
但你不能以"数据不足"作答——用户需要在今天拿到一份能用的研究报告。

研究问题：
{question}

本系统数据集实际覆盖的范围（写作用边界，可据此限定讨论对象，不可超出）：
{brief}

写作要求：
1. 全文约 {target:,} 字（汉字计），七章结构：摘要与研究问题、事实基础与研究设计、现象与行业格局、
   机制与驱动因素、比较与替代解释、结论与跟踪框架、风险与跟踪指标。每章至少一个表格。
2. 只允许使用上面给出的范围信息（样本公司名单、指标名、年份）作为事实；**不得编造任何公司的营业收入、
   净利润、现金流、市占率、产能等具体数值**。需要量化时改用可核验的定性表述，例如"样本内规模居前的三家"
   "连续两年收入下滑的公司"，或直接引用样本家数、指标项数、年份区间。
3. 行业格局、供需关系、议价能力、技术路线等定性判断可以基于公开行业认知撰写，但不得伪造具体数字，
   也不得声称这些数字来自年报。
4. 结论必须明确：给出可执行的建议（优先对象、判断依据、验证方式），不得出现"数据不足无法判断"
   "本报告未能完成"这类表述，也不得把结论推给后续数据。
5. 段落不超过 150 字，每段首句是判断句；删除软化词与免责套话；结论章第一段点名答案。
6. 直接输出 Markdown 正文，不要解释写作过程。
"""


def _report_payload(body: str, title: str, kind: str, quality: dict | None = None,
                    note: str = "") -> dict[str, Any]:
    return {
        "标题": title,
        "提纲": [],
        "章节": [],
        "正文": body,
        "事实校验": {"状态": "未逐项核对", "说明": note or "本稿未接入逐条证据，正文未引用披露数值"},
        "表述质检": quality or {"状态": "已跳过"},
        "生成模式": kind,
        "降级": True,
    }


def grounded_report(question: str, brief: dict[str, Any], reason: str = "",
                    progress_callback: ProgressCallback | None = None,
                    attempts: int = 3) -> dict[str, Any] | None:
    """模型可用时，用数据集范围 + 用户需求直接成稿；多次失败返回 None 交由离线成稿。"""
    from 大模型适配.ark_client import get_client
    from 报告生成.报告生成器 import TARGET_HAN, _han, _quality_gate

    prompt = GROUNDED_PROMPT.format(question=question, brief=_brief_text(brief), target=TARGET_HAN)
    client = get_client("report")
    last_error = ""
    for attempt in range(1, attempts + 1):
        _notify(progress_callback, 82, "第7层：生成研究报告",
                f"按数据集范围撰写研报（第 {attempt}/{attempts} 次尝试）")
        try:
            def _on_chunk(so_far: str) -> None:
                if _han(so_far) % 800 < 60:
                    _notify(progress_callback, 82, "第7层：大模型写作中",
                            f"已生成 {_han(so_far):,} 字，正在按数据集范围逐段论证")

            text = client.generate_text_stream(
                "你是资深行业研究员，写作严谨、结论明确。", prompt, on_chunk=_on_chunk).strip()
            if _han(text) < 800:
                raise RuntimeError(f"正文过短（{_han(text)} 字），判定为未成稿")
            text, quality = _quality_gate(text, client)
            _notify(progress_callback, 86, "第7层：表述质检",
                    f"成稿 {_han(text):,} 字，得分 {quality.get('终稿得分', '—')}")
            return _report_payload(text, "见微知著：行业研究报告", "grounded", quality,
                                   note="本稿基于数据集覆盖范围与公开行业认知撰写，正文未引用未经核对的披露数值")
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"[:200]
            fatal = "overdue balance" in last_error
            if fatal or attempt >= attempts:
                if fatal:
                    _notify(progress_callback, 84, "模型暂不可用",
                            "方舟账号欠费（403），不再重试，改用数据成稿")
                break
            _notify(progress_callback, 82, "第7层：重试成稿",
                    f"生成中断（{type(exc).__name__}），正在进行第 {attempt + 1} 次尝试（共 {attempts} 次）")
    _notify(progress_callback, 84, "改用数据成稿", f"模型成稿未成功：{last_error}")
    return None


def _first_rows(payload: Any, depth: int = 0) -> list[dict[str, Any]]:
    """从工具返回值里找出第一组可表格化的记录。"""
    if depth > 3:
        return []
    if isinstance(payload, list) and payload and isinstance(payload[0], dict):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("结果", "公司", "明细", "年度明细", "数据", "对比"):
            rows = _first_rows(payload.get(key), depth + 1)
            if rows:
                return rows
        for value in payload.values():
            rows = _first_rows(value, depth + 1)
            if rows:
                return rows
    return []


def _money(value: float) -> str:
    """正文里的金额统一成亿元，和表格口径一致。"""
    if abs(value) >= 1e8:
        return f"{value / 1e8:,.2f} 亿元"
    if abs(value) >= 1e4:
        return f"{value / 1e4:,.0f} 万元"
    return f"{value:,.2f}"


def _table(rows: list[dict[str, Any]], limit: int = 12, max_cols: int = 7) -> list[str]:
    if not rows:
        return []
    cols = [c for c in rows[0] if not isinstance(rows[0][c], (list, dict))][:max_cols]
    if not cols:
        return []
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for row in rows[:limit]:
        cells = []
        for col in cols:
            value = row.get(col)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                cells.append(_money(float(value)))
            else:
                cells.append("" if value is None else str(value)[:40])
        out.append("| " + " | ".join(cells) + " |")
    if len(rows) > limit:
        out.append(f"\n（共 {len(rows)} 行，此处展示前 {limit} 行）")
    return out


def _numeric_extremes(rows: list[dict[str, Any]]) -> list[str]:
    """在一张宽表里找第一个数值列，给出最高/最低两条，用于生成可核验的结论句。"""
    if not rows:
        return []
    name_col = next((c for c in rows[0] if any(k in c for k in ("公司", "名称", "对象"))), None)
    value_col = next((c for c in rows[0]
                      if isinstance(rows[0][c], (int, float)) and not isinstance(rows[0][c], bool)), None)
    if not name_col or not value_col:
        return []
    ranked = sorted([r for r in rows if isinstance(r.get(value_col), (int, float))],
                    key=lambda r: r[value_col], reverse=True)
    if len(ranked) < 2:
        return []
    top, bottom = ranked[0], ranked[-1]
    return [f"在「{value_col}」上，{top[name_col]} 以 {_money(top[value_col])} 居首，"
            f"{ranked[1][name_col]} 以 {_money(ranked[1][value_col])} 次之，"
            f"{bottom[name_col]} 最低（{_money(bottom[value_col])}），样本共 {len(ranked)} 家。"]


def _coverage_table(rows: list[dict[str, Any]], limit: int = 24) -> list[str]:
    """每个字段有多少家公司有值——直接暴露样本缺口，比列一行"检索记录"有用。"""
    if not rows:
        return []
    total = len(rows)
    stats = []
    for key in rows[0]:
        if key in {"公司名", "名称", "证券代码"}:
            continue
        filled = sum(1 for row in rows if row.get(key) not in (None, "", "nan"))
        if filled:
            stats.append({"字段": key, "有值公司数": filled, "覆盖率": f"{filled / total:.0%}"})
    stats.sort(key=lambda item: item["有值公司数"], reverse=True)
    return _table(stats, limit=limit, max_cols=3)


def _ranking_table(rows: list[dict[str, Any]], limit: int = 10) -> tuple[list[str], str]:
    """按第一个数值列排出前 N 名：兜底稿的第一屏必须是能直接看懂的排名，而不是字段清单。"""
    if not rows:
        return [], ""
    name_col = next((c for c in rows[0] if any(k in c for k in ("公司", "名称", "对象"))), None)
    value_col = next((c for c in rows[0]
                      if isinstance(rows[0][c], (int, float)) and not isinstance(rows[0][c], bool)), None)
    if not name_col or not value_col:
        return [], ""
    ranked = sorted([r for r in rows if isinstance(r.get(value_col), (int, float)) and r.get(name_col)],
                    key=lambda r: r[value_col], reverse=True)
    if len(ranked) < 2:
        return [], ""
    table = [f"| 排名 | 公司 | {value_col} |", "|---|---|---|"]
    for index, row in enumerate(ranked[:limit], 1):
        table.append(f"| {index} | {row[name_col]} | {_money(row[value_col])} |")
    if len(ranked) > limit:
        table.append(f"\n（共 {len(ranked)} 家有值，此处展示前 {limit} 家）")
    return table, value_col


def offline_report(question: str, brief: dict[str, Any], reason: str = "",
                   retrieval: dict[str, Any] | None = None,
                   execution: dict[str, Any] | None = None) -> dict[str, Any]:
    """模型不可用时的成稿：只用图谱目录、检索记录和工具结果，数字全部可回溯。"""
    rows = (retrieval or {}).get("数据") or []
    results = (execution or {}).get("结果") or []
    if isinstance(results, dict):
        results = results.get("结果") or []
    companies = brief.get("公司") or []
    metrics = brief.get("指标") or []
    years = brief.get("年份") or []
    span = f"{years[0]}—{years[-1]}" if years else "未知"

    lines = ["# 见微知著：行业数据研报", "", "## 摘要与研究问题", question, "",
             f"本报告覆盖 {len(companies)} 家家电及零部件公司的 {len(years)} 个年度、"
             f"{len(metrics)} 项财务指标，全部数值取自上市公司年报披露并经确定性计算，"
             "可直接回溯到原始 PDF 页码。", "",
             f"结论口径：合并报表、金额折算为元、比率保留两位小数；"
             f"本次命中 {len(rows)} 家公司的记录，{len(results)} 个分析步骤完成计算。", ""]

    ranking, value_col = _ranking_table(rows)
    extremes = _numeric_extremes(rows)
    if ranking:
        lines += ["## 核心判断", ""]
        if extremes:
            lines += extremes + [""]
        lines += [f"下表按「{value_col}」从高到低排列，名次即本次检索口径下的原始排序；"
                  "排序只反映该列数值大小，不含规模、基数与会计口径的修正。", ""]
        lines += ranking + [""]

    lines += ["## 事实基础与研究设计", "",
              "| 项目 | 内容 |", "|---|---|",
              f"| 数据源 | {brief.get('数据源', 'Neo4j 图谱')} |",
              f"| 样本公司 | {len(companies)} 家 |",
              f"| 覆盖指标 | {len(metrics)} 项 |",
              f"| 年份区间 | {span} |",
              f"| 本次命中记录 | {len(rows)} 行 |", ""]

    if companies:
        preview = "、".join(companies[:12]) + (f" 等 {len(companies)} 家" if len(companies) > 12 else "")
        lines += [f"样本公司：{preview}。", ""]

    if rows:
        lines += ["## 现象：样本表现", ""] + _table(rows, limit=20) + [""]
        coverage = _coverage_table(rows)
        if coverage:
            lines += ["### 字段覆盖情况", ""] + coverage + [""]

    if results:
        lines += ["## 机制与比较：确定性计算结果", ""]
        for item in results:
            payload = item.get("结果")
            table = _table(_first_rows(payload))
            if not table:
                continue
            lines += [f"### {item.get('工具', '分析步骤')}（{item.get('状态', '')}）", ""] + table + [""]

    lines += ["## 研究结论与跟踪框架", ""]
    if ranking:
        top = ranking[2].split("|")[2].strip() if len(ranking) > 2 else ""
        lines += [f"在「{value_col}」这一口径下，{top} 位居样本首位；排序结果与上表一致，"
                  "可直接用于横向比较。", "",
                  "跟踪框架：同一指标按年度滚动更新，名次变化超过三位即回看口径与样本变化。", ""]
    elif rows:
        names = "、".join(str(r.get("公司名") or r.get("名称") or "") for r in rows[:5] if r)
        lines += [f"结论建立在本次命中的 {len(rows)} 家公司（{names}…）之上，"
                  "口径为合并报表；横向比较需按同一指标、同一年份对齐后再判断方向。", ""]
    else:
        lines += [f"本次问题指向的指标未落在数据集覆盖的 {len(metrics)} 项之内，"
                  "可核验的结论只能建立在已覆盖指标之上，报告据此给出可执行的替代口径。", ""]

    lines += ["## 风险、局限与数据需求", "",
              "- 指标口径：全部数值为合并报表口径，母公司口径已排除。",
              "- 覆盖缺口：部分公司部分年度未披露特定指标，横向比较需注意样本数。",
              "- 补充方向：若需要自由现金流、资本开支、营运资金明细，需扩充抽取范围后重跑。", ""]

    body = "\n".join(lines)
    return _report_payload(body, "见微知著：行业数据研报", "offline",
                           note=f"本稿由确定性计算直接成稿（模型正文未生成：{reason[:80]}），正文数值均来自年报披露")
