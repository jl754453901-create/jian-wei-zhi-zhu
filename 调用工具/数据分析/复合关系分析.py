"""按年度计算收入、利润和经营现金流的变化关系。"""
import numpy as np
import pandas as pd
from TOPSIS综合评价 import analyze as topsis
from 预测方法比较 import annual_series, growth_rates
from 公共工具 import numeric_frame, pick


def analyze(df, columns, mode="背离"):
    companies = []
    for index, row in numeric_frame(df.reindex(columns=columns), columns).iterrows():
        series = annual_series(row, columns)
        revenue = pick(series, "营业收入")
        profit = pick(series, "归母净利润")
        cash = pick(series, "经营活动现金流净额")
        roe = pick(series, "加权平均净资产收益率")
        shared = sorted(set(revenue) & set(profit))
        rows = []
        for year in shared:
            previous = year - 1
            if previous not in shared or min(revenue[previous], revenue[year]) <= 0:
                continue
            sales_change = revenue[year] - revenue[previous]
            profit_change = profit[year] - profit[previous]
            old_margin = profit[previous] / revenue[previous]
            new_margin = profit[year] / revenue[year]
            cash_change = cash[year] - cash[previous] if year in cash and previous in cash else None
            rows.append({"年份": year, "收入变化": sales_change, "利润变化": profit_change,
                         "现金流变化": cash_change, "利润率变化": new_margin - old_margin,
                         "利润变化中收入贡献": sales_change * (old_margin + new_margin) / 2,
                         "利润变化中利润率贡献": (new_margin - old_margin) * (revenue[year] + revenue[previous]) / 2,
                         "收入与利润方向相反": sales_change * profit_change < 0,
                         "利润与现金流方向相反": cash_change * profit_change < 0 if cash_change is not None else None})
            if year in roe and previous in roe:
                rows[-1]["ROE变化百分点"] = roe[year] - roe[previous]
                rows[-1]["收入与ROE同向改善"] = sales_change > 0 and roe[year] > roe[previous]
            if cash_change is not None:
                rows[-1]["收入与现金流方向相反"] = sales_change * cash_change < 0
        cash_ratios = [cash[year] / revenue[year] for year in sorted(cash.keys() & revenue.keys()) if revenue[year] > 0]
        latest = shared[-1] if shared else None
        if latest is None or revenue[latest] <= 0:
            continue
        rates = growth_rates(revenue)
        company = {"公司名": df.at[index, "公司名"], "分类": df.loc[index].get("分类"),
                   "可比年份": shared, "收入增长均值": float(np.mean(rates)) if rates else None,
                   "收入增长波动": float(np.std(rates)) if rates else None,
                   "最近年度收入": revenue[latest], "最近年度利润率": profit[latest] / revenue[latest],
                   "现金流收入比中位数": float(np.median(cash_ratios)) if cash_ratios else None,
                   "现金流收入比波动": float(np.std(cash_ratios)) if len(cash_ratios) >= 2 else None,
                   "最近可比年度": latest, "年度明细": rows}
        profit_rates = growth_rates(profit)
        if profit_rates:
            company["利润增长波动"] = float(np.std(profit_rates))
        if profit[latest] > 0 and latest in cash:
            company["现金流利润比"] = cash[latest] / profit[latest]
        assets = pick(series, "总资产")
        if assets.get(latest, 0) > 0:
            company["收入资产比"] = revenue[latest] / assets[latest]
        companies.append(company)

    scores = []
    peer_groups = []
    dimensions = ["收入增长均值", "最近年度利润率", "现金流收入比中位数"]
    if companies:
        summary = pd.DataFrame(companies)
        if mode == "综合":
            ranked = summary[summary["最近可比年度"] == summary["最近可比年度"].max()].dropna(subset=dimensions)
            varying = [column for column in dimensions if ranked[column].nunique() > 1]
            if len(ranked) >= 2 and varying:
                scores = topsis(ranked, "公司名", varying)["结果"]
                percentiles = ranked.set_index("公司名")[varying].rank(pct=True)
                for result in scores:
                    profiles = percentiles.loc[result["公司名"]]
                    result["指标百分位"] = profiles.to_dict()
                    result["优势指标"] = str(profiles.idxmax())
                    result["短板指标"] = str(profiles.idxmin())
        if mode == "同行":
            for category, group in summary.dropna(subset=["分类"]).groupby("分类"):
                medians = {field: float(group[field].median()) for field in [*dimensions, "收入资产比"]
                           if field in group and group[field].notna().any()}
                spread = {}
                for field in medians:
                    observed = group[field].dropna()
                    if len(observed) >= 3 and observed.abs().median() > 0:
                        spread[field] = float((observed.quantile(.75) - observed.quantile(.25)) / observed.abs().median())
                peer_groups.append({"分类": category, "公司数": len(group), "中位数": medians,
                                    "相对四分位距": spread})
    return {"结果": companies, "综合排名": scores, "同类比较": peer_groups,
            "说明": "利润变化按收入与归母净利率对称分解。方向冲突是差异线索。"}
