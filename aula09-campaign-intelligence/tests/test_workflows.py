import pandas as pd

from common import config


def test_weekly_training_activated_models(pipeline_db, conn):
    assert pipeline_db["train"]["status"] == "ACTIVATED" and pipeline_db["train"]["gate"] == "PASS"
    active = {r["model_name"] for r in conn.execute("SELECT model_name FROM ml.models WHERE is_active").fetchall()}
    assert active == {"campaign_risk", "revenue_forecast", "anomaly_iforest"}


def test_daily_run_writes_predictions_for_every_campaign(pipeline_db, conn):
    assert pipeline_db["daily"]["status"] == "OK"
    n = conn.execute("SELECT count(*) AS n FROM ml.v_latest_risk").fetchone()["n"]
    assert n == 36
    r = conn.execute("SELECT min(risk_probability) lo, max(risk_probability) hi, count(DISTINCT risk_band) bands FROM ml.v_latest_risk").fetchone()
    assert 0 <= r["lo"] <= r["hi"] <= 1 and r["bands"] >= 2


def test_risk_bands_follow_the_configuration(pipeline_db, conn):
    b = config.model_config()["risk"]["bands"]
    for row in conn.execute("SELECT risk_probability p, risk_band band FROM ml.v_latest_risk").fetchall():
        expected = "HIGH" if row["p"] >= b["high"] else "MEDIUM" if row["p"] >= b["medium"] else "LOW"
        assert row["band"] == expected


def test_predictions_carry_top_drivers(pipeline_db, conn):
    row = conn.execute("SELECT top_drivers FROM ml.v_latest_risk ORDER BY risk_probability DESC LIMIT 1").fetchone()
    assert 1 <= len(row["top_drivers"]) <= 4 and {"feature", "contribution", "value"} <= set(row["top_drivers"][0])


def test_daily_run_does_not_train(pipeline_db, conn):
    """O diario nao cria modelos: so le o ativo."""
    from workflows import daily

    before = conn.execute("SELECT count(*) AS n FROM ml.models").fetchone()["n"]
    daily.run_all(verbose=False)
    conn.rollback()
    assert conn.execute("SELECT count(*) AS n FROM ml.models").fetchone()["n"] == before


def test_forecast_vs_target_is_persisted(pipeline_db, conn):
    m = conn.execute("SELECT * FROM ml.v_month_forecast").fetchone()
    assert m["month_target"] == 545000 and m["expected_month_lower"] < m["expected_month"] < m["expected_month_upper"]
    assert abs(m["gap"] - (m["expected_month"] - m["month_target"])) < 1e-6


def test_anomalies_are_persisted_with_details(pipeline_db, conn):
    rows = conn.execute("SELECT * FROM ml.v_anomalies_active WHERE date = '2026-11-20' AND is_anomaly").fetchall()
    assert len(rows) >= 3 and "cpc" in rows[0]["details"]


def test_segments_have_four_or_more_labels(pipeline_db, conn):
    n = conn.execute("SELECT count(DISTINCT cluster_id) AS n, count(*) AS c FROM ml.campaign_clusters").fetchone()
    assert n["n"] == 4 and n["c"] == 36


def test_monitoring_results_cover_the_three_types(pipeline_db, conn):
    types = {r["monitor_type"] for r in conn.execute("SELECT DISTINCT monitor_type FROM ml.monitoring_results").fetchall()}
    assert types == {"data_drift", "prediction_drift", "model_performance"}


def test_dags_are_thin_and_do_not_import_ml_libraries():
    """"Airflow orchestrates; it does not contain ML logic": as DAGs nao importam sklearn/pandas/models."""
    import ast
    from pathlib import Path

    for f in (config.ROOT / "dags").glob("*.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        top = {n.module.split(".")[0] if isinstance(n, ast.ImportFrom) else a.name.split(".")[0]
               for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom)) for a in (getattr(n, "names", None) or [None])
               for n in [n] if True} if False else set()
        for n in tree.body:
            if isinstance(n, ast.ImportFrom) and n.module:
                top.add(n.module.split(".")[0])
            elif isinstance(n, ast.Import):
                top.update(a.name.split(".")[0] for a in n.names)
        assert not top & {"sklearn", "pandas", "numpy", "models", "features", "evaluation", "joblib"}, f.name
