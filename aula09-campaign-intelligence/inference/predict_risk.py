"""Batch prediction do modelo de risco: P(ROAS de D+1 < 1) por campanha, banda de risco e top drivers."""

from __future__ import annotations

from datetime import date

import pandas as pd
from psycopg.types.json import Jsonb

from common import config
from features.build_features import FEATURE_COLUMNS, NUMERIC_FEATURES, load_features
from models import explain
from models.train_risk import predict_proba


def risk_band(p: float, bands: dict | None = None) -> str:
    """HIGH / MEDIUM / LOW por limiares em config/model_config.yaml (risk.bands)."""
    b = bands or config.model_config()["risk"]["bands"]
    return "HIGH" if p >= b["high"] else ("MEDIUM" if p >= b["medium"] else "LOW")


def predict_rows(bundle: dict, feats: pd.DataFrame, dates: list[date], model_name: str, version: int) -> list[dict]:
    """Funcao pura: features (ja carregadas) -> linhas de ml.campaign_predictions. So usa linhas com features completas."""
    d = feats[feats["date"].isin(dates)].dropna(subset=NUMERIC_FEATURES).reset_index(drop=True)
    if d.empty:
        return []
    pipe = bundle["pipeline"]
    proba = predict_proba(pipe, d)
    top_k = config.model_config()["risk"]["explain"]["top_k"]
    drivers = explain.local_drivers(pipe, d[FEATURE_COLUMNS], bundle["reference_sample"], top_k)
    return [{"prediction_date": r.date, "campaign_id": int(r.campaign_id), "model_name": model_name, "model_version": version,
             "risk_probability": float(p), "risk_band": risk_band(float(p)), "top_drivers": drv}
            for r, p, drv in zip(d.itertuples(index=False), proba, drivers)]


def persist_predictions(conn, rows: list[dict]) -> int:
    for r in rows:
        conn.execute(
            "INSERT INTO ml.campaign_predictions (prediction_date, campaign_id, model_name, model_version, risk_probability, risk_band, top_drivers) "
            "VALUES (%(prediction_date)s, %(campaign_id)s, %(model_name)s, %(model_version)s, %(risk_probability)s, %(risk_band)s, %(top_drivers)s) "
            "ON CONFLICT (prediction_date, campaign_id, model_name, model_version) DO UPDATE SET "
            "risk_probability = EXCLUDED.risk_probability, risk_band = EXCLUDED.risk_band, top_drivers = EXCLUDED.top_drivers, created_at = now()",
            {**r, "top_drivers": Jsonb(r["top_drivers"])})
    conn.commit()
    return len(rows)


def predict_risk(conn, bundle: dict, version: int, as_of: date, lookback_days: int | None = None) -> list[dict]:
    """Preve o dia `as_of` (a previsao de hoje) e os `lookback_days` anteriores (alimenta a monitorizacao)."""
    n = lookback_days if lookback_days is not None else config.model_config()["risk"]["prediction_lookback_days"]
    dates = [as_of - pd.Timedelta(days=i) for i in range(n)]
    dates = [d if isinstance(d, date) and not isinstance(d, pd.Timestamp) else d.date() for d in dates]
    return predict_rows(bundle, load_features(conn), dates, config.model_config()["risk"]["model_name"], version)
