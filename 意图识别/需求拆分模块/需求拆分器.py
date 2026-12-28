"""意图识别 + 需求拆分层。

输入自然语言，输出结构化分析需求；本层不执行计算，也不直接运行工具。
第4层再根据 ``子任务`` 选择工具并安排顺序。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

INTENT_MODULE_DIR = Path(__file__).resolve().parents[1] / "意图识别模块"
sys.path.insert(0, str(INTENT_MODULE_DIR))
from 意图识别器 import TASK_BY_ID, normalize, normalize_years, recognize
from 指标命名 import graph_name

# 图谱标准名：拆分出的字段名必须与图谱“指标定义.名称”逐字一致，否则下游取数会空手而归。
利润指标 = graph_name("归母净利润")
现金流指标 = graph_name("经营活动现金流净额")

# 派生指标不直接出现在数据字段里，但可以由图谱语义层的“依赖”关系解析出来：
# (指标定义:净利率)-[:依赖]->(归属于上市公司股东的净利润, 营业收入)。
# 依赖名必须与图谱里的“指标定义.名称”逐字一致，否则会静默跳过、导致本层漏拆子任务。
DERIVED_METRICS: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {
    "净利率": ("计算净利率", (("分子", "归属于上市公司股东的净利润"), ("分母", "营业收入"))),
    "现金流收入比": ("计算现金流收入比", (("现金流字段", "经营活动产生的现金流量净额"), ("收入字段", "营业收入"))),
    "现金流利润比": ("计算现金流利润比", (("现金流字段", "经营活动产生的现金流量净额"), ("利润字段", "归属于上市公司股东的净利润"))),
}


def _target_year(intent: dict[str, Any], available_columns: list[str] | None) -> int:
    """优先用问题里的年份，其次取数据中最近的可比较年份。"""
    years = sorted(int(y) for y in intent.get("时间范围", []) if str(y).isdigit())
    available = sorted({int(match.group(1)) for column in (available_columns or [])
                        for match in [re.search(r"_(20\d{2})$", column)] if match})
    if years:
        target = years[-1]
    else:
        target = available[-1] if available else 2025
    if available and target not in available:
        target = min(available, key=lambda year: abs(year - target))
    return target


def _has(fields: list[str], *names: str) -> bool:
    return any(name in fields for name in names)


def _available_pair(fields: list[str], current: str, previous: str) -> bool:
    return current in fields and previous in fields


def split_request(text: str, available_columns: list[str] | None = None,
                  available_companies: list[str] | None = None) -> dict[str, Any]:
    text = normalize_years(text)
    intent = recognize(text, available_columns, available_companies)
    fields = intent.get("指标字段", [])
    intent_type = intent.get("任务类型")
    task_id = intent.get("任务ID")
    subtasks: list[dict[str, Any]] = []
    data_requirements: list[dict[str, Any]] = []

    # 派生指标（净利率等）不在字段词典里，按语义层依赖补齐基础字段，否则会被误判为“需要澄清”。
    target_year = _target_year(intent, available_columns)
    normalized = normalize(text)
    derived_hits: list[dict[str, Any]] = []
    for name, (subtask_name, deps) in DERIVED_METRICS.items():
        if name not in normalized:
            continue
        needed = [f"{metric}_{target_year}" for _, metric in deps]
        if available_columns and not all(field in available_columns for field in needed):
            continue
        derived_hits.append({"名称": name, "子任务": subtask_name,
                             "参数": {role: f"{metric}_{target_year}" for role, metric in deps},
                             "字段": needed})
    if derived_hits:
        fields = list(dict.fromkeys(fields + [field for hit in derived_hits for field in hit["字段"]]))
        intent["指标字段"] = fields

    task = TASK_BY_ID.get(task_id, {})
    if task:
        subtasks.append({"子任务": task_id, "工具": task["计算工具"],
                         "指标字段": fields, "计算方式": task["计算方式"],
                         "比较预测增速": intent.get("比较预测增速", False),
                         "目标年份": intent.get("目标年份"),
                         "比较对象": intent.get("对象")})
    elif intent_type == "数据质量检查":
        subtasks.append({"子任务": "检查数据完整性", "目标": ["缺失值", "重复值", "异常字段"]})
    elif intent_type == "投资筛选":
        if len(fields) >= 2:
            subtasks.append({
                "子任务": "横向比较指标集",
                "指标字段": fields,
                "比较对象": intent.get("对象"),
                "输出形式": "投资比较与理由",
                "决策年份": intent.get("决策年份"),
                "数据截止年份": intent.get("数据截止年份"),
            })
        else:
            data_requirements.append({
                "需要字段": "至少两个可比经营指标",
                "原因": "投资筛选需要用经营表现、盈利能力和现金流等指标进行比较",
            })
    elif fields and (intent_type in {"指标查询", "规模比较", "趋势分析"} or
                     intent_type == "增长分析" and all(
                         field.rsplit("_", 1)[0].endswith(("同比增长率", "同比变动"))
                         for field in fields
                     )):
        subtasks.append({"子任务": "横向比较指标集", "指标字段": fields})
    elif intent_type == "增长分析":
        years = sorted(int(y) for y in intent.get("时间范围", []) if str(y).isdigit())
        if len(years) >= 2 and not any(word in text for word in ("同比", "环比")):
            periods = [(years[-1], years[0])]
        else:
            periods = [(year, year - 1) for year in reversed(years or [2025])]
        metrics = dict.fromkeys(field.rsplit("_", 1)[0] for field in fields)
        pairs = [(f"{metric}_{current}", f"{metric}_{prior}", f"{metric}增长率")
                 for current, prior in periods for metric in metrics]
        for current, previous, target in pairs:
            if _available_pair(fields, current, previous):
                subtasks.append({"子任务": "计算增长率", "目标指标": target, "当前字段": current, "对比字段": previous})
        if not subtasks:
            data_requirements.append({"需要字段": "当前期和对比期同一指标", "原因": "增长率至少需要两个期间的数据"})
    elif intent_type == "盈利能力分析":
        if _has(fields, f"营业收入_{target_year}", f"{利润指标}_{target_year}"):
            subtasks.append({"子任务": "计算净利率", "分子": f"{利润指标}_{target_year}",
                            "分母": f"营业收入_{target_year}"})
        if _has(fields, f"加权平均净资产收益率_{target_year}"):
            subtasks.append({"子任务": "比较ROE", "字段": f"加权平均净资产收益率_{target_year}"})
        if not subtasks:
            data_requirements.append({"需要字段": "营业收入、归母净利润或ROE", "原因": "盈利能力分析缺少必要字段"})
    elif intent_type == "现金流分析":
        if _has(fields, f"{现金流指标}_{target_year}") and _has(fields, f"营业收入_{target_year}"):
            subtasks.append({"子任务": "计算现金流收入比", "现金流字段": f"{现金流指标}_{target_year}",
                            "收入字段": f"营业收入_{target_year}"})
        if _has(fields, f"{现金流指标}_{target_year}") and _has(fields, f"{利润指标}_{target_year}"):
            subtasks.append({"子任务": "计算现金流利润比", "现金流字段": f"{现金流指标}_{target_year}",
                            "利润字段": f"{利润指标}_{target_year}"})
        if not subtasks:
            data_requirements.append({"需要字段": "经营活动现金流，以及收入或利润", "原因": "现金流质量需要分母进行对比"})
    elif intent_type == "综合评价":
        default_candidates = ["营业收入_2025", f"{利润指标}_2025", f"{现金流指标}_2025",
                              "基本每股收益_2025", f"加权平均净资产收益率_2025"]
        selected = [field for field in default_candidates if field in (available_columns or fields)]
        if len(selected) >= 2:
            subtasks.append({"子任务": "构造综合评价指标集", "指标字段": selected, "评价对象": intent.get("对象")})
        else:
            data_requirements.append({"需要字段": "至少两个可比数值指标", "原因": "综合评价不能只有一个指标"})
    elif intent_type == "相关性分析":
        if len(fields) >= 2:
            subtasks.append({"子任务": "检验指标相关性", "指标字段": fields})
        else:
            data_requirements.append({"需要字段": "至少两个数值指标", "原因": "相关性分析需要成对变量"})
    elif intent_type == "回归分析":
        if len(fields) >= 2:
            subtasks.append({"子任务": "构造回归变量", "候选字段": fields, "待确认": "需要确定因变量和自变量"})
        else:
            data_requirements.append({"需要字段": "因变量和至少一个自变量", "原因": "回归分析需要明确变量角色"})
    elif intent_type == "异常检测":
        if fields:
            subtasks.append({"子任务": "检测异常观测", "指标字段": fields})
        else:
            data_requirements.append({"需要字段": "一个或多个数值指标", "原因": "异常检测需要数值特征"})
    elif intent_type == "聚类分析":
        if len(fields) >= 2:
            subtasks.append({"子任务": "构造公司特征并分组", "指标字段": fields})
        else:
            data_requirements.append({"需要字段": "至少两个数值指标", "原因": "聚类需要多维特征"})
    elif intent_type == "趋势分析":
        if fields:
            subtasks.append({"子任务": "构造时间趋势", "指标字段": fields})
        else:
            data_requirements.append({"需要字段": "时间字段和数值指标", "原因": "趋势分析需要时间维度"})

    # 语义层解析出的派生指标补齐为可执行子任务（题目点名“净利率”时不再要求澄清）。
    for hit in derived_hits:
        if not any(task["子任务"] == hit["子任务"] for task in subtasks):
            subtasks.append({"子任务": hit["子任务"], **hit["参数"]})
            data_requirements = [item for item in data_requirements
                                 if "缺少必要字段" not in item.get("原因", "")]

    # 一句话明确比较多个指标时，保留整体比较任务，避免被某一个指标意图覆盖。
    if intent.get("分析动作") == "横向比较" and len(fields) >= 2 and not any(
        task["子任务"] == "横向比较指标集" for task in subtasks
    ):
        subtasks.append({"子任务": "横向比较指标集", "指标字段": fields, "比较对象": intent.get("对象")})

    if intent.get("对象") and intent.get("分析动作") in {"横向比较", "排名"} and subtasks:
        for task in subtasks:
            task["比较对象"] = intent["对象"]
            task["输出形式"] = intent.get("输出形式")

    status = intent.get("状态", "需要澄清")
    # 只要“缺指标”这一项被语义层补上了，就不该再拦用户。
    if subtasks and status != "已识别" and set(intent.get("缺失信息", [])) <= {"分析指标"}:
        status = "已识别"
        intent["缺失信息"] = [item for item in intent.get("缺失信息", []) if item != "分析指标"]
        intent["待确认问题"] = [q for q in intent.get("待确认问题", []) if "你想分析" not in q]
        intent["状态"] = "已识别"
    if data_requirements and status == "已识别":
        status = "需要补充数据"
    return {"状态": status, "原始问题": text, "意图": intent, "任务ID": task_id,
            "任务定义": task.get("定义", ""), "子任务": subtasks,
            "数据需求": data_requirements, "说明": "本层只完成理解和拆分，不执行计算；工具选择和执行顺序由第4层负责。"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("text", help="用户自然语言问题")
    parser.add_argument("--columns", nargs="*", help="当前数据集字段名")
    parser.add_argument("--companies", nargs="*", help="当前数据集公司名")
    args = parser.parse_args()
    print(json.dumps(split_request(args.text, args.columns, args.companies), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

