"""Anomalias: pontua os dias recentes com o IsolationForest ativo e guarda em ml.anomalies."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
from psycopg.types.json import Jsonb

from common import config
from models import anomaly as am


def anomaly_rows(bundle: dict, source: pd.DataFrame, as_of: date, version: int, lookback_days: int | None = None) -> list[dict]:
    n = lookback_days if lookback_days is not None else config.model_config()["anomaly"]["lookback_days"]
    frame = am.anomaly_frame(source)
    frame = frame[(frame["date"] > pd.Timestamp(as_of - timedelta(days=n))) & (frame["date"] <= pd.Timestamp(as_of))]
    scored = am.score(bundle, frame)
    rows = []
    for r in scored.itertuples(index=False):
        d = r._asdict()
        details = {f: {"value": None if pd.isna(d[f"raw_{f}"]) else round(float(d[f"raw_{f}"]), 4),
                       "vs_normal": round(float(2.718281828 ** d[f]), 3)} for f in am.ANOMALY_FEATURES}
        rows.append({"date": r.date.date(), "campaign_id": int(r.campaign_id), "score": float(r.anomaly_score),
                     "is_anomaly": bool(r.is_anomaly), "model_version": version, "details": details})
    return rows


def persist_anomalies(conn, rows: list[dict]) -> int:
    for r in rows:
        conn.execute(
            "INSERT INTO ml.anomalies (date, campaign_id, score, is_anomaly, model_version, details) "
            "VALUES (%(date)s, %(campaign_id)s, %(score)s, %(is_anomaly)s, %(model_version)s, %(details)s) "
            "ON CONFLICT (date, campaign_id, model_version) DO UPDATE SET score = EXCLUDED.score, is_anomaly = EXCLUDED.is_anomaly, details = EXCLUDED.details",
            {**r, "details": Jsonb(r["details"])})
    conn.commit()
    return len(rows)
