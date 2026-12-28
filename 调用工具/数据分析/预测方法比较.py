"""按公司和指标比较年度预测、情景和预测排名。"""
import numpy as np
import pandas as pd
from scipy.stats import kendalltau
from TOPSIS综合评价 import analyze as topsis
from 排名一致性分析 import analyze as compare_ranks
from 公共工具 import numeric_frame, pick, short_name


def annual_series(row, columns):
    series = {}
    for field in columns:
        metric, _, year = field.rpartition("_")
        number = row.get(field)
        if pd.notna(number) and year.isdigit() and np.isfinite(number):
            series.setdefault(metric, {})[int(year)] = float(number)
    return {metric: dict(sorted(values.items())) for metric, values in series.items()}


def growth_rates(series):
    return [value / series[year - 1] - 1 for year, value in series.items()
            if year - 1 in series and series[year - 1] > 0 and value >= 0]


def forecast(series, target_year):
    years = list(series)
    if len(years) < 3 or target_year <= years[-1]:
        return None
    values = list(series.values())
    horizon = target_year - years[-1]
    slope, intercept = np.polyfit(np.asarray(years) - years[-1], values, 1)
    linear = float(intercept + slope * horizon)
    rates = growth_rates(series)
    residual = np.asarray(values) - (slope * (np.asarray(years) - years[-1]) + intercept)
    spread = float(np.std(residual, ddof=2) * np.sqrt(horizon))
    average = float(values[-1] * (1 + np.mean(rates)) ** horizon) if len(rates) >= 2 else None
    return {
        "线性趋势预测": linear, "平均增长率预测": average, "历史年份": years,
        "基准年值": values[-1], "基准年份": years[-1], "保守情景": linear - spread,
        "乐观情景": linear + spread, "情景差值": 2 * spread,
    }


