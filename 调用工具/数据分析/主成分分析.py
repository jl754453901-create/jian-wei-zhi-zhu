"""标准化PCA，输出方差解释率和各指标载荷。"""
from __future__ import annotations

import argparse
import pandas as pd
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler

from 公共工具 import emit, numeric_frame, read_table


def analyze(df: pd.DataFrame, columns: list[str], n_components: int | None = None) -> dict:
    x=numeric_frame(df,columns).dropna();
    if len(x)<3 or len(columns)<2: raise ValueError("PCA至少需要3行、2个数值字段")
    z=StandardScaler().fit_transform(x); pca=PCA(n_components=n_components).fit(z)
    return {"样本数":len(x),"字段":columns,"特征值":pca.explained_variance_.tolist(),"方差解释率":pca.explained_variance_ratio_.tolist(),"累计解释率":pca.explained_variance_ratio_.cumsum().tolist(),"载荷":pca.components_.tolist()}


if __name__ == "__main__":
    parser=argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("columns",nargs="+"); parser.add_argument("--n-components",type=int); args=parser.parse_args(); emit(analyze(read_table(args.file),args.columns,args.n_components))

