"""TOPSIS多指标综合评价，支持效益型/成本型指标。"""
from __future__ import annotations

import argparse
import numpy as np
import pandas as pd

from 公共工具 import emit, numeric_frame, read_table


def analyze(df: pd.DataFrame, id_col: str, columns: list[str], weights: list[float] | None = None, cost_columns: list[str] | None = None) -> dict:
    x=numeric_frame(df,columns).copy(); cost=set(cost_columns or [])
    if weights is None: weights=[1/len(columns)]*len(columns)
    if len(weights)!=len(columns) or abs(sum(weights)-1)>1e-6: raise ValueError("权重数量必须匹配且和为1")
    norm=x/np.sqrt((x*x).sum(axis=0)); norm.loc[:,[c for c in columns if c in cost]]=1-norm[[c for c in columns if c in cost]]
    weighted=norm*np.array(weights); ideal=weighted.max(); nadir=weighted.min(); dplus=np.sqrt(((weighted-ideal)**2).sum(axis=1)); dminus=np.sqrt(((weighted-nadir)**2).sum(axis=1)); score=dminus/(dplus+dminus)
    out=pd.DataFrame({id_col:df.loc[x.index,id_col].values,"TOPSIS得分":score,"排名":score.rank(ascending=False,method="min").astype(int).values}).sort_values("排名")
    return {"结果":out.to_dict(orient="records"),"权重":dict(zip(columns,weights)),"成本型指标":list(cost)}


if __name__ == "__main__":
    parser=argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("id_col"); parser.add_argument("columns",nargs="+"); parser.add_argument("--weights",nargs="*",type=float); parser.add_argument("--cost-columns",nargs="*"); args=parser.parse_args(); emit(analyze(read_table(args.file),args.id_col,args.columns,args.weights,args.cost_columns))

