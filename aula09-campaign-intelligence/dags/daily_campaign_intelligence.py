"""DAG `daily_campaign_intelligence`: inferencia DIARIA (nao treina).

    check_data_quality -> build_latest_features -> load_active_model
        -> predict_campaign_risk | generate_forecast | detect_anomalies
        -> persist_predictions -> publish_dashboard_data

Data quality FAIL bloqueia o run: as previsoes de ontem ficam como estao (melhor dados velhos e confiaveis do que
previsoes novas sobre dados maus). "Airflow orchestrates; it does not contain ML logic": as tasks chamam workflows/daily.py.
O mesmo fluxo corre sem Airflow: `python -m workflows.daily`.
"""

from __future__ import annotations

import re
from datetime import datetime

from airflow.providers.standard.operators.python import PythonOperator
from airflow.sdk import DAG


def _step(name: str):
    def call(**ctx):
        from workflows import daily

        return getattr(daily, name)("af-" + re.sub(r"[^A-Za-z0-9_-]", "-", ctx["run_id"]))
    return call


with DAG(
    dag_id="daily_campaign_intelligence",
    description="Features -> previsao de risco, forecast e anomalias -> PostgreSQL -> dashboard",
    schedule="30 6 * * *",             # todos os dias, 06:30
    start_date=datetime(2026, 11, 1),
    catchup=False,
    max_active_runs=1,
    tags=["aula09", "ml"],
) as dag:
    t = {n: PythonOperator(task_id=n, python_callable=_step(n)) for n in [
        "check_data_quality", "build_latest_features", "load_active_model", "predict_campaign_risk",
        "generate_forecast", "detect_anomalies", "persist_predictions", "publish_dashboard_data"]}

    t["check_data_quality"] >> t["build_latest_features"] >> t["load_active_model"]
    t["load_active_model"] >> [t["predict_campaign_risk"], t["generate_forecast"], t["detect_anomalies"]]
    [t["predict_campaign_risk"], t["generate_forecast"], t["detect_anomalies"]] >> t["persist_predictions"]
    t["persist_predictions"] >> t["publish_dashboard_data"]
