"""Modelo 4 - Segmentos de campanhas com KMeans (k=4) sobre os ultimos 30 dias.

Features: CPC, CTR, CR, ROAS, log(spend/dia), log(idade da campanha). Standardizadas antes do KMeans.
Os clusters sao numeros (0..3): os NOMES sao uma heuristica pedagogica sobre os centroides, nao algo que o algoritmo descobriu.
E um snapshot (nao ha versoes nem gate): cada semana recalcula-se.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.preprocessing import StandardScaler

from common import config

CLUSTER_FEATURES = ["cpc", "ctr", "cr", "roas", "log_spend_per_day", "log_age_days"]
LABELS = ["New / low history", "High ROAS niche", "High CPC / weak CR", "Core / medium volume", "Core / low volume"]


def segment_features(source: pd.DataFrame, snapshot: pd.Timestamp) -> pd.DataFrame:
    s = source.copy()
    s["date"] = pd.to_datetime(s["date"])
    s = s[s["date"] <= snapshot]
    first = s.groupby("campaign_id")["date"].min()
    w = s[s["date"] > snapshot - pd.Timedelta(days=config.model_config()["clustering"]["window_days"])]
    g = w.groupby("campaign_id").agg(cost=("cost", "sum"), clicks=("clicks", "sum"), impressions=("impressions", "sum"),
                                     conversions=("conversions", "sum"), revenue=("revenue", "sum"), days=("date", "nunique"))
    f = pd.DataFrame(index=g.index)
    f["cpc"], f["ctr"] = g["cost"] / g["clicks"], g["clicks"] / g["impressions"]
    f["cr"], f["roas"] = g["conversions"] / g["clicks"], g["revenue"] / g["cost"]
    f["spend_per_day"] = g["cost"].astype(float) / g["days"]
    f["age_days"] = (snapshot - first.reindex(g.index)).dt.days + 1
    f["log_spend_per_day"], f["log_age_days"] = np.log(f["spend_per_day"].astype(float)), np.log(f["age_days"].astype(float))
    return f.astype(float).replace([np.inf, -np.inf], np.nan).dropna()


def name_clusters(centroids: pd.DataFrame, median_cpc: float) -> dict[int, str]:
    """Heuristica sobre os centroides: menor idade -> New; maior ROAS -> niche; maior CPC (se >= 1.5x a mediana) -> weak CR;
    os restantes -> Core (o de maior gasto e "medium volume", os outros "low volume"). Os nomes sao nossos, nao do algoritmo."""
    left, names = list(centroids.index), {}
    names[(c := centroids.loc[left, "log_age_days"].idxmin())] = LABELS[0]; left.remove(c)
    names[(c := centroids.loc[left, "roas"].idxmax())] = LABELS[1]; left.remove(c)
    c = centroids.loc[left, "cpc"].idxmax()
    if centroids.loc[c, "cpc"] >= 1.5 * median_cpc:
        names[c] = LABELS[2]; left.remove(c)
    for i, c in enumerate(sorted(left, key=lambda k: -centroids.loc[k, "log_spend_per_day"])):
        names[c] = LABELS[3] if i == 0 else LABELS[4]
    return names


def build_segments(source: pd.DataFrame, snapshot) -> pd.DataFrame:
    """Devolve uma linha por campanha: cluster_id, cluster_label e as metricas usadas."""
    cfg = config.model_config()["clustering"]
    f = segment_features(source, pd.Timestamp(snapshot))
    Z = StandardScaler().fit_transform(f[CLUSTER_FEATURES])
    km = KMeans(n_clusters=cfg["k"], n_init=10, random_state=config.model_config()["random_state"]).fit(Z)
    f = f.assign(cluster_id=km.labels_)
    names = name_clusters(f.groupby("cluster_id")[CLUSTER_FEATURES].mean(), float(f["cpc"].median()))
    f["cluster_label"] = f["cluster_id"].map(names)
    return f.reset_index()
