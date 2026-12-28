"""按明确策略处理缺失值，不默认擅自填补。"""
from __future__ import annotations

import argparse
import pandas as pd

from 公共工具 import emit, read_table


def analyze(df: pd.DataFrame, strategy: str = "report", value: float | None = None) -> dict:
    result = {"策略": strategy, "原始行数": int(len(df)), "字段": {}}
    out = df.copy()
    for col in df.columns:
        n = int(df[col].isna().sum())
        item = {"原缺失数": n, "处理后缺失数": n, "填充值": None}
        if n and strategy != "report":
            if strategy == "drop_rows":
                out = out.dropna(subset=[col])
            elif strategy == "mean" and pd.api.types.is_numeric_dtype(df[col]):
                fill = float(df[col].mean())
                out[col] = out[col].fillna(fill); item["填充值"] = fill
            elif strategy == "median" and pd.api.types.is_numeric_dtype(df[col]):
                fill = float(df[col].median())
                out[col] = out[col].fillna(fill); item["填充值"] = fill
            elif strategy == "value":
                out[col] = out[col].fillna(value); item["填充值"] = value
            item["处理后缺失数"] = int(out[col].isna().sum()) if col in out else 0
        result["字段"][str(col)] = item
    result["处理后行数"] = int(len(out))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("file")
    parser.add_argument("--strategy", choices=["report", "drop_rows", "mean", "median", "value"], default="report")
    parser.add_argument("--value", type=float)
    args = parser.parse_args()
    emit(analyze(read_table(args.file), args.strategy, args.value))

