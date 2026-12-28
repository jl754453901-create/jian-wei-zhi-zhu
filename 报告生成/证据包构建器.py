"""把意图、检索结果、工具结果和文本证据整理成报告输入。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parent


def build_evidence_pack(question: str, plan: dict[str, Any], retrieved: dict[str, Any],
                       analysis_results: list[dict[str, Any]] | dict[str, Any] | None = None,
                       text_evidence: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    audit = retrieved.get("口径校验") or {}
    filters = retrieved.get("口径过滤") or {}
    constraints = [
        "只能使用证据包中的数字和事实",
        "没有证据的原因解释必须标记为推测或无法判断",
        "说明意图中采用的分析假设、指标和时间口径。历史披露值与模型推算值必须分别标明：年报披露的是已发生事实，预测工具算出的未来值是推算结果，二者不可混写",
        "预测类问题允许使用工具推算出的未来数字（如增长率外推、线性趋势），但必须写明所用工具、输入的历史区间和目标年份，并注明推算值不是公司披露值；不得编造未经工具计算的数字",
        "跨两份年报的金额计算结果与单份年报披露的同比可能因重述而不同",
        "所有外部文本证据保留来源字段",
        "结论章必须落定唯一主结论：在主口径下点名答案、给出与次优的差距和依据数字；"
        "禁止出现「待验证指标」等待办列，禁止用「后续数据会决定」「哪一组更能代表」把结论推给未来数据；"
        "需要补充哪些指标只写在「风险、局限与数据需求」一节",
    ]
    if filters.get("剔除行数"):
        dropped = "、".join(f"{name} {count} 行" for name, count in filters["剔除行数"].items() if count)
        constraints.append(f"取数阶段已排除非合并报表口径：{dropped}；报告中不得把这些被剔除的口径当作公司整体数据")
    if audit.get("状态") == "存在量级异常":
        constraints.append(
            "数据存在量级异常（同字段内相差两个数量级以上）：结论仍要给出明确判断，"
            "但必须用一句话说明该异常如何影响这个指标（例如低利润基数会把比率放大），"
            "边界与适用条件集中写在「风险、局限与数据需求」一节；"
            "不得因为量级异常而放弃排序，也不得在正文写「不适合作为答案」「不能据此判断」这类自我否决句")
    exec_status = analysis_results.get("状态") if isinstance(analysis_results, dict) else None
    failed_steps = [item for item in (analysis_results.get("结果", []) if isinstance(analysis_results, dict) else [])
                    if item.get("状态") != "成功"]
    if failed_steps:
        names = "、".join(str(item.get("工具", "未命名步骤")) for item in failed_steps)
        constraints.append(
            f"以下分析步骤未完成：{names}；报告必须如实说明这些分析缺失及其原因，"
            "不得用其他步骤的结果替代，也不得据此推断缺失项的结论")
    intent_for_pack = plan.get("需求拆分", {}).get("意图", {}) or {}
    target_year = intent_for_pack.get("目标年份") or plan.get("需求拆分", {}).get("目标年份")
    return {
        "用户问题": question,
        "意图": intent_for_pack,
        "预测目标年份": target_year,
        "数据截止年份": intent_for_pack.get("数据截止年份"),
        "分析计划": plan.get("分析步骤", []),
        "执行状态": exec_status,
        "数据检索结果": {
            "数据源": retrieved.get("数据源"),
            "字段": retrieved.get("字段", []),
            "行数": retrieved.get("行数", 0),
            "数据": retrieved.get("数据", []),
            "数值来源": retrieved.get("数值来源", []),
            "缺失字段": retrieved.get("缺失字段", []),
            "口径校验": audit,
            "口径过滤": filters,
            "可比扩展": retrieved.get("可比扩展"),
        },
        "分析结果": analysis_results or [],
        "文本证据": text_evidence or [],
        "证据约束": constraints,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("input_json"); parser.add_argument("output_json")
    args = parser.parse_args()
    source = json.loads(Path(args.input_json).read_text(encoding="utf-8"))
    pack = build_evidence_pack(source["用户问题"], source["分析计划"], source["检索结果"], source.get("分析结果"), source.get("文本证据"))
    Path(args.output_json).write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")

