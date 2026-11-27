"""Workflow DIARIO de inferencia. Cada funcao e uma task da DAG `daily_campaign_intelligence` (e do fallback sem Airflow).

    python -m workflows.daily

Diario  = features -> previsoes -> forecast -> anomalias (NAO treina). Semanal = retreino (workflows/train.py).
Nao se retreina todos os dias: o modelo ativo so muda se um modelo novo passar a Model Quality Gate.
"""

from __future__ import annotations

import argparse
from datetime import datetime

import joblib

from common import config, db
from features import build_features as bf
from inference import detect_anomalies as da
from inference import predict_forecast as pf
from inference import predict_risk as pr
from inference.segments import persist_segments
from models import clustering as cl
from models import registry
from monitoring import drift
from quality import data_quality_gate as dq
from workflows.train import ANOMALY, FORECAST, RISK, run_dir


def new_run_id() -> str:
    return f"daily-{datetime.now():%Y%m%dT%H%M%S}"


def check_data_quality(run_id: str) -> dict:
    with db.connect() as conn:
        result = dq.enforce(conn)                           # FAIL -> levanta: nada corre, as previsoes de ontem ficam
        return {"gate": result.status, "warnings": [c.name for c in result.checks if c.status == "WARN"]}


def build_latest_features(run_id: str) -> dict:
    with db.connect() as conn:
        return bf.build_and_store(conn)


def load_active_model(run_id: str) -> dict:
    """Verifica que ha modelo ativo de cada tipo. Sem modelo ativo nao ha previsoes (corre o treino semanal)."""
    with db.connect() as conn:
        out = {}
        for name in (RISK, FORECAST, ANOMALY):
            row = registry.get_active(conn, name)
            if row is None:
                raise LookupError(f"sem modelo ativo para '{name}': corre `python -m workflows.train`")
            out[name] = int(row["version"])
        return out


def predict_campaign_risk(run_id: str) -> int:
    with db.connect() as conn:
        bundle, version = registry.load_active(conn, RISK)
        rows = pr.predict_risk(conn, bundle, version, config.as_of_date())
    joblib.dump(rows, run_dir(run_id) / "risk_rows.joblib")
    return len(rows)


def generate_forecast(run_id: str) -> int:
    from models.train_forecast import daily_frame

    with db.connect() as conn:
        bundle, version = registry.load_active(conn, FORECAST)
        rows = pf.forecast_rows(bundle, daily_frame(bf.load_source(conn)), config.as_of_date(), pf._target_lookup(conn), version)
    joblib.dump(rows, run_dir(run_id) / "forecast_rows.joblib")
    return len(rows)


def detect_anomalies(run_id: str) -> int:
    with db.connect() as conn:
        bundle, version = registry.load_active(conn, ANOMALY)
        rows = da.anomaly_rows(bundle, bf.load_source(conn), config.as_of_date(), version)
    joblib.dump(rows, run_dir(run_id) / "anomaly_rows.joblib")
    return sum(r["is_anomaly"] for r in rows)


def persist_predictions(run_id: str) -> dict:
    d = run_dir(run_id)
    with db.connect() as conn:
        return {"risk": pr.persist_predictions(conn, joblib.load(d / "risk_rows.joblib")),
                "forecast": pf.persist_forecasts(conn, joblib.load(d / "forecast_rows.joblib")),
                "anomalies": da.persist_anomalies(conn, joblib.load(d / "anomaly_rows.joblib"))}


def publish_dashboard_data(run_id: str) -> dict:
    """Monitorizacao (data/prediction/performance drift) + snapshot de segmentos: o que o dashboard le."""
    as_of = config.as_of_date()
    with db.connect() as conn:
        bundle, version = registry.load_active(conn, RISK)
        results = drift.run_monitoring(conn, bundle, version, as_of)
        persist_segments(conn, cl.build_segments(bf.load_source(conn), as_of), as_of)
    return {"monitoring_checks": len(results), "alerts": [r["subject"] for r in results if r["status"] == "ALERT"]}


def run_all(run_id: str | None = None, verbose: bool = True) -> dict:
    run_id = run_id or new_run_id()
    say = print if verbose else (lambda *a, **k: None)
    say(f"== daily_campaign_intelligence  run_id={run_id}  as_of={config.as_of_date()}")
    try:
        say("[1] check_data_quality   ", check_data_quality(run_id))
    except dq.DataQualityGateFailed as e:
        say("   BLOCKED:", e)
        return {"run_id": run_id, "status": "BLOCKED", "reason": str(e)}
    say("[2] build_latest_features", build_latest_features(run_id))
    say("[3] load_active_model     ", load_active_model(run_id))
    say("[4] predict_campaign_risk ", predict_campaign_risk(run_id), "previsoes")
    say("[5] generate_forecast     ", generate_forecast(run_id), "linhas")
    n_anom = detect_anomalies(run_id)
    say("[6] detect_anomalies      ", n_anom, "anomalias no periodo recente")
    say("[7] persist_predictions   ", persist_predictions(run_id))
    pub = publish_dashboard_data(run_id)
    say("[8] publish_dashboard_data", pub)
    return {"run_id": run_id, "status": "OK", **pub}


def main() -> None:
    argparse.ArgumentParser(description="Inferencia diaria sem Airflow").parse_args()
    out = run_all()
    raise SystemExit(1 if out["status"] == "BLOCKED" else 0)


if __name__ == "__main__":
    main()
