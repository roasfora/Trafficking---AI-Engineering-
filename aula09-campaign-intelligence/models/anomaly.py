"""Modelo 3 - Deteccao de anomalias com IsolationForest (nao supervisionado).

Features: spend, clicks, cpc, ctr, cr, roas, cada uma RELATIVA a mediana dos 28 dias anteriores da propria campanha
(log do racio). Porque: uma campanha de 800 EUR/dia nao e "anomala" face a uma de 40 EUR/dia; anomalo e fugir do
SEU comportamento normal. A mediana usa so o passado (shift(1)): hoje nao entra na sua propria referencia.

Treina no periodo considerado normal. is_anomaly = score acima do quantil do treino.
"anomaly != error": pode ser um erro de dados, mas tambem uma campanha que realmente mudou. Alguem tem de olhar.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from common import config

ANOMALY_FEATURES = ["spend", "clicks", "cpc", "ctr", "cr", "roas"]


def _raw_metrics(source: pd.DataFrame) -> pd.DataFrame:
    s = source.copy()
    s["date"] = pd.to_datetime(s["date"])
    s = s.sort_values(["campaign_id", "date"]).reset_index(drop=True)
    out = s[["campaign_id", "date"]].copy()
    out["spend"], out["clicks"] = s["cost"].astype(float), s["clicks"].astype(float)
    with np.errstate(divide="ignore", invalid="ignore"):
        out["cpc"] = s["cost"].astype(float) / s["clicks"].astype(float).where(s["clicks"] > 0)
        out["ctr"] = s["clicks"].astype(float) / s["impressions"].astype(float).where(s["impressions"] > 0)
        out["cr"] = s["conversions"].astype(float) / s["clicks"].astype(float).where(s["clicks"] > 0)
        out["roas"] = s["revenue"].astype(float) / s["cost"].astype(float).where(s["cost"] > 0)
    return out


def anomaly_frame(source: pd.DataFrame) -> pd.DataFrame:
    """Uma linha por campanha-dia: valores brutos (raw_*) e relativos ao proprio historico (as 6 features do modelo)."""
    window = config.model_config()["anomaly"]["baseline_window"]
    raw = _raw_metrics(source)
    g = raw.groupby("campaign_id", sort=False)
    out = raw.copy()
    for f in ANOMALY_FEATURES:
        med = g[f].transform(lambda s: s.shift(1).rolling(window, min_periods=14).median())    # so passado
        ratio = (raw[f] / med.where(med > 0)).clip(lower=0.05, upper=20)
        out[f"raw_{f}"] = raw[f]
        out[f] = np.log(ratio)
    return out.dropna(subset=ANOMALY_FEATURES).reset_index(drop=True)


def train_anomaly(frame: pd.DataFrame) -> dict:
    cfg = config.model_config()["anomaly"]
    train = frame[frame["date"] <= pd.Timestamp(cfg["normal_period_end"])]
    model = IsolationForest(n_estimators=cfg["n_estimators"], contamination="auto",
                            random_state=config.model_config()["random_state"])
    model.fit(train[ANOMALY_FEATURES])
    threshold = float(np.quantile(-model.score_samples(train[ANOMALY_FEATURES]), cfg["score_quantile"]))
    return {"model": model, "threshold": threshold, "n_train": int(len(train)),
            "train_end": train["date"].max().date(), "train_start": train["date"].min().date()}


def score(bundle: dict, frame: pd.DataFrame) -> pd.DataFrame:
    """Anomaly score (maior = mais estranho) e flag. O score e `-score_samples` do IsolationForest."""
    out = frame.copy()
    out["anomaly_score"] = -bundle["model"].score_samples(frame[ANOMALY_FEATURES])
    out["is_anomaly"] = out["anomaly_score"] > bundle["threshold"]
    return out
