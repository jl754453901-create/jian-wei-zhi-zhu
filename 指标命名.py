"""指标名称的唯一口径表：图谱标准名 ↔ 业务短名。

图谱里的“指标定义.名称”是唯一事实（例如 归属于上市公司股东的净利润），
而任务目录、意图规则和分析工具习惯写业务短名（例如 归母净利润）。
两套叫法只要逐字比较就会静默失配——任务被判定“图谱没有这个指标”而淘汰，
工具则拿到空序列、算出空结果。本模块把两套叫法收敛到一处：

1. 校验层用 ``graph_name`` / ``graph_field`` 把短名折成图谱标准名；
2. 工具层用 ``pick`` 从 annual_series 结果里按任一叫法取值；
3. ``NOT_IN_GRAPH`` 明确记录图谱确实没有收录的指标，避免把它误当成笔误。
"""
from __future__ import annotations

from typing import Iterable

# 业务短名 → 图谱标准名。新增指标时只改这一张表，上下游自动一致。
SHORT_TO_GRAPH = {
    "归母净利润": "归属于上市公司股东的净利润",
    "经营活动现金流净额": "经营活动产生的现金流量净额",
    "总资产": "资产总计",
    "归母净资产": "归属于母公司所有者权益合计",
}

GRAPH_TO_SHORT = {graph: short for short, graph in SHORT_TO_GRAPH.items()}

# 图谱未收录的指标：保留说明，让校验层能解释“这条任务为什么不可执行”，
# 而不是把原因藏在一次逐字比较里。
NOT_IN_GRAPH = {
    "加权平均净资产收益率": "图谱未收录 ROE，只能由净利润 / 归母净资产近似",
    "扣非归母净利润": "图谱未收录扣非口径",
    "稀释每股收益": "图谱未收录稀释每股收益",
    "主营业务收入": "图谱未收录主营业务收入",
}


def graph_name(name: str) -> str:
    """业务短名 → 图谱标准名；已是标准名或未知名称时原样返回。"""
    name = (name or "").strip()
    return SHORT_TO_GRAPH.get(name, name)


def short_name(name: str) -> str:
    """图谱标准名 → 业务短名；已是短名或未知名称时原样返回。"""
    name = (name or "").strip()
    return GRAPH_TO_SHORT.get(name, name)


def _split_field(field: str) -> tuple[str, str]:
    """把“指标_年份”拆成指标与年份；没有年份后缀时年份为空串。"""
    metric, _, year = (field or "").strip().rpartition("_")
    return (metric, year) if metric and year.isdigit() else ((field or "").strip(), "")


def graph_field(field: str) -> str:
    """字段名折成图谱写法，例如 归母净利润_2024 → 归属于上市公司股东的净利润_2024。"""
    metric, year = _split_field(field)
    canonical = graph_name(metric)
    return f"{canonical}_{year}" if year else canonical


def short_field(field: str) -> str:
    """字段名折成业务短名写法，例如 总资产_2024 → 总资产_2024。"""
    metric, year = _split_field(field)
    short = short_name(metric)
    return f"{short}_{year}" if year else short


def real_field(field: str, columns: Iterable[str]) -> str | None:
    """在真实字段集合里找出这个指标的实际写法；标准名、短名都算命中。"""
    columns = set(columns or ())
    for candidate in (field, graph_field(field), short_field(field)):
        if candidate in columns:
            return candidate
    return None


def pick(series: dict, name: str, default: dict | None = None) -> dict:
    """按任一叫法从 annual_series 结果里取值，取不到时返回空字典。"""
    for key in (name, graph_name(name), short_name(name)):
        if key in (series or {}):
            return series[key]
    return {} if default is None else default


def graph_metrics(names: Iterable[str], available: Iterable[str]) -> list[str]:
    """只保留图谱里真实存在的指标（统一返回标准名），顺序去重。"""
    available = set(available or ())
    kept: list[str] = []
    for name in names or ():
        canonical = graph_name(name)
        if canonical in available and canonical not in kept:
            kept.append(canonical)
    return kept


def missing_reason(name: str) -> str:
    """图谱缺这个指标时给出原因，便于把“为什么不可执行”写进提示。"""
    return NOT_IN_GRAPH.get((name or "").strip(), "图谱未收录该指标")
