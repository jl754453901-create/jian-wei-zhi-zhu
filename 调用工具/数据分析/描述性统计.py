"""金融数据的描述性统计。"""
from __future__ import annotations

import argparse
import pandas as pd

from 公共工具 import emit, numeric_frame, read_table


def analyze(df: pd.DataFrame, columns: list[str] | None = None) -> dict:
    data = numeric_frame(df, columns)
    result = {}
    for col in data.columns:
        s = data[col].dropna()
        if s.empty:
            continue
        result[str(col)] = {
            "样本数": int(s.size), "均值": float(s.mean()), "中位数": float(s.median()),
            "标准差": float(s.std(ddof=1)) if len(s) > 1 else None,
            "最小值": float(s.min()), "最大值": float(s.max()),
            "P25": float(s.quantile(.25)), "P75": float(s.quantile(.75)),
            "偏度": float(s.skew()) if len(s) > 2 else None,
            "峰度": float(s.kurt()) if len(s) > 3 else None,
            "变异系数": float(s.std(ddof=1) / s.mean()) if len(s) > 1 and s.mean() != 0 else None,
        }
    return {"字段统计": result}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("--columns", nargs="*")
    args = parser.parse_args(); emit(analyze(read_table(args.file), args.columns))

