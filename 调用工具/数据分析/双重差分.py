"""双重差分(DID)的交互项估计。"""
from __future__ import annotations

import argparse
import numpy as np
import pandas as pd

from 公共工具 import emit, numeric_frame, read_table


def analyze(df: pd.DataFrame, y_col: str, treated_col: str, post_col: str, controls: list[str] | None = None) -> dict:
    controls = controls or []
    cols = [y_col, treated_col, post_col, *controls]; data = df[cols].copy(); data[[y_col, treated_col, post_col, *controls]] = numeric_frame(data, [y_col, treated_col, post_col, *controls]); data = data.dropna()
    data["交互项"] = data[treated_col] * data[post_col]
    xs = [treated_col, post_col, "交互项", *controls]; X=np.column_stack([np.ones(len(data)), data[xs].to_numpy()]); y=data[y_col].to_numpy(); beta,*_=np.linalg.lstsq(X,y,rcond=None); pred=X@beta
    return {"样本数": len(data), "处理效应DID": float(beta[3]), "系数": dict(zip(["截距",*xs], beta)), "R2": float(1-((y-pred)**2).sum()/((y-y.mean())**2).sum()) if y.var() else None, "警告": "DID因果解释需要平行趋势、无同期冲击等假设验证。"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("y_col"); parser.add_argument("treated_col"); parser.add_argument("post_col"); parser.add_argument("--controls", nargs="*")
    args = parser.parse_args(); emit(analyze(read_table(args.file), args.y_col, args.treated_col, args.post_col, args.controls))

