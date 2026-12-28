"""标准化K-means聚类，适合公司画像和经营模式分组。"""
from __future__ import annotations

import argparse
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.preprocessing import StandardScaler

from 公共工具 import emit, numeric_frame, read_table


def analyze(df: pd.DataFrame, columns: list[str], n_clusters: int = 3) -> dict:
    x=numeric_frame(df,columns).dropna();
    if len(x)<n_clusters: raise ValueError("样本数必须不少于聚类数")
    z=StandardScaler().fit_transform(x); model=KMeans(n_clusters=n_clusters,n_init=20,random_state=42).fit(z)
    return {"样本数":len(x),"字段":columns,"聚类数":n_clusters,"标签":model.labels_.tolist(),"中心":model.cluster_centers_.tolist(),"惯性":float(model.inertia_)}


if __name__ == "__main__":
    parser=argparse.ArgumentParser(); parser.add_argument("file"); parser.add_argument("columns",nargs="+"); parser.add_argument("--n-clusters",type=int,default=3); args=parser.parse_args(); emit(analyze(read_table(args.file),args.columns,args.n_clusters))

