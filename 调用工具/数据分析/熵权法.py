"""熵权法计算多指标客观权重。"""
from __future__ import annotations

import argparse
import numpy as np
import pandas as pd

from 公共工具 import emit, numeric_frame, read_table


def analyze(df: pd.DataFrame, columns: list[str], cost_columns: list[str] | None = None) -> dict:
    x=numeric_frame(df,columns).dropna(); cost=set(cost_columns or []); z=(x-x.min())/(x.max()-x.min()).replace(0,1); z.loc[:,[c for c in columns if c in cost]]=1-z[[c for c in columns if c in cost]]; p=z.div(z.sum(axis=0).replace(0,1),axis=1); n=len(z); e=-(p*np.log(p.replace(0,np.nan))).sum()/np.log(n) if n>1 else p.iloc[0]*0; d=1-e; w=d/d.sum() if d.sum() else pd.Series(1/len(columns),index=columns)
    return {"样本数":n,"权重":w.to_dict(),"熵值":e.to_dict()}


if __name__ == "__main__":
    parser=argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("columns",nargs="+"); parser.add_argument("--cost-columns",nargs="*"); args=parser.parse_args(); emit(analyze(read_table(args.file),args.columns,args.cost_columns))

