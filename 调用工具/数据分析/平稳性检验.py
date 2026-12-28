"""ADF平稳性检验；statsmodels未安装时返回明确依赖提示。"""
from __future__ import annotations

import argparse
import pandas as pd

from 公共工具 import emit, read_table


def analyze(df: pd.DataFrame, value_col: str) -> dict:
    try:
        from statsmodels.tsa.stattools import adfuller
    except ImportError:
        return {"可执行": False, "错误": "需要安装 statsmodels 才能执行ADF检验"}
    s=pd.to_numeric(df[value_col],errors="coerce").dropna()
    if len(s)<10: raise ValueError("ADF检验至少需要10个有效观测")
    stat,pvalue,*rest=adfuller(s,autolag="AIC")
    return {"可执行":True,"字段":value_col,"样本数":len(s),"ADF统计量":stat,"p值":pvalue,"临界值":rest[-1],"5%水平是否拒绝单位根":pvalue<0.05}


if __name__ == "__main__":
    parser=argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("value_col"); args=parser.parse_args(); emit(analyze(read_table(args.file),args.value_col))

