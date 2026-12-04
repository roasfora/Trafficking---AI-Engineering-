"""Business tool: get_data_quality_status. O estado PASS/WARN/FAIL vem dos checks (regras determinísticas); o modelo só lê."""
from __future__ import annotations

import json
from typing import Any, Protocol

from app.config import Settings, get_settings
from app.models import QualityQuery

ORDER = {"FAIL": 0, "WARN": 1, "PASS": 2}


class QualityRepository(Protocol):
    source: str

    def checks(self, provider: str, date: str) -> list[dict[str, Any]]: ...


class SyntheticQualityRepository:
    source = "synthetic:data/quality_results.json"

    def __init__(self, settings: Settings):
        self._path, self._data = settings.data_dir / "quality_results.json", None

    def checks(self, provider, date):
        if self._data is None:
            self._data = json.loads(self._path.read_text())
        return [c for c in self._data if c["provider"] == provider and c["data_date"] == date]


DQ_SQL = """
SELECT run_id, provider, dataset, layer, check_name, status, observed_value, expected_value, details, checked_at
FROM data_quality.check_results
WHERE provider = %(provider)s AND run_id = (
    SELECT run_id FROM data_quality.check_results WHERE provider = %(provider)s AND data_date = %(day)s
    ORDER BY checked_at DESC LIMIT 1)
"""


class PostgresQualityRepository:
    source = "postgres:data_quality.check_results"

    def __init__(self, settings: Settings):
        self._dsn, self._timeout_ms = settings.pg_dsn, int(settings.tool_timeout_seconds * 1000)

    def checks(self, provider, date):
        import psycopg
        from psycopg.rows import dict_row

        with psycopg.connect(self._dsn, row_factory=dict_row, autocommit=False,
                             options=f"-c statement_timeout={self._timeout_ms} -c default_transaction_read_only=on") as conn:
            with conn.cursor() as cur:
                cur.execute(DQ_SQL, {"provider": provider, "day": date})
                rows = cur.fetchall()
            conn.rollback()
        return [{k: (str(v) if k == "checked_at" else v) for k, v in r.items()} for r in rows]


def get_quality_repository(settings: Settings | None = None) -> QualityRepository:
    s = settings or get_settings()
    return PostgresQualityRepository(s) if s.data_backend == "postgres" else SyntheticQualityRepository(s)


def get_data_quality_status_impl(q: QualityQuery, repo: QualityRepository | None = None) -> dict[str, Any]:
    repo = repo or get_quality_repository()
    checks = sorted(repo.checks(q.provider, q.date.isoformat()), key=lambda c: (ORDER[c["status"]], c["check_name"]))
    counts = {s: sum(c["status"] == s for c in checks) for s in ("PASS", "WARN", "FAIL")}
    overall = "NO_DATA" if not checks else "FAIL" if counts["FAIL"] else "WARN" if counts["WARN"] else "PASS"
    slim = lambda c: {k: c[k] for k in ("check_name", "layer", "status", "observed_value", "expected_value", "details")}  # noqa: E731
    return {
        "provider": q.provider, "date": q.date.isoformat(), "overall_status": overall, "counts": counts,
        "warnings": [slim(c) for c in checks if c["status"] == "WARN"],
        "failures": [slim(c) for c in checks if c["status"] == "FAIL"],
        "checks": [slim(c) for c in checks],
        "checked_at": max((c["checked_at"] for c in checks), default=None),
        "source": repo.source,
        "note": "NO_DATA means no Data Quality run exists for this provider and day: trust cannot be assessed."
        if not checks else "Status is computed by deterministic rules, not by the model.",
    }
