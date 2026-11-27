"""Ligacao ao PostgreSQL (psycopg 3, linhas como dict) e helpers de schema."""

from __future__ import annotations

from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from common import config

SQL_FILES = ["01_source_schema.sql", "02_ml_schema.sql", "03_views.sql", "04_seed.sql"]


def connect(url: str | None = None) -> psycopg.Connection:
    return psycopg.connect(url or config.database_url(), row_factory=dict_row, autocommit=False)


def apply_schema(conn: psycopg.Connection) -> None:
    """Aplica sql/*.sql (idempotente). Usado pelos testes e por `python -m data.generate_dataset --init-schema`."""
    for name in SQL_FILES:
        conn.execute((config.ROOT / "sql" / name).read_text(encoding="utf-8"))
    conn.commit()


def reset_ml_tables(conn: psycopg.Connection) -> None:
    """Esvazia tudo o que o ML produz (nao toca em analytics)."""
    conn.execute(
        "TRUNCATE ml.campaign_features_daily, ml.models, ml.model_runs, ml.campaign_predictions, ml.forecasts, "
        "ml.anomalies, ml.campaign_clusters, ml.monitoring_results, ml.dq_gate_results"
    )
    conn.commit()
