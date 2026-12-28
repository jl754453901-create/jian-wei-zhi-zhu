"""用历年相邻变化和剔除单年后的斜率观察趋势稳定性。"""
import numpy as np
import pandas as pd
from 预测方法比较 import annual_series, growth_rates
from 公共工具 import numeric_frame


def analyze(df, columns, mode="趋势"):
    results = []
    for index, row in numeric_frame(df.reindex(columns=columns), columns).iterrows():
        for metric, series in annual_series(row, columns).items():
            years, values = np.array(list(series)), np.array(list(series.values()))
            if len(years) < 3:
                continue
            slope = float(np.polyfit(years - years[0], values, 1)[0])
            slope_changes = {int(year): abs(float(np.polyfit(np.delete(years, i) - years[0],
                                                            np.delete(values, i), 1)[0]) - slope)
                             for i, year in enumerate(years)} if len(years) >= 4 else {}
            changes = {year: value - series[year - 1] for year, value in series.items() if year - 1 in series}
            reversals = [year for year, change in changes.items()
                         if year - 1 in changes and change * changes[year - 1] < 0]
            rates = growth_rates(series)
            scale = float(np.median(np.abs(values)))
            relative_slopes = {}
            for i, year in enumerate(years):
                if int(year) in slope_changes:
                    kept = np.delete(values, i)
                    kept_scale = float(np.median(np.abs(kept)))
                    if kept_scale:
                        relative_slopes[int(year)] = float(np.polyfit(np.delete(years, i) - years[0], kept, 1)[0]) / kept_scale
            results.append({"公司名": df.at[index, "公司名"], "指标": metric, "年份": list(series),
                            "斜率": slope, "年度变化": changes, "方向反转年份": reversals,
                            "相对斜率": slope / scale if scale else None,
                            "年度增长率波动": float(np.std(rates)) if len(rates) >= 2 else None,
                            "剔除单年斜率变化": slope_changes, "剔除各年相对斜率": relative_slopes})
    comparisons = []
    for metric in dict.fromkeys(row["指标"] for row in results):
        group = [row for row in results if row["指标"] == metric]
        for year in sorted({year for row in group for year in row["剔除各年相对斜率"]}):
            matched = [row for row in group if row["相对斜率"] is not None and year in row["剔除各年相对斜率"]]
            if len(matched) < 2:
                continue
            scores = pd.DataFrame([(row["相对斜率"], row["剔除各年相对斜率"][year])
                                   for row in matched], columns=["原排名", "剔除后排名"])
            ranks = scores.rank(ascending=False, method="min").astype(int)
            for row, rank in zip(matched, ranks.to_dict("records")):
                if rank["原排名"] != rank["剔除后排名"]:
                    comparisons.append({"公司名": row["公司名"], "指标": metric, "剔除年份": year,
                                        "样本公司数": len(matched), **rank})
    return {"结果": results, "剔除单年排名变化": comparisons,
            "说明": "按相对斜率比较相同样本的排名。方向反转是潜在拐点线索，五年数据不足以确认结构突变。"}
