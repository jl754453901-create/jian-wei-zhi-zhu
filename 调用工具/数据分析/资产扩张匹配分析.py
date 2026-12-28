"""比较同公司同年度资产扩张与收入、利润或现金流。"""
import pandas as pd
from 预测方法比较 import annual_series
from 公共工具 import numeric_frame, pick


def analyze(df, columns, mode="资产", target_year=None):
    results = []
    for index, row in numeric_frame(df.reindex(columns=columns), columns).iterrows():
        series = annual_series(row, columns)
        # 优先看归母净资产，图谱没有时退回资产总计；两者在图谱中的标准名不同，取数按别名表解析。
        assets = pick(series, "归母净资产")
        asset_name = "归母净资产"
        if not assets:
            assets, asset_name = pick(series, "总资产"), "总资产"
        revenue = pick(series, "营业收入")
        profit = pick(series, "归母净利润")
        cash = pick(series, "经营活动现金流净额")
        roe = pick(series, "加权平均净资产收益率")
        periods = []
        for year, assets_now in assets.items():
            previous = year - 1
            if min(assets.get(previous, 0), assets_now, revenue.get(previous, 0), revenue.get(year, 0)) <= 0:
                continue
            asset_growth = assets_now / assets[previous] - 1
            sales_growth = revenue[year] / revenue[previous] - 1
            record = {"年份": year, "资产增长率": asset_growth, "收入增长率": sales_growth,
                      "资产增速超出收入增速": asset_growth - sales_growth,
                      "收入资产比": revenue[year] / assets_now,
                      "收入资产比变化": revenue[year] / assets_now - revenue[previous] / assets[previous]}
            if profit.get(previous, 0) > 0 and year in profit:
                record["利润增长率"] = profit[year] / profit[previous] - 1
                record["资产增速超出利润增速"] = asset_growth - record["利润增长率"]
            if year in roe and previous in roe:
                record["ROE变化百分点"] = roe[year] - roe[previous]
            increase = assets_now - assets[previous]
            if year in cash and increase > 0:
                record["经营现金流与资产净增额之比"] = cash[year] / increase
            periods.append(record)
        if periods:
            results.append({"公司名": df.at[index, "公司名"], "资产指标": asset_name, "年度明细": periods,
                            "连续偏快年份数": sum(period["资产增长率"] > 0 and period["资产增速超出收入增速"] > 0
                                                 for period in periods),
                            "最近一期": periods[-1]})
    return {"结果": results, "观察目标年份": target_year,
            "说明": "按已披露数据观察效率与扩张压力。经营现金流与资产净增额之比是观察指标。"}
