"""同比、环比、复合增长率计算工具。"""
from __future__ import annotations

import argparse
import pandas as pd

from 公共工具 import emit, numeric_frame, read_table


def analyze(df: pd.DataFrame, current_cols: list[str], previous_cols: list[str]) -> dict:
    if len(current_cols) != len(previous_cols):
        raise ValueError("current_cols 与 previous_cols 数量必须一致")
    cur, prev = numeric_frame(df, current_cols), numeric_frame(df, previous_cols)
    company_col = "公司名" if "公司名" in df.columns else None
    result = []
    for i, (c, p) in enumerate(zip(current_cols, previous_cols)):
        growth = (cur[c] / prev[p] - 1).where(prev[p] != 0)
        rows = []
        for idx, value in growth.items():
            rows.append({
                "公司名": str(df.loc[idx, company_col]) if company_col else str(idx),
                "增长率": None if pd.isna(value) else float(value),
            })
        ranked = sorted(
            (row for row in rows if row["增长率"] is not None),
            key=lambda row: row["增长率"],
            reverse=True,
        )
        result.append({
            "当前字段": c,
            "对比字段": p,
            "逐公司结果": rows,
            "排名": ranked,
            "增长率": growth.tolist(),
            "平均增长率": float(growth.mean()),
        })
    return {"结果": result}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("current_cols", nargs="+"); parser.add_argument("--previous-cols", nargs="+")
    args = parser.parse_args(); emit(analyze(read_table(args.file), args.current_cols, args.previous_cols))

