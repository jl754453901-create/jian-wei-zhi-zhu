"""按公司、行业、年份等分组比较数值字段。"""
from __future__ import annotations

import argparse
import pandas as pd

from 公共工具 import emit, numeric_frame, read_table


def analyze(df: pd.DataFrame, group_col: str, value_cols: list[str]) -> dict:
    if group_col not in df.columns:
        raise ValueError(f"缺少分组字段: {group_col}")
    data = numeric_frame(df, value_cols)
    data[group_col] = df[group_col]
    grouped = data.groupby(group_col, dropna=False)[value_cols].agg(["count", "mean", "median", "std"])
    grouped.columns = [f"{c}_{stat}" for c, stat in grouped.columns]
    return {"分组字段": group_col, "结果": grouped.reset_index().to_dict(orient="records")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("group_col"); parser.add_argument("value_cols", nargs="+")
    args = parser.parse_args(); emit(analyze(read_table(args.file), args.group_col, args.value_cols))

