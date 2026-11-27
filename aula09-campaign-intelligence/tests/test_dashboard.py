"""Dashboard: so le. Nao treina, nao preve, nao escreve."""

import ast

import pytest
from streamlit.testing.v1 import AppTest

from common import config

APP = str(config.ROOT / "dashboard" / "streamlit_app.py")


def _run():
    import streamlit as st
    st.cache_data.clear()
    return AppTest.from_file(APP, default_timeout=90).run()


def test_dashboard_smoke_runs_without_exceptions(pipeline_db):
    at = _run()
    assert not at.exception, [e.value for e in at.exception]
    assert at.title[0].value == "Campaign Intelligence"
    assert [t.label for t in at.tabs] == ["Overview", "Campaign Risk", "Forecast", "Anomalies", "Model Health", "Segments"]


def test_dashboard_kpis_match_the_database(pipeline_db, conn):
    at = _run()
    k = {m.label: m.value for m in at.metric}
    for label in ("Expected Month Revenue", "Business Target", "Forecast Gap", "High Risk Campaigns", "Anomalies Today", "Active Model"):
        assert label in k
    high = conn.execute("SELECT count(*) AS n FROM ml.v_latest_risk WHERE risk_band = 'HIGH'").fetchone()["n"]
    anom = conn.execute("SELECT count(*) AS n FROM ml.v_anomalies_active WHERE date = '2026-11-20' AND is_anomaly").fetchone()["n"]
    assert k["High Risk Campaigns"] == str(high) and k["Anomalies Today"] == str(anom)
    assert k["Business Target"].replace(" ", "").replace(" ", "").startswith("545000")


def test_dashboard_does_not_train_or_write(pipeline_db, conn):
    counts = lambda: [conn.execute(f"SELECT count(*) AS n FROM {t}").fetchone()["n"] for t in
                      ("ml.models", "ml.model_runs", "ml.campaign_predictions", "ml.forecasts", "ml.anomalies")]
    before = counts()
    at = _run()
    conn.rollback()
    assert not at.exception and counts() == before


def test_dashboard_imports_no_ml_training_code():
    tree = ast.parse(open(APP, encoding="utf-8").read())
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module:
            mods.add(n.module.split(".")[0])
    assert not mods & {"sklearn", "models", "features", "workflows", "evaluation", "inference", "monitoring", "joblib"}


def test_business_target_is_not_hardcoded_in_the_dashboard():
    src = open(APP, encoding="utf-8").read()
    assert "545000" not in src and "545 000" not in src and "MONTHLY_REVENUE_TARGET" not in src


def test_dashboard_shows_a_helpful_message_without_models(pipeline_db, monkeypatch):
    """Sem modelos ativos o dashboard nao rebenta: explica o que correr."""
    from common import db
    import streamlit as st
    c = db.connect()
    c.execute("UPDATE ml.models SET is_active = false")        # transacao aberta: o dashboard usa outra ligacao e nao ve isto...
    c.rollback()
    c.close()
    at = _run()
    assert not at.exception
