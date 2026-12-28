"""IQR 与 Z-score 双重异常值检测。"""
from __future__ import annotations

import argparse
import pandas as pd
from scipy import stats

from 公共工具 import emit, numeric_frame, read_table


def analyze(df: pd.DataFrame, columns: list[str] | None = None, z_threshold: float = 3.0) -> dict:
    data = numeric_frame(df, columns)
    result = {}
    for col in data.columns:
        s = data[col].dropna()
        if len(s) < 4:
            result[str(col)] = {"样本数": int(len(s)), "可检测": False}
            continue
        q1, q3 = s.quantile([0.25, 0.75]); iqr = q3 - q1
        iqr_mask = (s < q1 - 1.5 * iqr) | (s > q3 + 1.5 * iqr)
        z = pd.Series(stats.zscore(s, nan_policy="omit"), index=s.index)
        z_mask = z.abs() > z_threshold
        result[str(col)] = {
            "样本数": int(len(s)), "IQR异常数": int(iqr_mask.sum()), "Z分数异常数": int(z_mask.sum()),
            "IQR下界": float(q1 - 1.5 * iqr), "IQR上界": float(q3 + 1.5 * iqr),
            "IQR异常索引": [int(i) for i in s.index[iqr_mask][:100]],
        }
    return {"方法": "IQR(1.5倍四分位距)+Z-score", "结果": result}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("--columns", nargs="*")
    args = parser.parse_args(); emit(analyze(read_table(args.file), args.columns))

