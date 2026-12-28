"""OLS线性回归，含系数显著性、R²和残差基本诊断。"""
from __future__ import annotations

import argparse
import numpy as np
import pandas as pd
from scipy import stats

from 公共工具 import emit, numeric_frame, read_table


def analyze(df: pd.DataFrame, y_col: str, x_cols: list[str]) -> dict:
    data = numeric_frame(df, [y_col] + x_cols).dropna()
    n, p = len(data), len(x_cols)
    if n <= p + 1:
        raise ValueError(f"有效样本数{n}不足，至少需要大于自变量数+1")
    X = np.column_stack([np.ones(n), data[x_cols].to_numpy()]); y = data[y_col].to_numpy()
    beta, *_ = np.linalg.lstsq(X, y, rcond=None); pred = X @ beta; resid = y - pred
    sse = float(resid @ resid); sst = float(((y - y.mean()) ** 2).sum()); r2 = 1 - sse / sst if sst else None
    dof = n - p - 1; mse = sse / dof; cov = mse * np.linalg.pinv(X.T @ X); se = np.sqrt(np.diag(cov)); tvals = beta / se
    pvals = 2 * stats.t.sf(np.abs(tvals), dof)
    names = ["截距"] + x_cols
    return {"因变量": y_col, "自变量": x_cols, "样本数": n, "系数": [{"变量": k, "系数": b, "标准误": s, "t值": t, "p值": pv} for k,b,s,t,pv in zip(names,beta,se,tvals,pvals)], "R2": r2, "调整R2": 1 - (1-r2)*(n-1)/dof if r2 is not None else None, "残差均值": float(resid.mean()), "残差标准差": float(resid.std(ddof=1))}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("y_col"); parser.add_argument("x_cols", nargs="+")
    args = parser.parse_args(); emit(analyze(read_table(args.file), args.y_col, args.x_cols))

