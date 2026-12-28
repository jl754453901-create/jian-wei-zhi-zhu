"""缺失值、重复值、编码和基本类型质量检查。"""
from __future__ import annotations

import pandas as pd

from 公共工具 import cli_path, emit, read_table


def analyze(df: pd.DataFrame) -> dict:
    missing = []
    for col in df.columns:
        count = int(df[col].isna().sum())
        if count:
            missing.append({"字段": str(col), "缺失数": count, "缺失率": count / max(len(df), 1)})
    return {
        "行数": int(len(df)),
        "列数": int(len(df.columns)),
        "重复行数": int(df.duplicated().sum()),
        "缺失字段": missing,
        "全空字段": [str(c) for c in df.columns if df[c].isna().all()],
        "常量字段": [str(c) for c in df.columns if df[c].nunique(dropna=True) <= 1],
        "字段类型": {str(c): str(t) for c, t in df.dtypes.items()},
    }


if __name__ == "__main__":
    emit(analyze(read_table(cli_path())))

