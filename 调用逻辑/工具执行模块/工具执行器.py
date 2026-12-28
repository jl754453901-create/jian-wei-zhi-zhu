"""第六层工具执行器。

把不同分析脚本的返回值统一为报告层可消费的证据格式。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pandas as pd


PROJECT_ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = PROJECT_ROOT / "调用工具" / "数据分析"


def _sample_count(df: pd.DataFrame) -> int:
    return int(len(df))


def execute_step(step: dict[str, Any], df: pd.DataFrame) -> dict[str, Any]:
    tool_name = step.get("工具")
    tool_file = step.get("工具文件")
    params = step.get("参数", {})
    base = {
        "状态": "失败",
        "工具": tool_name,
        "工具文件": tool_file,
        "输入参数": params,
        "样本数": _sample_count(df),
        "结果": None,
        "证据": {"来源": "调用工具/数据分析", "工具": tool_name, "样本数": _sample_count(df)},
        "警告": [],
        "错误": None,
    }
    if not tool_file:
        base["错误"] = "计划缺少工具文件"
        return base
    path = TOOLS_DIR / tool_file
    if not path.exists():
        base["错误"] = f"工具文件不存在: {path}"
        return base
    try:
        spec = importlib.util.spec_from_file_location(f"tool_{path.stem}", path)
        if spec is None or spec.loader is None:
            raise RuntimeError("无法加载工具模块")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        result = module.analyze(df, **params)
        if not isinstance(result, dict):
            raise TypeError("工具返回值必须是 dict")
        base["状态"] = "成功"
        base["结果"] = result
        base["证据"]["输出字段"] = list(result.keys())
        if result.get("skip"):
            base["警告"].append(result.get("reason", "工具跳过"))
        if result.get("警告"):
            base["警告"].append(result["警告"])
    except Exception as exc:
        base["错误"] = f"{type(exc).__name__}: {exc}"
    return base


def execute_plan(plan: dict[str, Any], data: pd.DataFrame) -> dict[str, Any]:
    results = [execute_step(step, data) for step in plan.get("分析步骤", [])]
    return {
        "状态": "成功" if results and all(item["状态"] == "成功" for item in results) else "部分成功" if any(item["状态"] == "成功" for item in results) else "失败",
        "总步骤": len(results),
        "成功步骤": sum(item["状态"] == "成功" for item in results),
        "结果": results,
    }

