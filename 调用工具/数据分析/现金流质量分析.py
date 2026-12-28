"""现金流质量分析：现金流/利润、现金流/收入及二者变化方向。"""
from __future__ import annotations

import argparse
import pandas as pd

from 公共工具 import emit, numeric_frame, read_table


def analyze(df: pd.DataFrame, cashflow: str, revenue: str, profit: str | None = None) -> dict:
    cols = [cashflow, revenue] + ([profit] if profit else [])
    data = numeric_frame(df, cols)
    id_col = next((c for c in ("公司名", "公司名称", "company", "company_name") if c in df.columns), None)
    # 结果必须带回公司名，否则报告层无法把数值归属到具体公司
    out = df[[id_col]].copy() if id_col else pd.DataFrame(index=df.index)
    out["现金流收入比"] = data[cashflow] / data[revenue].replace(0, pd.NA)
    if profit:
        out["现金流利润比"] = data[cashflow] / data[profit].replace(0, pd.NA)
    return {"结果": out.to_dict(orient="records"), "字段": {"现金流": cashflow, "收入": revenue, "利润": profit}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("--cashflow", required=True); parser.add_argument("--revenue", required=True); parser.add_argument("--profit")
    args = parser.parse_args(); emit(analyze(read_table(args.file), args.cashflow, args.revenue, args.profit))

