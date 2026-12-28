"""两阶段最小二乘(2SLS)工具变量回归的基础实现。"""
from __future__ import annotations

import argparse
import numpy as np
import pandas as pd

from 公共工具 import emit, numeric_frame, read_table


def analyze(df: pd.DataFrame, y_col: str, endogenous_col: str, instrument_col: str, controls: list[str] | None = None) -> dict:
    controls = controls or []; cols=[y_col,endogenous_col,instrument_col,*controls]; data=numeric_frame(df,cols).dropna()
    z=np.column_stack([np.ones(len(data)), data[[instrument_col,*controls]].to_numpy()]); end=data[endogenous_col].to_numpy(); first,*_=np.linalg.lstsq(z,end,rcond=None); fitted=z@first
    x=np.column_stack([np.ones(len(data)),fitted,data[controls].to_numpy()]); y=data[y_col].to_numpy(); second,*_=np.linalg.lstsq(x,y,rcond=None); pred=x@second
    return {"样本数":len(data),"第一阶段系数":dict(zip(["截距",instrument_col,*controls],first)),"第二阶段系数":dict(zip(["截距",endogenous_col,*controls],second)),"内生变量估计系数":float(second[1]),"第二阶段R2":float(1-((y-pred)**2).sum()/((y-y.mean())**2).sum()) if y.var() else None,"警告":"工具变量必须满足相关性和排除限制，代码不会自动证明这两个假设。"}


if __name__ == "__main__":
    parser=argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("y_col"); parser.add_argument("endogenous_col"); parser.add_argument("instrument_col"); parser.add_argument("--controls",nargs="*"); args=parser.parse_args(); emit(analyze(read_table(args.file),args.y_col,args.endogenous_col,args.instrument_col,args.controls))

