"""比较两套排名的一致性。"""
from __future__ import annotations
import argparse
import pandas as pd
from 公共工具 import emit, read_table

def analyze(df: pd.DataFrame, rank_a: str, rank_b: str) -> dict:
    a, b = pd.to_numeric(df[rank_a], errors="coerce"), pd.to_numeric(df[rank_b], errors="coerce")
    return {"排名相关系数": float(a.corr(b, method="spearman")) if a.notna().sum() > 1 else None,
            "完全一致数量": int((a == b).sum()), "样本数": int(len(df))}

if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("rank_a"); parser.add_argument("rank_b"); args = parser.parse_args()
    emit(analyze(read_table(args.file), args.rank_a, args.rank_b))
