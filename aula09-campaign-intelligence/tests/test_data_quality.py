"""Data quality gate: "Bad data should not produce a new model."  Os problemas sao injetados dentro da transacao do teste."""

import pytest

from data import generate_dataset as gd
from models import registry
from quality import data_quality_gate as dq


def test_healthy_data_passes(conn):
    r = dq.run_data_quality_gate(conn)
    assert r.status == "PASS" and {c.name for c in r.checks} == {"freshness", "row_count", "nulls_critical", "duplicate_grain", "negative_cost", "reconciliation"}


@pytest.mark.parametrize("fault,failed_check", [("stale", "freshness"), ("row_drop", "row_count"), ("nulls", "nulls_critical"),
                                                ("duplicates", "duplicate_grain"), ("negative_cost", "negative_cost")])
def test_critical_faults_block(conn, fault, failed_check):
    gd.inject_fault(conn, fault)                              # nao faz commit: o rollback do fixture desfaz
    r = dq.run_data_quality_gate(conn, persist=False)
    assert r.status == "FAIL" and r.blocked
    assert any(c.name == failed_check and c.status == "FAIL" for c in r.checks)
    with pytest.raises(dq.DataQualityGateFailed):
        dq.enforce(conn, persist=False)


def test_reconciliation_is_a_warning_and_does_not_block(conn):
    gd.inject_fault(conn, "reconciliation")
    r = dq.run_data_quality_gate(conn, persist=False)
    assert r.status == "WARN" and not r.blocked
    assert [c.name for c in r.checks if c.status == "WARN"] == ["reconciliation"]


def test_results_are_persisted(conn):
    r = dq.run_data_quality_gate(conn)
    rows = conn.execute("SELECT check_name, gate_status FROM ml.dq_gate_results WHERE gate_run_id = %s", (r.gate_run_id,)).fetchall()
    assert len(rows) == 6 and {x["gate_status"] for x in rows} == {"PASS"}


def test_training_is_blocked_when_data_quality_fails(pipeline_db, tmp_artifacts):
    """Fluxo completo: dados maus -> run BLOCKED, nenhum modelo novo, o ativo continua."""
    from common import db
    from workflows import train

    with db.connect() as c:
        before = c.execute("SELECT count(*) AS n, max(version) AS v FROM ml.models WHERE model_name = 'campaign_risk'").fetchone()
        gd.inject_fault(c, "stale")
        c.commit()
    try:
        out = train.run_all(verbose=False)
    finally:
        with db.connect() as c:
            gd.load_to_db(c)                                  # repoe os dados saudaveis
    assert out["status"] == "BLOCKED" and "freshness" in out["failed"]
    with db.connect() as c:
        after = c.execute("SELECT count(*) AS n, max(version) AS v FROM ml.models WHERE model_name = 'campaign_risk'").fetchone()
        run = c.execute("SELECT status, details FROM ml.model_runs WHERE run_id = %s", (out["run_id"],)).fetchone()
        assert registry.get_active(c, "campaign_risk") is not None
    assert after == before and run["status"] == "BLOCKED" and run["details"]["failed_checks"][0]["check"] == "freshness"
