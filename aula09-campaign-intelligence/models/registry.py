"""Registo de modelos MINIMO (sem MLflow): ficheiros .joblib em artifacts/ + uma linha por versao em ml.models.

  register()  -> grava o artefacto e cria a versao N+1 (status 'candidate')
  activate()  -> torna essa versao a ativa; a anterior passa a 'retired' (no maximo UMA ativa por modelo,
                 garantido por um indice unico parcial na base de dados)
  reject()    -> a gate falhou: fica 'rejected' (auditavel) e NAO toca no modelo ativo
  load_active() -> devolve o bundle (pipeline + metadados) do modelo ativo

O artefacto e um dict: {"model": <objeto sklearn>, "meta": {...}}. Em producao seria um Model Registry (ex.: SageMaker).
"""

from __future__ import annotations

from pathlib import Path

import joblib
from psycopg.types.json import Jsonb

from common import config


def artifact_filename(model_name: str, version: int) -> str:
    return f"{model_name}_v{version:03d}.joblib"


def next_version(conn, model_name: str) -> int:
    row = conn.execute("SELECT coalesce(max(version), 0) + 1 AS v FROM ml.models WHERE model_name = %s", (model_name,)).fetchone()
    return int(row["v"])


def register(conn, model_name: str, bundle: dict, metrics: dict, training_start=None, training_end=None) -> int:
    """Grava o artefacto e a linha em ml.models como 'candidate'. Devolve a versao."""
    version = next_version(conn, model_name)
    path = config.artifact_dir() / artifact_filename(model_name, version)
    joblib.dump(bundle, path)
    conn.execute(
        "INSERT INTO ml.models (model_name, version, training_start, training_end, artifact_path, metrics, status, is_active) "
        "VALUES (%s, %s, %s, %s, %s, %s, 'candidate', false)",
        (model_name, version, training_start, training_end, str(path.relative_to(config.ROOT) if path.is_relative_to(config.ROOT) else path), Jsonb(metrics)),
    )
    conn.commit()
    return version


def activate(conn, model_name: str, version: int) -> None:
    """Uma transacao: a ativa atual -> retired, a nova -> active. Nunca ha zero nem duas ativas a meio."""
    conn.execute("UPDATE ml.models SET is_active = false, status = 'retired' WHERE model_name = %s AND is_active", (model_name,))
    n = conn.execute("UPDATE ml.models SET is_active = true, status = 'active' WHERE model_name = %s AND version = %s",
                     (model_name, version)).rowcount
    if n != 1:
        conn.rollback()
        raise ValueError(f"versao inexistente: {model_name} v{version}")
    conn.commit()


def reject(conn, model_name: str, version: int) -> None:
    conn.execute("UPDATE ml.models SET status = 'rejected' WHERE model_name = %s AND version = %s AND NOT is_active",
                 (model_name, version))
    conn.commit()


def get_active(conn, model_name: str) -> dict | None:
    return conn.execute("SELECT * FROM ml.models WHERE model_name = %s AND is_active", (model_name,)).fetchone()


def _resolve(path: str) -> Path:
    p = Path(path)
    return p if p.is_absolute() else config.ROOT / p


def load_bundle(row: dict) -> dict:
    return joblib.load(_resolve(row["artifact_path"]))


def load_active(conn, model_name: str) -> tuple[dict, int]:
    """(bundle, version) do modelo ativo. Levanta se nao houver nenhum: sem modelo ativo nao ha previsoes."""
    row = get_active(conn, model_name)
    if row is None:
        raise LookupError(f"nao ha modelo ativo para '{model_name}': corre o treino semanal primeiro")
    return load_bundle(row), int(row["version"])


# --------------------------------------------------------------------------- ml.model_runs ("Model Quality is data too")
def start_run(conn, run_id: str, model_name: str, bounds: dict | None = None) -> None:
    b = bounds or {}
    conn.execute(
        "INSERT INTO ml.model_runs (run_id, model_name, status, train_start, train_end, validation_start, validation_end, test_start, test_end) "
        "VALUES (%s, %s, 'RUNNING', %s, %s, %s, %s, %s, %s) ON CONFLICT (run_id) DO NOTHING",
        (run_id, model_name, b.get("train_start"), b.get("train_end"), b.get("validation_start"), b.get("validation_end"),
         b.get("test_start"), b.get("test_end")))
    conn.commit()


def finish_run(conn, run_id: str, status: str, metrics: dict | None = None, artifact_path: str | None = None,
               details: dict | None = None) -> None:
    """status: PASS (gate passou, modelo ativado) | FAIL (gate falhou, modelo anterior mantido) | BLOCKED (data quality FAIL)."""
    conn.execute("UPDATE ml.model_runs SET finished_at = now(), status = %s, metrics = %s, artifact_path = %s, details = %s WHERE run_id = %s",
                 (status, Jsonb(metrics or {}), artifact_path, Jsonb(details or {}), run_id))
    conn.commit()
