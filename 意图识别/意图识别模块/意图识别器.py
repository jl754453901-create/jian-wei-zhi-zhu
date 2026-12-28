"""根据自然语言选择研究任务，并校验图谱中的公司、指标和年份。

本模块只理解问题，不计算数据、不调用分析工具。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parent
# 当前文件位于 项目根目录/意图识别/意图识别模块。
PROJECT_ROOT = BASE_DIR.parents[1]
sys.path.insert(0, str(PROJECT_ROOT))


def load_json(name: str) -> Any:
    return json.loads((BASE_DIR / name).read_text(encoding="utf-8"))


FIELD_SYNONYMS = load_json("字段同义词.json")
COMPANY_SYNONYMS = load_json("公司名称词典.json")
TASK_DIRECTORY = BASE_DIR.parent / "复杂问题库"
TASK_CATALOG = json.loads((TASK_DIRECTORY / "任务目录.json").read_text(encoding="utf-8"))
QUESTIONS = json.loads((TASK_DIRECTORY / "复合问题100题.json").read_text(encoding="utf-8"))
TASK_BY_ID = {item["任务ID"]: item for item in TASK_CATALOG}
try:
    from .意图模式 import INTENT_PATTERNS, OUTPUT_HINTS
except ImportError:  # 允许直接运行本文件进行命令行测试
    from 意图模式 import INTENT_PATTERNS, OUTPUT_HINTS

# 任务目录和规则用业务短名，图谱字段用标准名，逐字比较会静默失配。
# 所有指标名在进校验前统一折成图谱写法，见 指标命名.py。
from 指标命名 import graph_name, real_field  # noqa: E402


def normalize(text: str) -> str:
    return re.sub(r"\s+", "", text.strip().lower())


def normalize_years(text: str) -> str:
    text = re.sub(r"(?<![\d.])([0-9]{2})(?=\s*年(?!代))", r"20\1", text)
    return re.sub(r"(?<![\d.])([0-9]{2})(?=\s*[-—–至到~～]\s*20[0-9]{2}\s*年)", r"20\1", text)


def detect_years(text: str) -> list[str]:
    years = re.findall(r"(?<!\d)20\d{2}(?!\d)", normalize_years(text))
    return list(dict.fromkeys(years))


def detect_companies(text: str, available_companies: list[str] | None = None) -> list[str]:
    text = normalize(text)
    if available_companies:
        found = []
        for company in sorted(set(available_companies), key=len, reverse=True):
            name = normalize(company)
            if name in text:
                found.append(company)
                text = text.replace(name, "")
        for canonical, aliases in COMPANY_SYNONYMS.items():
            if not any(normalize(alias) in text for alias in aliases):
                continue
            matches = [name for name in available_companies
                       if normalize(name) in {normalize(alias) for alias in aliases}]
            found.extend(matches or [canonical])
        return list(dict.fromkeys(found))
    found = []
    for canonical, aliases in COMPANY_SYNONYMS.items():
        if any(normalize(alias) in text for alias in aliases):
            found.append(canonical)
    return found


def detect_fields(text: str, available_columns: list[str] | None = None) -> list[str]:
    normalized = normalize(text)
    # 字段词典和工具用业务短名（归母净利润_2024），图谱列名是标准名
    # （归属于上市公司股东的净利润_2024）。统一在真实列名里找实际写法，
    # 否则词典里的每一条都会因为逐字比较失败而永远命不中。
    current_columns = list(available_columns) if available_columns is not None else list(FIELD_SYNONYMS)
    found = []
    for field, aliases in FIELD_SYNONYMS.items():
        name = real_field(field, current_columns)
        if name and any(normalize(candidate) in normalized for candidate in (field, name, *aliases)):
            found.append(name)
    mentioned_years = detect_years(text)
    years = mentioned_years[:]
    if len(years) == 2 and re.search(r"20\d{2}\s*(?:年)?\s*(?:[-—–至到~～])\s*20\d{2}", text):
        bounds = sorted(map(int, years))
        years = [str(year) for year in range(bounds[0], bounds[1] + 1)]
    years = years or ["2025"]
    generic_mapping = [
        (r"营业总收入", "营业总收入"),
        (r"主营业务收入", "主营业务收入"),
        (r"(?<!营业总)(?<!主营业务)收入|营收", "营业收入"),
        (r"扣非(?:归母)?净利润", "扣非归母净利润"),
        (r"利润总额", "利润总额"),
        (r"归母净利润|(?<!扣非)(?<!归母)净利润|(?<!净)利润(?!总额)|盈利", "归母净利润"),
        (r"现金流", "经营活动现金流净额"),
        (r"总资产|资产总计", "总资产"),
        (r"净资产(?!收益率)", "归母净资产"),
        (r"净资产收益率|roe", "加权平均净资产收益率"),
        (r"(?<!稀释)每股收益|eps", "基本每股收益"),
        (r"稀释每股收益", "稀释每股收益"),
    ]
    for keyword, field in generic_mapping:
        if re.search(keyword, normalized):
            found.extend(name for year in years
                         if (name := real_field(f"{field}_{year}", current_columns)))
    if "同比" in normalized and "计算" not in normalized:
        reported = []
        for field in found:
            metric, _, year = field.rpartition("_")
            if year in years:
                reported.extend(candidate for suffix in ("同比增长率", "同比变动")
                                if (candidate := f"{metric}{suffix}_{year}") in current_columns)
        if reported:
            return list(dict.fromkeys(reported))
    if len(years) == 1 and any(word in normalized for word in ("增长", "同比", "增速", "下降", "下滑")):
        for field in list(found):
            metric, _, year = field.rpartition("_")
            if year == years[0] and (prior := f"{metric}_{int(year)-1}") in current_columns:
                found.append(prior)
    return list(dict.fromkeys(found))


def detect_intent_type(text: str) -> tuple[str, float, list[str]]:
    normalized = normalize(text)
    scores = {}
    for intent, keywords in INTENT_PATTERNS.items():
        hits = [keyword for keyword in keywords if normalize(keyword) in normalized]
        scores[intent] = (len(hits), hits)
    best, (count, hits) = max(scores.items(), key=lambda item: item[1][0])
    if count == 0:
        return "待澄清", 0.0, []
    confidence = min(0.55 + 0.12 * count, 0.95)
    if best == "综合评价" and any(word in normalized for word in ["比较", "分析"]):
        confidence = min(confidence + 0.05, 0.98)
    return best, confidence, hits


def detect_output(text: str) -> str:
    normalized = normalize(text)
    for output, words in OUTPUT_HINTS.items():
        if any(normalize(word) in normalized for word in words):
            return output
    return "表格加解释"


def required_fields(intent_type: str, text: str) -> list[str]:
    normalized = normalize(text)
    if intent_type == "增长分析":
        return ["至少一个当前期字段和一个对比期字段"]
    if intent_type == "盈利能力分析":
        return ["收入字段", "利润字段或ROE字段"]
    if intent_type == "现金流分析":
        return ["经营活动现金流字段", "收入字段或利润字段"]
    if intent_type == "综合评价":
        return ["至少两个可比数值指标"]
    if intent_type == "投资筛选":
        return ["至少两个可比经营指标", "明确数据截止年份和决策目标"]
    if intent_type in {"相关性分析", "回归分析"}:
        return ["至少两个数值字段"]
    return []


def _recognize_rules(text: str, available_columns: list[str] | None = None,
                     available_companies: list[str] | None = None) -> dict[str, Any]:
    if not text or not text.strip():
        return {"状态": "需要澄清", "原始问题": text, "缺失信息": ["用户问题"], "待确认问题": ["请描述你想分析的指标或问题"]}

    intent_type, confidence, hits = detect_intent_type(text)
    mentioned_years = detect_years(text)
    years = mentioned_years[:]
    companies = detect_companies(text, available_companies)
    fields = detect_fields(text, available_columns)
    output = detect_output(text)
    action = "横向比较" if any(word in normalize(text) for word in ["比较", "对比", "分别", "差异"]) else ("排名" if output == "排名" else "单项分析")
    investment_request = any(word in normalize(text) for word in
                             ("证券投资", "投资哪家", "投资哪家公司", "买哪家公司", "选哪家公司",
                              "投资建议", "投资决策", "值得投资", "投资价值"))
    if investment_request:
        intent_type = "投资筛选"
        action = "投资筛选"
        output = "投资比较与理由"
        if available_columns and not fields:
            available_years = [int(match.group(1)) for column in available_columns
                               for match in [re.search(r"_(20\d{2})$", column)] if match]
            latest_year = max((year for year in available_years if year < date.today().year), default=None)
            defaults = ("营业收入", "归母净利润", "经营活动现金流净额",
                        "加权平均净资产收益率")
            fields = [name for metric in defaults if latest_year
                      and (name := real_field(f"{metric}_{latest_year}", available_columns))]
    if fields and (companies or years) and intent_type == "待澄清":
        intent_type = "指标查询"
    if fields and intent_type == "现金流分析" and re.search(r"多少|是多少|查询", text):
        intent_type = "指标查询"
    missing = []
    questions = []

    if intent_type == "待澄清":
        missing.append("分析目标")
        questions.append("你想查询、比较、排名，还是做增长/盈利/现金流分析？")
    if intent_type not in {"待澄清", "数据质量检查", "描述性统计", "投资筛选"} and not fields:
        missing.append("分析指标")
        questions.append("你想分析收入、利润、现金流、资产还是每股收益？")
    if intent_type in {"增长分析", "趋势分析"} and not years:
        missing.append("时间范围")
        questions.append("请指定分析年份或比较期间，例如2025年同比2024年。")
    if available_columns:
        unknown = [f for f in fields if f not in available_columns]
        if unknown:
            missing.append("数据字段")
            questions.append(f"当前数据中不存在字段：{unknown}")
    if "海外" in normalize(text) and not any("海外" in str(c) for c in (available_columns or [])):
        missing.append("海外业务字段")
        questions.append("当前数据没有海外收入字段，暂时不能判断海外业务增长。")

    if intent_type == "投资筛选" and len(fields) < 2:
        missing.append("可比较经营指标")
        questions.append("当前图谱中可用的可比指标不足，无法进行投资筛选。")
    status = "已识别" if not missing else "需要补充数据" if "数据字段" in missing or "海外业务字段" in missing else "需要澄清"
    return {
        "状态": status,
        "原始问题": text,
        "任务类型": intent_type,
        "命中关键词": hits,
        "对象": companies or ["数据集中的全部公司"],
        "时间范围": mentioned_years,
        "决策年份": mentioned_years[-1] if mentioned_years else None,
        "数据截止年份": max((int(match.group(1)) for column in (available_columns or [])
                              for match in [re.search(r"_(20\d{2})$", column)] if match
                              and int(match.group(1)) < date.today().year), default=None),
        "指标字段": fields,
        "分析动作": action,
        "输出形式": output,
        "必需条件": required_fields(intent_type, text),
        "置信度": confidence,
        "缺失信息": list(dict.fromkeys(missing)),
        "待确认问题": list(dict.fromkeys(questions)),
    }


def _task_examples(task: dict) -> list[str]:
    return [QUESTIONS[number - 1] for number in task["题号"]]


def _fallback_tasks(text: str) -> list[str]:
    from difflib import SequenceMatcher

    query = re.sub(r"[，。！？、？?,.!]", "", normalize(text))
    scores = []
    for task in TASK_CATALOG:
        similarity = max(
            (SequenceMatcher(None, query, re.sub(r"[，。！？、？?,.!]", "", normalize(example))).ratio()
             for example in _task_examples(task)), default=0.0
        )
        if similarity >= 0.48:
            scores.append((similarity, task["任务ID"]))
    return [task_id for _, task_id in sorted(scores, reverse=True)]


def _semantic_request(text: str, companies: list[str], metrics: list[str]) -> dict:
    from 大模型适配.ark_client import get_client

    catalog = [{"任务ID": task["任务ID"], "定义": task["定义"], "示例": _task_examples(task)[:2]}
               for task in TASK_CATALOG]
    prompt = (
        "从任务目录按整句语境选择最多三个候选任务ID，按相关性排序。"
        "明显的普通查询或同比计算可以用单指标横向查询。"
        "单问增长最快且没指定指标时，按营业收入增速理解。"
        "未来、预期、预测另填未来=true。收益和效益在公司年报语境通常指盈利能力，"
        "具体说了每股收益、ROE或净利润时优先识别那个指标。"
        "保留推导概念和它们的关系，不生成数据库字段、工具或可执行代码。"
        "仅列原句明确指向的公司，未指定公司时返回空数组。"
        "输出JSON，结构为 {\"候选任务\":[],\"公司\":[],\"指标\":[],\"语义变量\":[],"
        "\"变量关系\":\"\",\"未来\":false}。\n"
        f"任务目录：{json.dumps(catalog, ensure_ascii=False)}\n"
        f"公司目录：{json.dumps(companies, ensure_ascii=False)}\n"
        f"指标目录：{json.dumps(metrics, ensure_ascii=False)}\n"
        f"用户原话：{json.dumps(text, ensure_ascii=False)}"
    )
    return get_client("intent").generate_json("识别上市公司年报研究任务。", prompt)


def _strings(candidate: dict, key: str) -> list[str]:
    values = candidate.get(key)
    return [value for value in values if isinstance(value, str)] if isinstance(values, list) else []


def recognize(text: str, available_columns: list[str] | None = None,
              available_companies: list[str] | None = None) -> dict[str, Any]:
    if not text.strip():
        return _recognize_rules(text, available_columns, available_companies)

    text = normalize_years(text)
    columns = set(available_columns if available_columns is not None else FIELD_SYNONYMS)
    metrics = {metric for metric, _, year in (field.rpartition("_") for field in columns)
               if re.fullmatch(r"20\d{2}", year)}
    years = sorted({int(field.rsplit("_", 1)[1]) for field in columns
                    if re.search(r"_20\d{2}$", field)})
    mentioned = [int(year) for year in detect_years(text)]
    cutoff = years[-1] if years else None
    semantic = {}
    source = "本地任务匹配"
    if os.getenv("AGENT_USE_LLM", "true").lower() == "true":
        try:
            semantic = _semantic_request(text, available_companies or [], sorted(metrics))
            source = "Doubao-Seed-Evolving"
        except Exception:
            pass

    legacy = _recognize_rules(text, available_columns, available_companies)
    if "海外业务字段" in legacy.get("缺失信息", []):
        return legacy
    named = detect_companies(text, available_companies)
    companies = [company for company in named if available_companies is None or company in available_companies]
    if not companies:
        companies = [name for name in _strings(semantic, "公司")
                     if name in (available_companies or []) and normalize(name) in normalize(text)]
    unresolved = [name for name in _strings(semantic, "公司")
                  if normalize(name) and normalize(name) in normalize(text)
                  and name not in (available_companies or [])]
    if (named or unresolved) and not companies:
        legacy.update({"状态": "需要补充数据", "待确认问题": ["图谱缺少所指公司的年报数据。"]})
        return legacy

    target = max(mentioned, default=cutoff)
    future_text = bool(re.search(r"未来|明年|预测|预期|外推|乐观.*保守|不同预测方法|利润增长.*不确定", text))
    historical_range = len(mentioned) >= 2 and bool(re.search(r"20\d{2}(?:年)?\s*[-—–至到~～]\s*20\d{2}", text))
    if cutoff and (not mentioned or (historical_range and target <= cutoff and future_text)) and (
        future_text or semantic.get("未来") is True
    ):
        target = date.today().year + 1 if "明年" in text else cutoff + 1
    forecasting = cutoff is not None and target is not None and target > cutoff
    historical = [year for year in years if year <= (cutoff if forecasting else target)] if target else []
    if len(mentioned) >= 2:
        historical = [year for year in historical if year >= min(mentioned)]
    else:
        historical = historical[-5:]

    explicit_metrics = list(dict.fromkeys(
        field.rsplit("_", 1)[0] for field in detect_fields(text, columns)
        if field.rsplit("_", 1)[0] in metrics
    ))
    if not explicit_metrics and forecasting:
        history_text = re.sub(r"20\d{2}(?:年度?)?", "", text)
        explicit_metrics = list(dict.fromkeys(
            field.rsplit("_", 1)[0] for field in detect_fields(f"{history_text}{cutoff}年", columns)
        ))
    selected_metrics = explicit_metrics or [metric for metric in _strings(semantic, "指标") if metric in metrics]
    candidate_ids = [task_id for task_id in _strings(semantic, "候选任务") if task_id in TASK_BY_ID]
    fallback = _fallback_tasks(text)
    if (not forecasting and not selected_metrics and target is not None
            and re.fullmatch(r"(?:请问)?(?:哪家|那家|哪间|哪个|谁家)(?:公司|企业)?(?:20\d{2}年)?"
                             r"(?:增长最快|增速最高)[？?]?", normalize(text))):
        fields = [f"营业收入_{year}" for year in (target, target - 1)]
        if all(field in columns for field in fields):
            return {**legacy, "状态": "已识别", "任务类型": "增长分析",
                    "对象": companies or ["数据集中的全部公司"], "时间范围": [str(target)],
                    "指标字段": fields, "缺失信息": [], "待确认问题": [],
                    "分析假设": ["题目未指定增长指标，采用营业收入同比增速。"],
                    "模型来源": "本地任务匹配", "模型候选": candidate_ids}
    if "现金流" in text and re.search(r"支持|保障|支撑|验证", text) and forecasting:
        fallback.insert(0, "预测增长现金流支持分析")
    elif forecasting and re.search(r"收益|效益|盈利|投资", text) and not explicit_metrics:
        fallback.insert(0, "盈利能力预测比较")
    if forecasting and re.search(r"利润.*(?:收入|营收).*(?:解释|驱动|依赖)|(?:收入|营收|利润率).*(?:依赖|敏感)", text):
        fallback.insert(0, "预测情景敏感性分析")
    if forecasting and re.search(r"异常值|异常年度|异常点|最近一年.*敏感", text):
        fallback.insert(0, "预测情景敏感性分析")

    # The latest full report year is the upper bound for observations. A forecast
    # year is a tool parameter and never becomes a database field name.
    candidates = list(dict.fromkeys([*candidate_ids, *fallback]))
    if not forecasting:
        forecast_modes = {"支持", "方法", "盈利", "情景", "预测"}
        candidates = [task_id for task_id in candidates if TASK_BY_ID[task_id]["计算方式"] not in forecast_modes]
    if forecasting:
        if fallback and fallback[0] == "盈利能力预测比较" and not explicit_metrics:
            candidates = [task_id for task_id in candidates if task_id != "单指标预测"]
        candidates = [task_id for task_id in candidates if TASK_BY_ID[task_id]["计算方式"] in
                      {"支持", "方法", "盈利", "情景", "预测", "资产", "约束"}]
        # 预测必须落在可执行的数学工具上。LLM 候选可能不含预测任务，
        # 始终把本地预测任务纳入候选，由下面按真实历史字段数量校验后择一执行。
        candidates.append("单指标预测")
        if re.search(r"盈利|利润|收益|ROE|净资产收益率", text) and "盈利能力预测比较" not in candidates:
            candidates.append("盈利能力预测比较")
        if re.search(r"现金流|支撑|支持|保障", text) and "预测增长现金流支持分析" not in candidates:
            candidates.append("预测增长现金流支持分析")
    elif (legacy["状态"] == "需要澄清" and not selected_metrics
          and re.search(r"公司|谁家|经营|表现|收益|效益", text)):
        candidates.append("综合经营质量评价")

    for task_id in dict.fromkeys(candidates):
        task = TASK_BY_ID[task_id]
        mode = task["计算方式"]
        if mode == "查询":
            if legacy["状态"] == "已识别":
                break
            continue
        required = task["原始指标"]
        if mode in {"预测", "方法", "情景"} and selected_metrics:
            required = selected_metrics
        elif mode == "盈利" and explicit_metrics and "盈利能力" not in text:
            required = explicit_metrics
        elif mode == "资产" and "净资产" in text:
            required = ["归母净资产", "营业收入", "归母净利润"]
        if mode in {"资产", "传导", "背离"} and re.search(r"ROE|净资产收益率", text, re.I):
            # 图谱未收录 ROE，只有真实存在时才追加；否则整条任务会被判“缺指标”而淘汰，
            # 连带把本来可执行的利润、资产维度一起丢掉。
            roe = graph_name("加权平均净资产收益率")
            if roe in metrics:
                required = list(dict.fromkeys([*required, roe]))
        if mode == "情景" and re.search(r"收入|营收|利润率", text):
            required = ["营业收入", "归母净利润"]
        if mode == "情景" and re.search(r"经营质量|现金流|后续数据", text):
            required = list(dict.fromkeys([*required, "营业收入", "经营活动现金流净额"]))
        # 规则里写的业务短名（归母净利润、总资产）折成图谱标准名后再校验，
        # 与任务目录保持同一口径；未知名称原样保留，让它照常校验失败而不是被静默忽略。
        required = list(dict.fromkeys(graph_name(metric) for metric in required))
        if not required or not historical or any(metric not in metrics for metric in required):
            continue
        run_target = target if forecasting else None
        task_years = historical
        if not forecasting and mode != "趋势" and re.search(r"(?:近|最近)(?:两|2)年", text):
            task_years = historical[-2:]
        fields = [f"{metric}_{year}" for metric in required for year in task_years
                  if f"{metric}_{year}" in columns]
        minimum = 3 if (forecasting and mode not in {"资产", "约束"}) or mode == "趋势" else 2
        if any(sum(f"{metric}_{year}" in columns for year in task_years) < minimum for metric in required):
            continue
        assumptions = [f"按{task_id}处理，原始指标为{'、'.join(required)}。"]
        if mode == "方法" and not selected_metrics:
            assumptions.append("题目未指定排名指标，默认比较营业收入。")
        if forecasting and mode in {"资产", "约束"}:
            assumptions.append(f"用{historical[0]}—{historical[-1]}年数据识别{run_target}年可能面临的资产效率约束。")
        elif forecasting:
            assumptions.append(f"用{historical[0]}—{historical[-1]}年年报数据估算{run_target}年。")
        return {
            "状态": "已识别", "原始问题": text, "任务ID": task_id, "任务类型": task_id,
            "对象": companies or ["数据集中的全部公司"], "时间范围": [str(y) for y in task_years],
            "目标年份": run_target, "数据截止年份": cutoff, "指标字段": fields,
            "比较预测增速": bool(re.search(r"增长率|增速|利润增长|增长最快", text)),
            "语义变量": _strings(semantic, "语义变量") or required,
            "变量关系": semantic.get("变量关系") if isinstance(semantic.get("变量关系"), str) else task["定义"],
            "分析假设": assumptions, "模型来源": source if task_id in candidate_ids else "本地任务匹配",
            "模型候选": candidate_ids,
            "待确认问题": [],
        }

    if forecasting:
        return {**legacy, "状态": "需要补充数据", "目标年份": target,
                "待确认问题": [f"图谱中缺少用于{target}年预测的历史数据。"]}
    if legacy["状态"] != "已识别" and selected_metrics and target:
        fields = [f"{metric}_{target}" for metric in selected_metrics
                  if f"{metric}_{target}" in columns]
        if fields:
            legacy.update({"状态": "已识别", "任务类型": "指标查询", "指标字段": fields,
                           "对象": companies or ["数据集中的全部公司"], "时间范围": [str(target)],
                           "缺失信息": [], "待确认问题": [],
                           "分析假设": [f"按{target}年可查指标比较，查询字段为{'、'.join(fields)}。"]})
    if companies:
        legacy["对象"] = companies
    # 走到这里说明最终任务类型仍来自规则，模型只提供了候选，不能把功劳记给模型。
    # 保留候选清单，便于区分“模型没参与”和“模型参与了但没被采纳”。
    legacy["模型来源"] = "本地任务匹配"
    legacy["模型候选"] = candidate_ids
    return legacy


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("text", nargs="?", help="用户自然语言问题；不填写时进入交互输入")
    parser.add_argument("--columns", nargs="*", help="当前数据集字段名")
    parser.add_argument("--companies", nargs="*", help="当前数据集公司名")
    args = parser.parse_args()
    text = args.text or input("请输入你的分析需求：").strip()
    print(json.dumps(recognize(text, args.columns, args.companies), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

