"""Fixtures. Os testes usam uma base SEPARADA (ci_test) e artefactos num diretorio temporario: nunca tocam na demo."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://ci:ci@localhost:5437/ci_test")
_ART = tempfile.mkdtemp(prefix="aula09_artifacts_")
os.environ["ARTIFACT_DIR"] = _ART
os.environ["AS_OF_DATE"] = "2026-11-20"

from common import db  # noqa: E402
from data import generate_dataset as gd  # noqa: E402
from features import build_features as bf  # noqa: E402


@pytest.fixture(scope="session")
def source_df():
    """Dataset sintetico em memoria (sem base de dados)."""
    _, perf, _ = gd.generate_dataset()
    perf = perf.copy()
    for c in ("cost", "revenue", "profit"):
        perf[c] = perf[c].astype(float)
    return perf


@pytest.fixture(scope="session")
def feats_df(source_df):
    return bf.build_features(source_df)


@pytest.fixture(scope="session")
def pipeline_db():
    """ci_test limpa + dataset + treino semanal + inferencia diaria, uma vez por sessao."""
    try:
        conn = db.connect()
    except Exception as e:  # pragma: no cover
        pytest.skip(f"PostgreSQL de teste indisponivel ({e}): docker compose up -d postgres")
    db.apply_schema(conn)
    db.reset_ml_tables(conn)
    gd.load_to_db(conn)
    conn.close()
    from workflows import daily, train

    t = train.run_all(verbose=False)
    d = daily.run_all(verbose=False)
    return {"train": t, "daily": d}


@pytest.fixture()
def conn(pipeline_db):
    c = db.connect()
    yield c
    c.rollback()
    # o registry faz commit: apaga os modelos de teste para nao poluirem os outros testes
    c.execute("DELETE FROM ml.models WHERE model_name ~ '^(gate_test|reg_test)'")
    c.commit()
    c.close()


@pytest.fixture()
def tmp_artifacts(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ARTIFACT_DIR", str(tmp_path))
    return tmp_path