def analyze(df, columns, target_year, mode="方法", rank_growth=False):
    results = []
    last_year_by_metric = {}
    for field in columns:
        metric, _, year = field.rpartition("_")
        if year.isdigit():
            last_year_by_metric[metric] = max(int(year), last_year_by_metric.get(metric, 0))
    values = numeric_frame(df.reindex(columns=columns), columns)
    for index, row in values.iterrows():
        company = df.at[index, "公司名"]
        company_series = annual_series(row, columns)
        for metric, history in company_series.items():
            prediction = forecast(history, target_year)
            if prediction is None or prediction["基准年份"] != last_year_by_metric[metric]:
                continue
            result = {"公司名": company, "分类": df.loc[index].get("分类"), "指标": metric, **prediction}
            base = prediction["基准年值"]
            if rank_growth:
                for method in ("线性趋势", "平均增长率"):
                    value = prediction[f"{method}预测"]
                    result[f"{method}预测累计增速"] = value / base - 1 if base > 0 and value is not None else None
            if mode == "情景":
                prior = forecast(dict(list(history.items())[:-1]), target_year)
                result["剔除最近年度预测变化"] = abs(prediction["线性趋势预测"] - prior["线性趋势预测"]) if prior else None
                if len(history) >= 4:
                    estimate = prediction["线性趋势预测"]
                    effects = {}
                    for year in history:
                        reduced = {period: value for period, value in history.items() if period != year}
                        effects[year] = abs(estimate - forecast(reduced, target_year)["线性趋势预测"])
                    result["剔除各年度预测变化"] = effects
                revenue = forecast(pick(company_series, "营业收入"), target_year)
                sales = pick(company_series, "营业收入")
                cash = pick(company_series, "经营活动现金流净额")
                ratios = [cash[year] / sales[year] for year in sorted(sales.keys() & cash.keys()) if sales[year] > 0]
                if ratios:
                    result["历史现金流收入比中位数"] = float(np.median(ratios))
                    result["正现金流年份占比"] = sum(ratio > 0 for ratio in ratios) / len(ratios)
                scale = abs(prediction["基准年值"])
                result["相对情景差"] = prediction["情景差值"] / scale if scale else None
                if (short_name(metric) == "归母净利润" and revenue and revenue["基准年值"] > 0
                        and revenue["基准年份"] == prediction["基准年份"]):
                    margin = prediction["基准年值"] / revenue["基准年值"]
                    revenue_estimate = revenue["线性趋势预测"]
                    result["按基准净利率估算的利润"] = revenue_estimate * margin
                    result["利润预测减去单按收入外推的利润"] = prediction["线性趋势预测"] - revenue_estimate * margin
                    result["收入增速提高1个百分点的利润变化"] = revenue["基准年值"] * 0.01 * margin
                    result["净利率提高1个百分点的利润变化"] = revenue_estimate * 0.01
            results.append(result)
    comparisons = []
    linear_column = "线性趋势预测累计增速" if rank_growth else "线性趋势预测"
    average_column = "平均增长率预测累计增速" if rank_growth else "平均增长率预测"
    linear_ranks = []
    if results:
        for metric, group in pd.DataFrame(results).groupby("指标"):
            valid = group.dropna(subset=[linear_column])
            ranks = valid[linear_column].rank(ascending=False, method="min")
            linear_ranks.extend({"指标": metric, "公司名": valid.at[index, "公司名"],
                                 "排名": int(rank), "预测": float(valid.at[index, linear_column])}
                                for index, rank in ranks.sort_values().items())
            matched = group.dropna(subset=[average_column, linear_column])
            if len(matched) < 2:
                continue
            ranks = matched[[average_column, linear_column]].rank(ascending=False, method="average")
            if (ranks.nunique() > 1).all():
                info = compare_ranks(ranks, average_column, linear_column)
                info["Kendall系数"] = float(kendalltau(ranks.iloc[:, 0], ranks.iloc[:, 1]).statistic)
            else:
                info = {"排名相关系数": None, "完全一致数量": int((ranks.iloc[:, 0] == ranks.iloc[:, 1]).sum())}
            comparisons.append({"指标": metric, **info, "排名": [
                {"公司名": matched.at[index, "公司名"], "平均增长率排名": float(rank.iloc[0]),
                 "线性趋势排名": float(rank.iloc[1]), "排名差": float(abs(rank.iloc[0] - rank.iloc[1]))}
                for index, rank in ranks.iterrows()
            ]})
    category_scenarios = []
    if mode == "情景" and results:
        frame = pd.DataFrame(results).dropna(subset=["分类"])
        for (category, metric), group in frame.groupby(["分类", "指标"]):
            base = group["基准年值"].abs().replace(0, np.nan)
            spread = (group["情景差值"] / base).dropna()
            if not spread.empty:
                category_scenarios.append({"分类": category, "指标": metric, "公司数": len(spread),
                                           "情景差相对基准值中位数": float(spread.median())})
    score = []
    if mode == "盈利" and results and not rank_growth:
        metrics = list(dict.fromkeys(field.rsplit("_", 1)[0] for field in columns))
        screen = pd.DataFrame(results).pivot(index="公司名", columns="指标", values="线性趋势预测")
        screen = screen.reindex(columns=metrics).dropna().reset_index()
        if len(screen) >= 2:
            rank_metrics = [metric for metric in metrics if screen[metric].nunique() > 1]
            if rank_metrics:
                score = topsis(screen, "公司名", rank_metrics)["结果"]
        elif len(screen) == 1:
            score = [{"公司名": screen.at[0, "公司名"], "说明": "只有一家公司数据齐全"}]
    return {"目标年份": target_year, "结果": results, "方法排名比较": comparisons, "综合预测排名": score,
            "线性趋势排名": linear_ranks, "排序口径": "预测累计增速" if rank_growth else "预测指标水平",
            "分类情景比较": category_scenarios,
            "说明": "情景为线性趋势加减历史残差波动。平均增长率只使用基期为正的连续年度。预测基于历史数据。",
            "警告": None if results else "各公司至少需要三个有效历史年度。"}
