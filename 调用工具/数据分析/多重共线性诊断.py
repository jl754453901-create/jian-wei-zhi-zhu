"""VIF多重共线性诊断。"""
from __future__ import annotations

import argparse
import numpy as np
import pandas as pd

from 公共工具 import emit, numeric_frame, read_table


def analyze(df: pd.DataFrame, columns: list[str]) -> dict:
    x = numeric_frame(df, columns).dropna()
    result = []
    for i, col in enumerate(columns):
        y = x[col].to_numpy(); others = [c for c in columns if c != col]
        if len(others) == 0:
            vif = 1.0
        else:
            X = np.column_stack([np.ones(len(x)), x[others].to_numpy()])
            beta, *_ = np.linalg.lstsq(X, y, rcond=None); pred = X @ beta
            sst = ((y-y.mean())**2).sum(); sse = ((y-pred)**2).sum(); r2 = 1-sse/sst if sst else 1
            vif = float(1/(1-r2)) if r2 < 1 else float("inf")
        result.append({"字段": col, "VIF": vif, "判断": "高共线性" if vif >= 10 else ("需关注" if vif >= 5 else "可接受")})
    return {"样本数": len(x), "结果": result}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("columns", nargs="+")
    args = parser.parse_args(); emit(analyze(read_table(args.file), args.columns))

