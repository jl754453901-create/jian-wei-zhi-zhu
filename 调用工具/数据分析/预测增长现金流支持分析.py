"""用收入预测和历史经营现金流比较增长支撑。"""
import pandas as pd
from TOPSIS综合评价 import analyze as topsis
from 预测方法比较 import annual_series, forecast
from 公共工具 import numeric_frame, pick


def analyze(df, columns, target_year, mode="支持"):
    rows = []
    last_year = max(int(column.rsplit("_", 1)[1]) for column in columns)
    values = numeric_frame(df.reindex(columns=columns), columns)
    for index, row in values.iterrows():
        series = annual_series(row, columns)
        revenue = pick(series, "营业收入")
        cash = pick(series, "经营活动现金流净额")
        shared = sorted(set(revenue) & set(cash))
        ratios = [cash[year] / revenue[year] for year in shared if revenue[year] > 0]
        prediction = forecast(revenue, target_year)
        if prediction is None or len(ratios) < 3 or prediction["基准年值"] <= 0 or last_year not in shared:
            continue
        growth = prediction["线性趋势预测"] / prediction["基准年值"] - 1
        rows.append({"公司名": df.at[index, "公司名"], "收入预测": prediction["线性趋势预测"],
                     "基准年份": prediction["基准年份"], "预测累计增长率": growth,
                     "历史现金流收入比中位数": float(pd.Series(ratios).median()),
                     "正现金流年份占比": sum(ratio > 0 for ratio in ratios) / len(ratios),
                     "可比历史年份": shared})
    ranking = []
    positive = pd.DataFrame([row for row in rows if row["预测累计增长率"] > 0])
    if len(positive) >= 2:
        dimensions = ["历史现金流收入比中位数", "正现金流年份占比"]
        dimensions = [field for field in dimensions if positive[field].nunique() > 1]
        if dimensions:
            ranking = topsis(positive, "公司名", dimensions)["结果"]
    return {"目标年份": target_year, "结果": rows, "现金流支持排序": ranking,
            "说明": "在预测收入正增长的公司中，按历史现金流收入比和正现金流年份占比衡量支持程度。"}
