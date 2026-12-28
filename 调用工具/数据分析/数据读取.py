"""数据读取与字段识别工具。"""
from __future__ import annotations

import pandas as pd

from 公共工具 import cli_path, emit, read_table


def analyze(df: pd.DataFrame) -> dict:
    fields = []
    for col in df.columns:
        s = df[col]
        if pd.api.types.is_numeric_dtype(s):
            kind = "数值"
        elif pd.api.types.is_datetime64_any_dtype(s):
            kind = "时间"
        else:
            numeric_candidate = pd.to_numeric(
                s.astype(str).str.replace(",", "", regex=False).str.replace("%", "", regex=False),
                errors="coerce",
            )
            if numeric_candidate.notna().mean() >= 0.8 and numeric_candidate.notna().sum() >= 2:
                kind = "数值（文本编码）"
            else:
                parsed = pd.to_datetime(s, errors="coerce", format="mixed")
                kind = "时间" if parsed.notna().mean() >= 0.8 and parsed.notna().sum() >= 2 else "文本/分类"
        fields.append({
            "字段": str(col), "类型": kind, "非空数": int(s.notna().sum()),
            "唯一值数": int(s.nunique(dropna=True)), "样例": s.dropna().head(3).tolist(),
        })
    return {"行数": int(len(df)), "列数": int(len(df.columns)), "字段": fields}


if __name__ == "__main__":
    emit(analyze(read_table(cli_path())))

