"""Granger预测因果检验；不把预测因果误写成结构因果。"""
from __future__ import annotations

import argparse
import pandas as pd

from 公共工具 import emit, read_table


def analyze(df: pd.DataFrame, caused_col: str, causing_col: str, max_lag: int = 2) -> dict:
    try:
        from statsmodels.tsa.stattools import grangercausalitytests
    except ImportError:
        return {"可执行": False, "错误": "需要安装 statsmodels 才能执行Granger检验"}
    data=df[[caused_col,causing_col]].apply(pd.to_numeric,errors="coerce").dropna()
    if len(data)<max_lag*5+1: raise ValueError("样本量不足以进行Granger检验")
    raw=grangercausalitytests(data,maxlag=max_lag,verbose=False); out={}
    for lag,tests in raw.items(): out[str(lag)]={"ssr_ftest_p值":tests[0][1],"ssr_chi2test_p值":tests[1][1]}
    return {"可执行":True,"被解释序列":caused_col,"检验序列":causing_col,"结果":out,"警告":"Granger因果表示预测增量信息，不等于真实结构因果。"}


if __name__ == "__main__":
    parser=argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("caused_col"); parser.add_argument("causing_col"); parser.add_argument("--max-lag",type=int,default=2); args=parser.parse_args(); emit(analyze(read_table(args.file),args.caused_col,args.causing_col,args.max_lag))

