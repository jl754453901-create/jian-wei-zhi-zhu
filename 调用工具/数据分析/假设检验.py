"""两组比较、正态性和非参数检验。"""
from __future__ import annotations

import argparse
import pandas as pd
from scipy import stats

from 公共工具 import emit, read_table


def analyze(df: pd.DataFrame, value_col: str, group_col: str) -> dict:
    groups = [(str(k), v.dropna()) for k, v in df.groupby(group_col)[value_col]]
    normality = [{"组": k, "样本数": len(v), "Shapiro_p": stats.shapiro(v).pvalue if 3 <= len(v) <= 5000 else None} for k, v in groups]
    result = {"正态性": normality, "组数": len(groups)}
    if len(groups) == 2 and all(len(v) >= 2 for _, v in groups):
        a, b = groups[0][1], groups[1][1]
        result["Welch_t检验"] = dict(zip(["统计量", "p值"], stats.ttest_ind(a, b, equal_var=False)))
        result["Mann_Whitney_U"] = dict(zip(["统计量", "p值"], stats.mannwhitneyu(a, b, alternative="two-sided")))
    elif len(groups) > 2 and all(len(v) >= 2 for _, v in groups):
        result["Kruskal_Wallis"] = dict(zip(["统计量", "p值"], stats.kruskal(*(v for _, v in groups))))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("value_col"); parser.add_argument("group_col")
    args = parser.parse_args(); emit(analyze(read_table(args.file), args.value_col, args.group_col))

