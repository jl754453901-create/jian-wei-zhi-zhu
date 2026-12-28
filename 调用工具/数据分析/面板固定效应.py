"""双向固定效应回归的轻量实现：个体和时间去均值后OLS。"""
from __future__ import annotations

import argparse
import numpy as np
import pandas as pd

from 公共工具 import emit, numeric_frame, read_table


def analyze(df: pd.DataFrame, y_col: str, x_cols: list[str], entity_col: str, time_col: str | None = None) -> dict:
    cols = [y_col, *x_cols, entity_col] + ([time_col] if time_col else [])
    data = df[cols].copy(); data[[y_col, *x_cols]] = numeric_frame(data, [y_col, *x_cols]); data = data.dropna()
    if data[entity_col].nunique() < 2:
        raise ValueError("固定效应至少需要两个个体")
    vars_ = [y_col, *x_cols]
    demean = data[vars_] - data.groupby(entity_col)[vars_].transform("mean")
    if time_col:
        demean = demean - demean.groupby(data[time_col])[vars_].transform("mean") + demean[vars_].mean()
    X = demean[x_cols].to_numpy(); y = demean[y_col].to_numpy(); beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    pred = X @ beta; resid = y-pred; sst=((y-y.mean())**2).sum(); r2=1-(resid@resid)/sst if sst else None
    return {"个体字段": entity_col, "时间字段": time_col, "样本数": len(data), "系数": dict(zip(x_cols, beta)), "组数": int(data[entity_col].nunique()), "去均值R2": r2, "说明": "该实现用于探索；正式论文应进一步报告聚类稳健标准误。"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("y_col"); parser.add_argument("entity_col"); parser.add_argument("x_cols", nargs="+"); parser.add_argument("--time-col")
    args = parser.parse_args(); emit(analyze(read_table(args.file), args.y_col, args.x_cols, args.entity_col, args.time_col))

