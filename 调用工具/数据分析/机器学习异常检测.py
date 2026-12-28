"""Isolation Forest异常观测检测。"""
from __future__ import annotations

import argparse
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler

from 公共工具 import emit, numeric_frame, read_table


def analyze(df: pd.DataFrame, columns: list[str], contamination: float = 0.1) -> dict:
    x=numeric_frame(df,columns).dropna();
    if len(x)<10: raise ValueError("Isolation Forest至少需要10个样本")
    z=StandardScaler().fit_transform(x); model=IsolationForest(contamination=contamination,random_state=42).fit(z); pred=model.predict(z); score=model.decision_function(z)
    return {"样本数":len(x),"字段":columns,"异常数":int((pred==-1).sum()),"异常索引":[int(i) for i in x.index[pred==-1]],"异常分数":score.tolist()}


if __name__ == "__main__":
    parser=argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("columns",nargs="+"); parser.add_argument("--contamination",type=float,default=.1); args=parser.parse_args(); emit(analyze(read_table(args.file),args.columns,args.contamination))

