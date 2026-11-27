import psycopg
import pytest

from models import registry


def _reg(conn, name):
    return registry.register(conn, name, {"pipeline": "x"}, {"m": 1})


def test_version_increments(conn):
    assert [_reg(conn, "reg_test_a") for _ in range(3)] == [1, 2, 3]
    assert _reg(conn, "reg_test_other") == 1                      # contador por modelo


def test_only_one_active_version_per_model(conn):
    name = "reg_test_b"
    v1, v2 = _reg(conn, name), _reg(conn, name)
    registry.activate(conn, name, v1)
    registry.activate(conn, name, v2)
    rows = conn.execute("SELECT version, is_active, status FROM ml.models WHERE model_name = %s ORDER BY version", (name,)).fetchall()
    assert [(r["version"], r["is_active"], r["status"]) for r in rows] == [(1, False, "retired"), (2, True, "active")]


def test_database_forbids_two_active_versions(conn):
    name = "reg_test_c"
    v1, v2 = _reg(conn, name), _reg(conn, name)
    registry.activate(conn, name, v1)
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute("UPDATE ml.models SET is_active = true WHERE model_name = %s AND version = %s", (name, v2))
    conn.rollback()


def test_artifact_naming_and_load_active(conn, tmp_artifacts):
    name = "reg_test_d"
    v = registry.register(conn, name, {"pipeline": "hello"}, {})
    assert (tmp_artifacts / f"{name}_v001.joblib").exists() and registry.artifact_filename("campaign_risk", 2) == "campaign_risk_v002.joblib"
    registry.activate(conn, name, v)
    bundle, version = registry.load_active(conn, name)
    assert bundle["pipeline"] == "hello" and version == v


def test_load_active_without_model_fails_loudly(conn):
    with pytest.raises(LookupError):
        registry.load_active(conn, "model_that_does_not_exist")


def test_activate_unknown_version_raises(conn):
    with pytest.raises(ValueError):
        registry.activate(conn, "reg_test_e", 99)
