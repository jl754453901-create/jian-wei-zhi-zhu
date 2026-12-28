"""第四层：把需求拆分结果转换成工具调用计划。"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "意图识别"))
sys.path.insert(0, str(PROJECT_ROOT / "调用工具" / "数据分析"))

from 需求拆分模块.需求拆分器 import split_request
from 工具注册表 import TOOLS


TOOL_BY_TASK = {
    "检查数据完整性": "数据质量检查",
    "计算增长率": "增长率分析",
    "计算净利率": "财务比率分析",
    "比较ROE": "分组比较",
    "计算现金流收入比": "现金流质量分析",
    "计算现金流利润比": "现金流质量分析",
    "横向比较指标集": "分组比较",
    "构造综合评价指标集": "TOPSIS综合评价",
    "检验指标相关性": "相关性分析",
    "构造回归变量": "线性回归",
    "检测异常观测": "机器学习异常检测",
    "构造公司特征并分组": "聚类分析",
    "构造时间趋势": "时间序列趋势分析",
}

# 工具的真实函数参数协议。模型可以用自然语言理解工具，但最终必须归一化为这些参数名。
TOOL_ARGUMENTS = {
    "数据读取": set(),
    "数据质量检查": set(),
    "描述性统计": {"columns"},
    "增长率分析": {"current_cols", "previous_cols"},
    "财务比率分析": {"revenue", "profit", "assets", "equity", "invested_equity"},
    "现金流质量分析": {"cashflow", "revenue", "profit"},
    "分组比较": {"group_col", "value_cols"},
    "相关性分析": {"columns"},
    "线性回归": {"y_col", "x_cols"},
    "机器学习异常检测": {"columns", "contamination"},
    "聚类分析": {"columns", "n_clusters"},
    "TOPSIS综合评价": {"id_col", "columns", "weights", "cost_columns"},
    "时间序列趋势分析": {"time_col", "value_col", "window"},
}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


def _normalize_model_args(tool_name: str, args: dict[str, Any]) -> dict[str, Any] | None:
    """把模型常见的语义化参数名转换为工具函数的真实参数名。"""
    aliases = {
        "current_period_field": "current_cols",
        "current_field": "current_cols",
        "current_fields": "current_cols",
        "previous_period_field": "previous_cols",
        "previous_field": "previous_cols",
        "previous_fields": "previous_cols",
        "revenue_field": "revenue",
        "profit_field": "profit",
        "cashflow_field": "cashflow",
        "cash_flow_field": "cashflow",
        "check_fields": "columns",
        "required_fields": "columns",
        "metrics": "columns",
        "metric_fields": "columns",
        "value_fields": "value_cols",
        "group_field": "group_col",
        "dependent_variable": "y_col",
        "independent_variables": "x_cols",
    }
    normalized: dict[str, Any] = {}
    for key, value in args.items():
        canonical = aliases.get(key, key)
        if canonical in TOOL_ARGUMENTS.get(tool_name, set()):
            normalized[canonical] = value
    if tool_name in {"数据读取", "数据质量检查"}:
        return {}
    if tool_name not in TOOL_ARGUMENTS:
        return None
    required = {
        "增长率分析": {"current_cols", "previous_cols"},
        "分组比较": {"group_col", "value_cols"},
        "相关性分析": {"columns"},
        "机器学习异常检测": {"columns"},
        "聚类分析": {"columns"},
    }.get(tool_name, set())
    if not required.issubset(normalized):
        return None
    for key in {"current_cols", "previous_cols", "columns", "value_cols", "x_cols", "cost_columns"}:
        if key in normalized:
            normalized[key] = _as_list(normalized[key])
    return normalized


def _tool_params(task: dict[str, Any]) -> dict[str, Any]:
    name = task["子任务"]
    if "工具" in task:
        params = {"columns": task["指标字段"], "mode": task["计算方式"]}
        if task.get("目标年份") is not None:
            params["target_year"] = task["目标年份"]
        if task["工具"] == "预测方法比较":
            params["rank_growth"] = task["比较预测增速"]
        return params
    if name == "计算增长率":
        return {"current_cols": [task["当前字段"]], "previous_cols": [task["对比字段"]]}
    if name == "计算净利率":
        return {"revenue": task["分母"], "profit": task["分子"]}
    if name == "比较ROE":
        return {"group_col": "公司名", "value_cols": [task["字段"]]}
    if name == "计算现金流收入比":
        return {"cashflow": task["现金流字段"], "revenue": task["收入字段"]}
    if name == "计算现金流利润比":
        return {"cashflow": task["现金流字段"], "profit": task["利润字段"]}
    if name == "横向比较指标集":
        return {"group_col": "公司名", "value_cols": task.get("指标字段", [])}
    if name in {"检验指标相关性", "构造公司特征并分组", "检测异常观测"}:
        return {"columns": task.get("指标字段", task.get("候选字段", []))}
    if name == "构造综合评价指标集":
        return {"id_col": "公司名", "columns": task["指标字段"]}
    if name == "构造回归变量":
        return {"候选字段": task.get("候选字段", []), "待确认": task.get("待确认")}
    if name == "构造时间趋势":
        return {"columns": task.get("指标字段", [])}
    return {}


def _llm_steps(decomposition: dict[str, Any]) -> list[dict[str, Any]] | None:
    if os.getenv("AGENT_USE_LLM_PLANNER", "true").lower() != "true":
        return None
    try:
        from 大模型适配.ark_client import get_client
        tool_catalog = [{"工具名": name, **meta} for name, meta in TOOLS.items()]
        prompt = (
            "根据需求拆分结果自主生成工具调用计划。只输出JSON，不要输出Markdown。\n"
            "要求：工具名必须来自工具目录；参数必须是JSON对象；不要编造字段；如果信息不足，返回needs_clarification。\n"
            f"需求拆分：{json.dumps(decomposition, ensure_ascii=False)}\n"
            f"工具目录：{json.dumps(tool_catalog, ensure_ascii=False)}\n"
            "输出格式：{\"status\":\"ready/needs_clarification\",\"steps\":[{\"tool\":\"工具名\",\"arguments\":{}}],\"missing\":[]}"
        )
        result = get_client("plan").generate_json("你是数据分析Agent的工具规划器。", prompt)
        steps = result.get("steps")
        if result.get("status") == "needs_clarification" or not isinstance(steps, list):
            return None
        valid = []
        for step in steps:
            if not isinstance(step, dict) or step.get("tool") not in TOOLS or not isinstance(step.get("arguments", {}), dict):
                return None
            normalized_args = _normalize_model_args(step["tool"], step.get("arguments", {}))
            if normalized_args is None:
                return None
            valid.append({"tool": step["tool"], "arguments": normalized_args})
        # 模型给出的步骤如果全部没有可用参数（例如 财务比率分析{} ），这份计划无法落到具体字段，
        # 直接判为无效，交给下面的确定性规划兜底。
        if not valid or not any(step["arguments"] for step in valid):
            return None
        return valid or None
    except Exception:
        return None


def plan_request(text: str, available_columns: list[str] | None = None,
                 available_companies: list[str] | None = None) -> dict[str, Any]:
    decomposition = split_request(text, available_columns, available_companies)
    model_steps = None if decomposition.get("任务ID") else _llm_steps(decomposition)
    if model_steps is not None:
        retrieval_fields: list[str] = []
        steps = []
        for index, step in enumerate(model_steps, start=1):
            tool_name = step["tool"]
            params = step.get("arguments", {})
            for value in params.values():
                if isinstance(value, str) and value in (available_columns or []):
                    retrieval_fields.append(value)
                elif isinstance(value, list):
                    retrieval_fields.extend(item for item in value if item in (available_columns or []))
            steps.append({"步骤": index, "状态": "待执行", "工具": tool_name, "工具文件": TOOLS[tool_name]["文件"], "参数": params, "依赖": ["数据检索", "数据质量检查"], "规划来源": "Doubao-Seed-Evolving"})
        retrieval_fields = list(dict.fromkeys(retrieval_fields))
        # 模型计划里一个可用字段都没落到：回落确定性规划，避免第5层检索为空把整条链路打成降级稿。
        if retrieval_fields or not available_columns:
            return {"状态": decomposition["状态"], "原始问题": text, "需求拆分": decomposition, "数据检索": {"对象": decomposition["意图"].get("对象", []), "字段": retrieval_fields}, "分析步骤": steps, "规划来源": "Doubao-Seed-Evolving", "说明": "模型生成计划，经过工具名称和参数结构校验。"}
    steps = []
    retrieval_fields: list[str] = []
    for index, task in enumerate(decomposition.get("子任务", []), start=1):
        task_name = task["子任务"]
        tool_name = task.get("工具") or TOOL_BY_TASK.get(task_name)
        if tool_name not in TOOLS:
            steps.append({"步骤": index, "状态": "无法规划", "子任务": task_name, "原因": "没有匹配的分析工具"})
            continue
        params = _tool_params(task)
        fields = []
        for value in params.values():
            if isinstance(value, str) and value in (available_columns or []):
                fields.append(value)
            elif isinstance(value, list):
                fields.extend(item for item in value if item in (available_columns or []))
        retrieval_fields.extend(fields)
        steps.append({
            "步骤": index,
            "状态": "待执行",
            "子任务": task_name,
            "工具": tool_name,
            "工具文件": TOOLS[tool_name]["文件"],
            "参数": params,
            "依赖": ["数据检索", "数据质量检查"],
        })
    retrieval_fields = list(dict.fromkeys(retrieval_fields))
    if available_columns and not retrieval_fields:
        retrieval_fields = [column for column in available_columns if column != "公司名"]
    return {
        "状态": decomposition["状态"],
        "原始问题": text,
        "需求拆分": decomposition,
        "数据检索": {"对象": decomposition["意图"].get("对象", []), "字段": retrieval_fields},
        "分析步骤": steps,
        "说明": "本层只生成计划，不读取数据、不执行分析工具。",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("text")
    parser.add_argument("--columns", nargs="*")
    parser.add_argument("--companies", nargs="*")
    args = parser.parse_args()
    print(json.dumps(plan_request(args.text, args.columns, args.companies), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

