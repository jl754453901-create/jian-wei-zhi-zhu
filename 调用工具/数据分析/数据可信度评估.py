"""核对同一指标年度的多次披露和数据覆盖。"""
from collections import defaultdict
from decimal import Decimal
import pandas as pd
from 公共工具 import numeric_frame


def analyze(df, columns, mode="证据", disclosures=None, target_year=None):
    data = numeric_frame(df.reindex(columns=columns), columns)
    grouped = defaultdict(list)
    for item in disclosures if disclosures is not None else df.attrs.get("披露记录", []):
        grouped[(item["公司名"], item["指标"], item["数据年份"])].append(item)
    differences = []
    for (company, metric, year), rows in grouped.items():
        unique = {(row["来源年报"], row["调整口径"], row["单位"], row["分析数值"]) for row in rows}
        values = {Decimal(row["分析数值"]) for row in rows}
        units = {row["单位"] for row in rows}
        if len(unique) > 1 and (len(values) > 1 or len(units) > 1):
            differences.append({"公司名": company, "指标": metric, "数据年份": year, "披露记录": rows})
    missing = [{"公司名": df.at[index, "公司名"], "缺失指标年份": row.index[row.isna()].tolist()}
               for index, row in data.iterrows() if row.isna().any()]
    return {"结果": {"披露差异": differences, "缺失数据": missing, "有多个披露记录的指标年度数":
                    sum(len(rows) > 1 for rows in grouped.values())},
            "目标年份": target_year, "说明": "披露差异需结合年报的调整说明确认原因。"}
