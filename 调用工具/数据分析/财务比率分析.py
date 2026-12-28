"""通用财务比率：利润率、资产周转率、净资产比例和ROE。"""
from __future__ import annotations

import argparse
import pandas as pd

from 公共工具 import emit, numeric_frame, read_table


def analyze(df: pd.DataFrame, revenue: str, profit: str | None = None, assets: str | None = None,
            equity: str | None = None, invested_equity: str | None = None) -> dict:
    cols = [c for c in [revenue, profit, assets, equity, invested_equity] if c]
    data = numeric_frame(df, cols)
    id_col = next((c for c in ("公司名", "公司名称", "company", "company_name") if c in df.columns), None)
    # 结果必须带回公司名，否则报告层无法把数值归属到具体公司
    out = df[[id_col]].copy() if id_col else pd.DataFrame(index=df.index)
    if profit:
        out["净利率"] = data[profit] / data[revenue]
    if assets:
        out["资产周转率"] = data[revenue] / data[assets]
    if equity and assets:
        out["净资产占总资产"] = data[equity] / data[assets]
    if profit and invested_equity:
        out["ROE近似"] = data[profit] / data[invested_equity]
    return {"结果": out.to_dict(orient="records"), "说明": "比率是基于传入字段直接计算，不能替代审计口径ROE。"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("--revenue", required=True); parser.add_argument("--profit"); parser.add_argument("--assets"); parser.add_argument("--equity"); parser.add_argument("--invested-equity")
    args = parser.parse_args(); emit(analyze(read_table(args.file), args.revenue, args.profit, args.assets, args.equity, args.invested_equity))

