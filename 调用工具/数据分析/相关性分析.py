"""Pearson、Spearman相关性及显著性检验。"""
from __future__ import annotations

import argparse
import pandas as pd
from scipy import stats

from 公共工具 import emit, numeric_frame, read_table


def analyze(df: pd.DataFrame, columns: list[str] | None = None) -> dict:
    data = numeric_frame(df, columns).dropna(how="all")
    rows = []
    cols = list(data.columns)
    for i, a in enumerate(cols):
        for b in cols[i + 1:]:
            pair = data[[a, b]].dropna()
            if len(pair) < 3:
                continue
            pearson = stats.pearsonr(pair[a], pair[b]); spearman = stats.spearmanr(pair[a], pair[b])
            rows.append({"字段A": a, "字段B": b, "样本数": len(pair), "Pearson_r": pearson.statistic, "Pearson_p": pearson.pvalue, "Spearman_r": spearman.statistic, "Spearman_p": spearman.pvalue})
    return {"结果": rows, "警告": "相关性不等于因果关系；样本量很小时p值不稳定。"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("--columns", nargs="*")
    args = parser.parse_args(); emit(analyze(read_table(args.file), args.columns))

