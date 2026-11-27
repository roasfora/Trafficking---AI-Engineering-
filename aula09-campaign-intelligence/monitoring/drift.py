"""Monitorizacao: quatro perguntas diferentes (nao as confundir).

    Data Quality           -> os dados sao validos?                     (quality/data_quality_gate.py)
    Data Drift             -> os dados ainda se parecem com os do treino?   (aqui)
    Prediction Drift       -> as previsoes estao a mudar?                    (aqui)
    Model Performance Drift-> o modelo esta a piorar, agora que ha labels?   (aqui)

Um modelo pode estar com dados validos, sem drift e mesmo assim errar mais; e pode haver drift sem perda de performance.
Tudo fica em ml.monitoring_results.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd
from psycopg.types.json import Jsonb
from sklearn.metrics import roc_auc_score

from common import config
from features.build_features import NUMERIC_FEATURES, TARGET

# A idade da campanha cresce 1 dia por dia por construcao: nao e drift, e calendario.
EXCLUDED_FROM_DRIFT = {"campaign_age_days"}


def _status(value: float, warn: float, alert: float) -> str:
    return "ALERT" if value >= alert else ("WARN" if value >= warn else "OK")


def data_drift(feats: pd.DataFrame, ref_stats: dict, as_of: date, window_days: int = 7) -> list[dict]:
    """Desvio da media recente face a media do treino, em desvios-padrao do treino. Tambem regista o rácio dos std."""
    cfg = config.model_config()["monitoring"]["data_drift"]
    recent = feats[(feats["date"] > as_of - timedelta(days=window_days)) & (feats["date"] <= as_of)]
    out = []
    for f in NUMERIC_FEATURES:
        if f in EXCLUDED_FROM_DRIFT or f not in ref_stats or recent[f].dropna().empty:
            continue
        ref = ref_stats[f]
        shift = abs(float(recent[f].mean()) - ref["mean"]) / ref["std"] if ref["std"] > 0 else 0.0
        std_ratio = float(recent[f].std(ddof=0)) / ref["std"] if ref["std"] > 0 else None
        out.append({"monitor_type": "data_drift", "subject": f, "metric": "mean_shift_in_train_std", "value": float(shift),
                    "threshold": cfg["warn"], "status": _status(shift, cfg["warn"], cfg["alert"]),
                    "details": {"recent_mean": float(recent[f].mean()), "train_mean": ref["mean"], "train_std": ref["std"], "std_ratio": std_ratio}})
    return out


def psi(reference: np.ndarray, current: np.ndarray, bins: int = 10) -> float:
    """Population Stability Index entre duas distribuicoes. <0.10 estavel; 0.10-0.25 a mudar; >0.25 mudou muito."""
    reference, current = np.asarray(reference, float), np.asarray(current, float)
    edges = np.unique(np.quantile(reference, np.linspace(0, 1, bins + 1)))
    edges[0], edges[-1] = -np.inf, np.inf
    r = np.histogram(reference, edges)[0] / len(reference)
    c = np.histogram(current, edges)[0] / len(current)
    r, c = np.clip(r, 1e-4, None), np.clip(c, 1e-4, None)
    return float(np.sum((c - r) * np.log(c / r)))


def prediction_drift(reference_scores, recent_scores, high_share_ref: float | None = None) -> list[dict]:
    cfg = config.model_config()["monitoring"]["prediction_drift_psi"]
    if len(recent_scores) < 10:
        return []
    val = psi(reference_scores, recent_scores)
    return [{"monitor_type": "prediction_drift", "subject": "risk_probability", "metric": "psi", "value": val,
             "threshold": cfg["warn"], "status": _status(val, cfg["warn"], cfg["alert"]),
             "details": {"mean_ref": float(np.mean(reference_scores)), "mean_recent": float(np.mean(recent_scores)), "n_recent": int(len(recent_scores))}}]


def performance_drift(preds: pd.DataFrame, feats: pd.DataFrame, as_of: date) -> list[dict]:
    """ROC-AUC das previsoes recentes face aos labels que ja chegaram (o dia D+1 ja aconteceu)."""
    cfg = config.model_config()["monitoring"]["performance"]
    p = preds[(preds["prediction_date"] > as_of - timedelta(days=cfg["window_days"]))]
    lab = feats[["campaign_id", "date", TARGET]].rename(columns={"date": "prediction_date"})
    j = p.merge(lab, on=["campaign_id", "prediction_date"]).dropna(subset=[TARGET])
    if j[TARGET].nunique() < 2 or len(j) < 30:
        return [{"monitor_type": "model_performance", "subject": "roc_auc", "metric": "roc_auc", "value": None, "threshold": cfg["min_roc_auc"],
                 "status": "WARN", "details": {"reason": "labels insuficientes", "n_labelled": int(len(j))}}]
    auc = float(roc_auc_score(j[TARGET].astype(int), j["risk_probability"]))
    return [{"monitor_type": "model_performance", "subject": "roc_auc", "metric": "roc_auc", "value": auc, "threshold": cfg["min_roc_auc"],
             "status": "ALERT" if auc < cfg["min_roc_auc"] else "OK", "details": {"n_labelled": int(len(j))}}]


def persist_monitoring(conn, results: list[dict], model_name: str, model_version: int, as_of: date) -> int:
    for r in results:
        conn.execute(
            "INSERT INTO ml.monitoring_results (as_of_date, monitor_type, model_name, model_version, subject, metric, value, threshold, status, details) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (as_of, r["monitor_type"], model_name, model_version, r["subject"], r["metric"], r["value"], r["threshold"], r["status"], Jsonb(r["details"])))
    conn.commit()
    return len(results)


def run_monitoring(conn, bundle: dict, version: int, as_of: date) -> list[dict]:
    """Corre os 3 tipos de monitorizacao para o modelo de risco ativo e persiste."""
    from features.build_features import load_features

    name = config.model_config()["risk"]["model_name"]
    feats = load_features(conn)
    rows = conn.execute("SELECT prediction_date, campaign_id, risk_probability FROM ml.campaign_predictions "
                        "WHERE model_name = %s AND model_version = %s AND prediction_date > %s::date - 7", (name, version, as_of)).fetchall()
    recent = pd.DataFrame(rows, columns=["prediction_date", "campaign_id", "risk_probability"])
    allrows = conn.execute("SELECT prediction_date, campaign_id, risk_probability FROM ml.campaign_predictions "
                           "WHERE model_name = %s AND model_version = %s", (name, version)).fetchall()
    allp = pd.DataFrame(allrows, columns=["prediction_date", "campaign_id", "risk_probability"])
    results = data_drift(feats, bundle["reference_stats"], as_of)
    results += prediction_drift(bundle["reference_scores"], recent["risk_probability"].astype(float).to_numpy())
    results += performance_drift(allp.assign(risk_probability=allp["risk_probability"].astype(float)), feats, as_of)
    persist_monitoring(conn, results, name, version, as_of)
    return results
