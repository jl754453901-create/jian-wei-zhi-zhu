"""权重扰动敏感性分析，用于检验综合排名是否稳定。"""
from __future__ import annotations

import argparse
import numpy as np
import pandas as pd

from 公共工具 import emit, numeric_frame, read_table


def analyze(df: pd.DataFrame, id_col: str, columns: list[str], weights: list[float], delta: float = .1, repeats: int = 100) -> dict:
    x=numeric_frame(df,columns).dropna(); base=np.array(weights,dtype=float); base/=base.sum(); rng=np.random.default_rng(42); ranks=[]
    for _ in range(repeats):
        w=np.clip(base+rng.uniform(-delta,delta,len(columns)),0,None); w=w/w.sum(); z=(x-x.min())/(x.max()-x.min()).replace(0,1); s=(z*w).sum(axis=1); ranks.append(s.rank(ascending=False,method="min").astype(int).to_numpy())
    ranks=np.array(ranks); stability=(ranks==ranks[0]).mean(axis=0)
    return {"基准权重":dict(zip(columns,base)),"结果":[{"对象":str(df.loc[i,id_col]),"基准排名":int(ranks[0,j]),"排名保持比例":float(stability[j])} for j,i in enumerate(x.index)],"说明":"只反映权重扰动稳定性，不代表预测准确率。"}


if __name__ == "__main__":
    parser=argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("id_col"); parser.add_argument("columns",nargs="+"); parser.add_argument("--weights",nargs="+",type=float,required=True); parser.add_argument("--delta",type=float,default=.1); parser.add_argument("--repeats",type=int,default=100); args=parser.parse_args(); emit(analyze(read_table(args.file),args.id_col,args.columns,args.weights,args.delta,args.repeats))

