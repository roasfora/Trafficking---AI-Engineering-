"""Model Quality Gate: "A model must beat a simple baseline to be useful."  FAIL nunca ativa; o anterior continua."""

import pytest

from evaluation import model_gate as mg
from models import registry

GOOD = {"roc_auc": 0.86, "recall": 0.40, "f1": 0.50}
BASE = {"f1": 0.13}


def test_good_model_passes():
    d = mg.risk_model_gate(GOOD, BASE)
    assert d.passed and d.status == "PASS" and all(c["passed"] for c in d.checks)


@pytest.mark.parametrize("bad", [{**GOOD, "roc_auc": 0.70}, {**GOOD, "recall": 0.20}, {**GOOD, "f1": 0.10}, {**GOOD, "roc_auc": None}])
def test_bad_model_fails(bad):
    d = mg.risk_model_gate(bad, BASE)
    assert not d.passed and d.reason.startswith("falhou")


def test_thresholds_are_configurable():
    cfg = {"min_roc_auc": 0.95, "min_recall": 0.35, "must_beat_baseline": True}
    assert not mg.risk_model_gate(GOOD, BASE, cfg).passed
    assert mg.risk_model_gate(GOOD, {"f1": 0.9}, {"min_roc_auc": 0.7, "min_recall": 0.3, "must_beat_baseline": False}).passed


def test_forecast_gate_requires_beating_baseline():
    assert mg.forecast_model_gate({"mae": 500}, {"mae": 700}).passed
    assert not mg.forecast_model_gate({"mae": 800}, {"mae": 700}).passed


def _register(conn, name, auc):
    return registry.register(conn, name, {"pipeline": f"model-{auc}"}, {"test": {"roc_auc": auc}})


def test_bad_model_does_not_activate_and_previous_stays_active(conn):
    name = "gate_test_a"
    v1 = _register(conn, name, 0.86)
    assert mg.apply_gate(conn, mg.risk_model_gate(GOOD, BASE), name, v1) == "activated"
    v2 = _register(conn, name, 0.60)
    assert mg.apply_gate(conn, mg.risk_model_gate({**GOOD, "roc_auc": 0.60}, BASE), name, v2) == "kept_previous"
    active = registry.get_active(conn, name)
    assert active["version"] == v1
    assert conn.execute("SELECT status FROM ml.models WHERE model_name=%s AND version=%s", (name, v2)).fetchone()["status"] == "rejected"


def test_good_model_activates_and_retires_previous(conn):
    name = "gate_test_b"
    v1 = _register(conn, name, 0.80)
    mg.apply_gate(conn, mg.risk_model_gate(GOOD, BASE), name, v1)
    v2 = _register(conn, name, 0.88)
    mg.apply_gate(conn, mg.risk_model_gate(GOOD, BASE), name, v2)
    assert registry.get_active(conn, name)["version"] == v2
    assert conn.execute("SELECT status FROM ml.models WHERE model_name=%s AND version=%s", (name, v1)).fetchone()["status"] == "retired"


def test_failed_weekly_run_keeps_the_active_model(pipeline_db, conn, monkeypatch, tmp_artifacts):
    """Fluxo completo: com a gate impossivel de passar, o treino semanal NAO muda o modelo ativo."""
    from common import config
    from workflows import train

    before = registry.get_active(conn, "campaign_risk")["version"]
    monkeypatch.setitem(config.model_config()["risk"]["gate"], "min_roc_auc", 0.999)
    out = train.run_all(verbose=False)
    conn.rollback()
    assert out["status"] == "KEPT_PREVIOUS" and out["gate"] == "FAIL"
    assert registry.get_active(conn, "campaign_risk")["version"] == before
    run = conn.execute("SELECT status, details FROM ml.model_runs WHERE run_id = %s", (out["run_id"],)).fetchone()
    assert run["status"] == "FAIL" and run["details"]["action"] == "kept_previous"
