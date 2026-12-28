"""见微知著数据分析工具公共函数。

所有分析工具都尽量遵循同一约定：
1. ``analyze(df, ...)`` 返回可 JSON 序列化的 dict；
2. 命令行入口接收 CSV/Excel 路径，并将结果打印为 JSON；
3. 不在工具内部生成投资建议，只返回可核验的统计结果。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd

# 工具既可以由第六层按文件路径动态加载，也可以直接命令行运行；
# 把项目根目录放进路径，才能共用根目录下的指标命名口径表。
PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from 指标命名 import pick, short_name  # noqa: E402  (路径修正后再导入)


def read_table(path: str | Path) -> pd.DataFrame:
    """读取 CSV/Excel，兼容常见中文编码。"""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"文件不存在: {path}")
    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xls"}:
        return pd.read_excel(path)
    last_error: Exception | None = None
    for encoding in ("utf-8-sig", "gb18030", "utf-16", "utf-8"):
        try:
            return pd.read_csv(path, encoding=encoding)
        except Exception as exc:  # 继续尝试其他编码
            last_error = exc
    raise ValueError(f"无法读取表格 {path}: {last_error}")


def numeric_frame(df: pd.DataFrame, columns: Iterable[str] | None = None) -> pd.DataFrame:
    """将指定字段转为数值，非数值内容转为缺失值。"""
    cols = list(columns) if columns is not None else list(df.columns)
    out = df[cols].copy()
    for col in cols:
        if not pd.api.types.is_numeric_dtype(out[col]):
            out[col] = (
                out[col].astype(str)
                .str.replace(",", "", regex=False)
                .str.replace("%", "", regex=False)
                .str.strip()
                .replace({"": np.nan, "nan": np.nan, "None": np.nan})
            )
            out[col] = pd.to_numeric(out[col], errors="coerce")
    return out


def require_columns(df: pd.DataFrame, columns: Iterable[str]) -> None:
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise ValueError(f"缺少字段: {missing}")


def json_default(value: Any) -> Any:
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return None if np.isnan(value) else float(value)
    if isinstance(value, (np.ndarray,)):
        return value.tolist()
    if isinstance(value, (pd.Timestamp, pd.Period)):
        return str(value)
    if pd.isna(value):
        return None
    return str(value)


def emit(result: dict[str, Any]) -> None:
    print(json.dumps(result, ensure_ascii=False, default=json_default, indent=2))


def cli_path() -> str:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("file", help="CSV 或 Excel 文件路径")
    args = parser.parse_args()
    return args.file

