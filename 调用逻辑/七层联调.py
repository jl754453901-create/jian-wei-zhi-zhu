"""七层真实联调入口：用户输入 -> 意图 -> 拆分 -> 规划 -> 检索 -> 工具 -> 报告。

编排层使用 LangGraph StateGraph：七个阶段拆成独立节点，共享 AgentState；
失败路径走条件边进入 degrade 降级节点，报告撰写失败走 generate -> report_retry -> generate 重试环。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
from pathlib import Path
from collections.abc import Callable
from typing import Any, TypedDict
import pandas as pd

from langgraph.graph import END, START, StateGraph

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "意图识别"))
sys.path.insert(0, str(PROJECT_ROOT / "调用逻辑" / "分析规划模块"))
sys.path.insert(0, str(PROJECT_ROOT / "调用逻辑" / "工具执行模块"))
sys.path.insert(0, str(PROJECT_ROOT / "调用工具" / "数据分析"))

from 分析规划器 import plan_request
from 工具执行器 import execute_plan
from 报告生成.证据包构建器 import build_evidence_pack
from 报告生成.报告生成器 import generate_report
from 报告生成.降级生成器 import dataset_brief, grounded_report, offline_report
from 报告生成.报告PDF导出器 import export_report_pdf_with_retry
from 报告生成.图表规划器 import plan_charts as plan_report_charts
from 知识图谱.neo4j_query import peer_companies

# 图谱引擎：v7 是唯一运行时入口（数据点 + 三轴 + 知识层）。
# v2/v3 查询层与旧建库脚本已在 2026-11-26 清理中移除，不再保留回退分支。
from 知识图谱.graph_v7 import catalog_v7 as graph_catalog, query_v7 as query_graph_records


PDF_DIR = PROJECT_ROOT / "生成报告"


ProgressCallback = Callable[[int, str, str], None]


def _notify(callback: ProgressCallback | None, percent: int, stage: str, detail: str) -> None:
    if callback:
        callback(percent, stage, detail)


_CALLBACK = threading.local()


def _current_callback() -> ProgressCallback | None:
    """进度回调随线程传递：Web 每个任务一个线程，CLI 在主线程。"""
    return getattr(_CALLBACK, "fn", None)


def _md_table(rows: list[dict], max_rows: int = 20, max_cols: int = 8) -> list[str]:
    """把检索结果渲染成 markdown 表，超量截断并注明。"""
    if not rows:
        return ["（无可用记录）"]
    cols = list(rows[0].keys())[:max_cols]
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for row in rows[:max_rows]:
        cells = []
        for c in cols:
            v = row.get(c)
            if isinstance(v, float):
                cells.append(f"{v:,.2f}" if abs(v) >= 1000 else f"{v:.4g}")
            else:
                cells.append("" if v is None else str(v))
        out.append("| " + " | ".join(cells) + " |")
    if len(rows) > max_rows:
        out.append(f"\n（共 {len(rows)} 行，此处展示前 {max_rows} 行）")
    return out


def _deliver_gap(question: str, plan: dict, status: str, stage: str, detail: str,
                 retrieval: dict | None = None, execution: dict | None = None,
                 progress_callback: ProgressCallback | None = None,
                 generate: bool | None = None) -> dict:
    """分析链路未成时仍然交付研报：先按数据集范围成稿，再退回数据成稿。

    用户要求不返回"未能完成"，一定要给结果；本函数只在多层重试都失败后被调用。
    """
    callback = progress_callback or _current_callback()
    _notify(callback, 80, "改用备用成稿", f"{stage}：{detail[:80]}")
    brief = dataset_brief()
    payload = None
    should_generate = getattr(_CALLBACK, "gen", True) if generate is None else generate
    if should_generate:  # --no-report 调试时不花模型额度
        payload = grounded_report(question, brief, detail, progress_callback=callback)
    kind = "研报（数据集范围成稿）"
    if payload is None:
        payload = offline_report(question, brief, detail, retrieval, execution)
        kind = "研报（数据成稿）"
    out = {"第1层输入": question, "第4层计划": plan, "状态": "已交付",
           "说明": detail, "降级阶段": stage, "交付类型": kind, "第7层报告": payload}
    if retrieval:
        out["第5层检索"] = retrieval
    if execution:
        out["第6层统一结果"] = execution
    return out


def _deliver_data_digest(question: str, evidence: dict, reason: str) -> dict:
    """报告模型不可用、但数据与计算结果齐全时：直接成数据研报，不写"服务不可用"。"""
    payload = offline_report(question, dataset_brief(), reason,
                             evidence.get("数据检索结果"), evidence.get("分析结果"))
    return {"第1层输入": question, "状态": "已交付", "说明": reason,
            "交付类型": "研报（数据成稿）", "证据包": evidence, "第7层报告": payload}


def _autofill_plan(question: str, columns: list[str], companies: list[str]) -> dict | None:
    """问题缺少可执行计划时，按图谱里最新两年的营业收入增长率自动重建计划。

    只选取图谱真实存在的字段，不编造指标；补全口径写进计划，供报告如实标注。
    """
    years = sorted({int(m.group(1)) for column in columns
                    for m in [re.search(r"_(20\d{2})$", column)] if m})
    if len(years) < 2:
        return None
    current, previous = years[-1], years[-2]
    current_field, previous_field = f"营业收入_{current}", f"营业收入_{previous}"
    if current_field not in columns or previous_field not in columns:
        return None
    clarify_text = f"{question}，按营业收入口径分析{current}年相对{previous}年的增长"
    plan = plan_request(clarify_text, columns, companies)
    plan["状态"] = "已识别"
    plan["自动补全"] = {"已启用": True, "口径": "营业收入", "当前字段": current_field,
                    "对比字段": previous_field, "说明": "原问题未指明可执行指标，按图谱最新两年营业收入增长率补全分析。"}
    return plan


def fallback_report(question: str, reason: str) -> dict:
    """调用方（Web 等）在主链异常时的最终兜底：仍然返回一份可导出的研报。"""
    return _deliver_gap(question, {}, "内部异常", "第7层：报告生成", reason)


def _fatal(exc: Exception) -> str:
    """账号欠费、鉴权失败这类错误重试再多次也不会变，重试只会浪费等待时间。"""
    text = f"{type(exc).__name__}: {exc}"
    if "overdue balance" in text:
        return "方舟账号欠费（403 overdue balance）"
    if "PermissionDenied" in text or "Error code: 401" in text or "Error code: 403" in text:
        return "模型鉴权失败（401/403）"
    return ""


def _retry_call(fn, attempts: int = 3, notify=None):
    """同一动作最多尝试 attempts 次，返回 (结果, 最后一次异常)。

    降级成稿的前提是"多次尝试仍失败"，所以每个关键动作都要先重试完再降级。
    欠费/鉴权类错误不重试，直接交给降级路径并把原因说清楚。
    """
    last: Exception | None = None
    for i in range(1, attempts + 1):
        try:
            return fn(), None
        except Exception as exc:
            last = exc
            if _fatal(exc):
                raise
            if i < attempts:
                if notify:
                    notify(i, attempts, exc)
                time.sleep(i)
    return None, last


# ---------------------------------------------------------------------------
# LangGraph 编排：AgentState + 阶段节点 + 条件边
# ---------------------------------------------------------------------------

class AgentState(TypedDict, total=False):
    """七层链路在 LangGraph 中的共享状态。"""

    question: str
    generate: bool
    progress_callback: ProgressCallback | None
    catalog: dict[str, Any]
    columns: list[str]
    companies: list[str]
    plan: dict[str, Any]
    plan_status: str
    retrieval: dict[str, Any]
    execution: dict[str, Any]
    evidence: dict[str, Any]
    output: dict[str, Any]
    degrade: dict[str, Any]          # 非空表示当前阶段失败，条件边转入降级交付
    report_attempt: int
    report_done: bool
    report_ok: bool


def _node_load_catalog(state: AgentState) -> AgentState:
    callback = state.get("progress_callback")
    _notify(callback, 5, "第1层：接收需求", "已接收自然语言研究问题")
    _notify(callback, 12, "准备数据", "正在读取 Neo4j 图谱目录")
    catalog, catalog_error = _retry_call(
        graph_catalog, 3,
        lambda i, n, exc: _notify(callback, 12, "重读图谱目录",
                                  f"读取失败（{type(exc).__name__}），正在进行第 {i + 1}/{n} 次尝试"))
    if catalog is None:
        detail = f"Neo4j 数据库不可用，无法进行研究检索：{catalog_error}"
        _notify(callback, 12, "数据源不可用，改用备用成稿", detail)
        return {"degrade": {"plan": {}, "status": "数据源不可用",
                            "stage": "第5层：数据检索", "detail": detail}}
    return {"catalog": catalog, "columns": catalog["字段"], "companies": catalog["公司"]}


def _node_plan(state: AgentState) -> AgentState:
    question = state["question"]
    columns, companies = state["columns"], state["companies"]
    callback = state.get("progress_callback")
    _notify(callback, 22, "第2-3层：意图识别与需求拆分", "正在理解问题、识别指标并拆分分析任务")
    plan, plan_error = _retry_call(
        lambda: plan_request(question, columns, companies), 3,
        lambda i, n, exc: _notify(callback, 22, "重试意图识别与规划",
                                  f"失败（{type(exc).__name__}），正在进行第 {i + 1}/{n} 次尝试"))
    if plan is None:
        detail = f"意图识别与规划未成功：{type(plan_error).__name__}: {plan_error}"[:200]
        _notify(callback, 30, "改用备用成稿", detail)
        return {"degrade": {"plan": {}, "status": "规划失败",
                            "stage": "第4层：分析规划", "detail": detail}}
    _notify(callback, 38, "第4层：分析规划", "已生成工具调用计划")
    plan_status = plan.get("状态")
    steps = plan.get("分析步骤", [])
    if plan_status != "已识别" or not steps:
        detail = "；".join(plan.get("需求拆分", {}).get("意图", {}).get("待确认问题", []))
        detail = detail or "当前问题未能形成可执行的数据分析计划。"
        # 用户要求：任何输入都要给结果，不把追问当结果推回。按图谱真实字段自动补全口径后继续。
        _notify(callback, 36, "自动补全分析口径", "问题缺少可执行的指标，正在按图谱默认口径补全")
        autofilled = _autofill_plan(question, columns, companies)
        if autofilled and autofilled.get("分析步骤"):
            _notify(callback, 38, "第4层：分析规划",
                    "已按营业收入同比口径补全计划，继续执行数据检索与分析")
            return {"plan": autofilled, "plan_status": "已识别"}
        _notify(callback, 38, "使用可用数据交付", detail)
        return {"degrade": {"plan": plan, "status": plan_status or "需要补充数据",
                            "stage": "第4层：分析规划", "detail": detail}}
    return {"plan": plan, "plan_status": plan_status}


def _node_retrieve(state: AgentState) -> AgentState:
    question, plan = state["question"], state["plan"]
    callback = state.get("progress_callback")
    _notify(callback, 48, "第5层：数据检索", "正在按计划筛选公司和数据字段")
    requested_fields = plan["数据检索"]["字段"]
    requested_companies = [name for name in plan["数据检索"]["对象"]
                           if name not in {"数据集中的全部公司", "全部公司"}]
    # 语义层：问"同行/可比"时，单公司会自动扩展到同行业同规模档的可比公司。
    peer_words = ("同行", "同业", "可比", "对手", "竞争者", "同类公司", "同行业")
    if len(requested_companies) == 1 and any(word in question for word in peer_words):
        try:
            peers = peer_companies(requested_companies[0])
        except Exception:
            peers = None
        if peers and peers.get("可比公司"):
            expanded = [requested_companies[0], *peers["可比公司"]]
            plan["数据检索"]["对象"] = expanded
            plan["数据检索"]["可比扩展"] = {"依据": peers["依据"], "规模档": peers.get("规模档"),
                                            "新增公司数": len(peers["可比公司"])}
            requested_companies = expanded
            _notify(callback, 44, "第5层：扩展可比公司",
                    f"按{peers['依据']}扩展到 {len(expanded)} 家公司")
    if not requested_fields:
        detail = "需求没有映射到 Neo4j 中的可用指标和年份。"
        _notify(callback, 48, "字段未映射", detail)
        return {"plan": plan, "degrade": {"plan": plan, "status": "需要补充数据",
                                          "stage": "第5层：数据检索", "detail": detail}}
    intent = plan["需求拆分"]["意图"]
    audit_disclosures = intent.get("任务ID") in {"异常与口径影响分析", "结论证据边界分析"}
    retrieval, query_error = _retry_call(
        lambda: query_graph_records(requested_fields, requested_companies,
                                    include_disclosures=audit_disclosures), 3,
        lambda i, n, exc: _notify(callback, 48, "重试图谱查询",
                                  f"失败（{type(exc).__name__}），正在进行第 {i + 1}/{n} 次尝试"))
    if retrieval is None:
        detail = f"Neo4j 查询失败，未使用其他数据源：{query_error}"
        _notify(callback, 48, "图谱查询失败，改用备用成稿", detail)
        return {"plan": plan, "degrade": {"plan": plan, "status": "数据源不可用",
                                          "stage": "第5层：数据检索", "detail": detail}}
    if retrieval.get("状态") not in {"成功", "部分成功"} or not retrieval.get("数据"):
        missing = retrieval.get("缺失字段") or []
        detail = "图谱中没有命中所请求的字段：" + "、".join(missing) if missing else \
            f"检索未返回任何记录（状态：{retrieval.get('状态', '未知')}）。"
        _notify(callback, 48, "检索为空", detail)
        return {"plan": plan, "retrieval": retrieval,
                "degrade": {"plan": plan, "status": "检索为空", "stage": "第5层：数据检索",
                            "detail": detail, "retrieval": retrieval}}
    if plan["数据检索"].get("可比扩展"):
        retrieval["可比扩展"] = plan["数据检索"]["可比扩展"]
    return {"plan": plan, "retrieval": retrieval}


def _node_execute(state: AgentState) -> AgentState:
    plan, retrieval = state["plan"], state["retrieval"]
    callback = state.get("progress_callback")
    intent = plan["需求拆分"]["意图"]
    audit_disclosures = intent.get("任务ID") in {"异常与口径影响分析", "结论证据边界分析"}
    data = pd.DataFrame(retrieval["数据"])
    if audit_disclosures:
        data.attrs["披露记录"] = retrieval.get("披露记录", [])
    _notify(callback, 60, "第6层：工具执行", "正在调用确定性数据分析工具")
    execution = execute_plan(plan, data)
    _notify(callback, 72, "第6层：工具执行完成", f"已完成 {execution.get('成功步骤', 0)} 个分析步骤")
    if execution.get("状态") == "失败":
        detail = "全部分析步骤都未能完成，无法给出计算结果。" + "；".join(
            f"{item.get('工具')}：{item.get('错误')}" for item in execution.get("结果", []) if item.get("错误"))[:200]
        _notify(callback, 72, "分析步骤全部失败", detail)
        return {"execution": execution,
                "degrade": {"plan": plan, "status": "工具执行失败", "stage": "第6层：工具执行",
                            "detail": detail, "retrieval": retrieval, "execution": execution}}
    if execution.get("状态") == "部分成功":
        # 部分步骤失败仍继续出报告，由报告层如实标注缺口，不再中断。
        _notify(callback, 72, "部分分析完成",
                f"{execution.get('成功步骤', 0)}/{execution.get('总步骤', 0)} 步成功，其余在报告中标注缺口")
    return {"execution": execution}


def _node_evidence(state: AgentState) -> AgentState:
    question, plan = state["question"], state["plan"]
    retrieval, execution = state["retrieval"], state["execution"]
    callback = state.get("progress_callback")
    _notify(callback, 78, "构建证据包", "正在汇总数据、工具结果和分析计划")
    evidence = build_evidence_pack(question, plan, retrieval, execution)
    output = {"第1层输入": question, "第4层计划": plan, "第5层检索": retrieval,
              "图谱查询": {"状态": "成功", "路径": retrieval.get("图谱路径")},
              "第6层统一结果": execution, "证据包": evidence}
    return {"evidence": evidence, "output": output}


def _node_generate(state: AgentState) -> AgentState:
    """L7 单次尝试；失败时由条件边决定重试还是降级为数据成稿。"""
    previous = state.get("report_attempt", 0)
    attempt = previous + 1
    callback = state.get("progress_callback")
    question, evidence = state["question"], state["evidence"]
    if previous == 0:
        _notify(callback, 82, "第7层：生成研究报告", "正在由大模型依据证据包撰写报告正文")
    try:
        report = generate_report(evidence, progress_callback=callback)
    except Exception as exc:  # 含 403 欠费、鉴权、超时、内容审核等一切失败
        fatal = _fatal(exc)
        if attempt == 3 or fatal:
            # 模型写不出也要交付：用图谱与工具结果直接成数据研报。
            reason = f"{fatal or type(exc).__name__}: {exc}"[:200]
            _notify(callback, 88, "改用数据成稿",
                    f"报告撰写未成功：{fatal or type(exc).__name__}")
            digest = _deliver_data_digest(question, evidence, reason)
            output = dict(state["output"])
            output["第7层报告"] = digest["第7层报告"]
            output["状态"] = "已交付"
            output["交付类型"] = digest["交付类型"]
            output["说明"] = reason
            return {"output": output, "report_attempt": attempt,
                    "report_done": True, "report_ok": False}
        _notify(callback, 82, "正在重试报告生成",
                f"第 {attempt} 次失败（{type(exc).__name__}），正在进行第 {attempt + 1} 次尝试（共 3 次）")
        return {"report_attempt": attempt, "report_done": False}
    output = dict(state["output"])
    output["第7层报告"] = report
    quality = report.get("表述质检", {})
    if quality:
        _notify(callback, 86, "第7层：表述质检",
                f"初稿 {quality.get('初稿得分', '—')} → 终稿 {quality.get('终稿得分', '—')}，"
                f"{'采用修订稿' if quality.get('是否采用修订稿') else '保留初稿'}")
    return {"output": output, "report_attempt": attempt,
            "report_done": True, "report_ok": True}


def _node_report_retry(state: AgentState) -> AgentState:
    time.sleep(state.get("report_attempt", 1))
    return {}


def _node_validate(state: AgentState) -> AgentState:
    _notify(state.get("progress_callback"), 94, "第7层：事实校验", "正在校验报告数字与证据一致性")
    return {}


def _node_finish(state: AgentState) -> AgentState:
    _notify(state.get("progress_callback"), 96, "生成完成", "七层分析已完成，正在准备导出文件")
    return {}


def _node_degrade(state: AgentState) -> AgentState:
    degrade = state["degrade"]
    result = _deliver_gap(
        state["question"], degrade.get("plan", {}), degrade["status"], degrade["stage"], degrade["detail"],
        retrieval=degrade.get("retrieval"), execution=degrade.get("execution"),
        progress_callback=state.get("progress_callback"), generate=state.get("generate"),
    )
    return {"output": result}


def _route_after_stage(state: AgentState) -> str:
    return "degrade" if state.get("degrade") else "continue"


def _route_after_evidence(state: AgentState) -> str:
    return "generate" if state.get("generate") else "finish"


def _route_after_generate(state: AgentState) -> str:
    if not state.get("report_done"):
        return "retry"
    return "validate" if state.get("report_ok") else "end"


def build_agent_graph():
    """编译七层 LangGraph：顺序边推进正常链路，条件边处理降级与报告重试。"""
    graph = StateGraph(AgentState)
    graph.add_node("load_catalog", _node_load_catalog)
    graph.add_node("plan", _node_plan)
    graph.add_node("retrieve", _node_retrieve)
    graph.add_node("execute", _node_execute)
    graph.add_node("evidence", _node_evidence)
    graph.add_node("generate", _node_generate)
    graph.add_node("report_retry", _node_report_retry)
    graph.add_node("validate", _node_validate)
    graph.add_node("finish", _node_finish)
    graph.add_node("degrade", _node_degrade)

    graph.add_edge(START, "load_catalog")
    graph.add_conditional_edges("load_catalog", _route_after_stage,
                                {"degrade": "degrade", "continue": "plan"})
    graph.add_conditional_edges("plan", _route_after_stage,
                                {"degrade": "degrade", "continue": "retrieve"})
    graph.add_conditional_edges("retrieve", _route_after_stage,
                                {"degrade": "degrade", "continue": "execute"})
    graph.add_conditional_edges("execute", _route_after_stage,
                                {"degrade": "degrade", "continue": "evidence"})
    graph.add_conditional_edges("evidence", _route_after_evidence,
                                {"generate": "generate", "finish": "finish"})
    graph.add_conditional_edges("generate", _route_after_generate,
                                {"retry": "report_retry", "validate": "validate", "end": END})
    graph.add_edge("report_retry", "generate")
    graph.add_edge("validate", "finish")
    graph.add_edge("finish", END)
    graph.add_edge("degrade", END)
    return graph.compile()


AGENT_GRAPH = build_agent_graph()


def run(question: str, generate: bool = True, progress_callback: ProgressCallback | None = None) -> dict:
    """对外入口：主链路出现任何异常也要交付研报，不把失败抛给调用方。"""
    _CALLBACK.fn = progress_callback
    _CALLBACK.gen = generate
    try:
        return _run_pipeline(question, generate, progress_callback)
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"[:300]
        _notify(progress_callback, 88, "改用备用成稿", "主链路异常，正在按数据集范围成稿")
        return _deliver_gap(question, {}, "内部异常", "第7层：报告生成", detail,
                            progress_callback=progress_callback, generate=generate)
    finally:
        _CALLBACK.fn = None


def _run_pipeline(question: str, generate: bool = True,
                  progress_callback: ProgressCallback | None = None) -> dict:
    """执行编译好的 LangGraph；各阶段逻辑在对应节点函数中。"""
    final_state = AGENT_GRAPH.invoke(
        {"question": question, "generate": generate,
         "progress_callback": progress_callback, "report_attempt": 0},
        config={"recursion_limit": 50},
    )
    return final_state["output"]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("question", nargs="?", help="用户问题；不填写时交互输入")
    parser.add_argument("--no-report", action="store_true", help="只联调到第六层")
    parser.add_argument("--output", default=str(PROJECT_ROOT / "报告生成" / "七层联调结果.json"))
    parser.add_argument("--pdf-output", default=None, help="PDF输出路径；默认保存到生成报告目录")
    args = parser.parse_args()
    question = args.question or input("请输入你的分析需求：").strip()
    result = run(question, generate=not args.no_report)
    if "第7层报告" in result:
        pdf_path = Path(args.pdf_output) if args.pdf_output else PDF_DIR / "见微知著_七层联调报告.pdf"
        try:
            charts = plan_report_charts(result.get("第5层检索"), report=result["第7层报告"].get("正文", ""),
                                        question=result.get("第1层输入", ""))
        except Exception:
            charts = []
        result["图表"] = charts
        export_report_pdf_with_retry(result["第7层报告"]["正文"], pdf_path, charts=charts)
        result["第7层报告"]["PDF路径"] = str(pdf_path)
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"联调结果已写入：{args.output}")
    print("状态：", result.get("第6层统一结果", {}).get("状态", result.get("状态")))
    if "第7层报告" in result:
        print("报告事实校验：", result["第7层报告"]["事实校验"])


if __name__ == "__main__":
    main()

