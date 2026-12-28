"""按时间排序的增长、移动平均和线性趋势。"""
from __future__ import annotations

import argparse
import numpy as np
import pandas as pd

from 公共工具 import emit, read_table


def analyze(df: pd.DataFrame, time_col: str, value_col: str, window: int = 3) -> dict:
    data=df[[time_col,value_col]].copy(); data[time_col]=pd.to_datetime(data[time_col],errors="coerce"); data[value_col]=pd.to_numeric(data[value_col],errors="coerce"); data=data.dropna().sort_values(time_col)
    if len(data)<3: raise ValueError("时间序列至少需要3个有效观测")
    y=data[value_col].to_numpy(); x=np.arange(len(y)); slope,intercept=np.polyfit(x,y,1); growth=float(y[-1]/y[0]-1) if y[0] else None
    return {"时间范围":[str(data[time_col].min()),str(data[time_col].max())],"样本数":len(data),"线性趋势斜率":float(slope),"首末变化率":growth,"移动平均窗口":window,"最新移动平均":float(data[value_col].rolling(window).mean().iloc[-1]) if len(data)>=window else None}


if __name__ == "__main__":
    parser=argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("time_col"); parser.add_argument("value_col"); parser.add_argument("--window",type=int,default=3); args=parser.parse_args(); emit(analyze(read_table(args.file),args.time_col,args.value_col,args.window))

