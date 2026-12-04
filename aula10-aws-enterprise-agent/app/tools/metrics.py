"""Business tool: get_campaign_metrics. SQL fixo e parametrizado; o modelo nunca escreve SQL.

Backends: synthetic (data/campaigns.csv) e postgres (só leitura). Todas as métricas agregadas são razões de somas.
"""
from __future__ import annotations

import csv
import datetime as dt
from typing import Any, Protocol

from app.config import Settings, get_settings
from app.models import MetricsQuery

PROVIDERS = ("erobella", "trafficjunky", "voluum")
REVENUE_PROVIDERS = {"voluum"}
SUMS = ("impressions", "clicks", "conversions", "cost_eur", "revenue_eur")


class MetricsRepository(Protocol):
    source: str

    def rows(self, provider: str | None, start: dt.date, end: dt.date) -> list[dict[str, Any]]:
        """Linhas campanha×dia (campos: date, campaign_id, provider, impressions, clicks, conversions, cost_eur, revenue_eur)."""


class SyntheticMetricsRepository:
    source = "synthetic:data/campaigns.csv"

    def __init__(self, settings: Settings):
        self._rows: list[dict[str, Any]] | None = None
        self._path = settings.data_dir / "campaigns.csv"

    def _load(self):
        if self._rows is None:
            with open(self._path, newline="") as f:
                self._rows = [{
                    "date": dt.date.fromisoformat(r["date"]), "campaign_id": r["campaign_id"], "provider": r["provider"],
                    "impressions": int(r["impressions"]), "clicks": int(r["clicks"]), "conversions": int(r["conversions"]),
                    "cost_eur": float(r["cost_eur"]),
                    "revenue_eur": float(r["revenue_eur"]) if r["revenue_eur"] != "" else None,
                } for r in csv.DictReader(f)]
        return self._rows

    def rows(self, provider, start, end):
        return [r for r in self._load() if start <= r["date"] <= end and provider in (None, r["provider"])]


DAILY_SQL = """
SELECT date, campaign_id, provider, impressions, clicks, conversions, cost AS cost_eur, revenue AS revenue_eur
FROM analytics.published_campaign_performance_daily
WHERE date BETWEEN %(start)s AND %(end)s AND (%(provider)s::text IS NULL OR provider = %(provider)s)
"""


class PostgresMetricsRepository:
    source = "postgres:analytics.published_campaign_performance_daily"

    def __init__(self, settings: Settings):
        self._dsn, self._timeout_ms = settings.pg_dsn, int(settings.tool_timeout_seconds * 1000)

    def rows(self, provider, start, end):
        import psycopg  # extra opcional: pip install '.[postgres]'
        from psycopg.rows import dict_row

        with psycopg.connect(self._dsn, row_factory=dict_row, autocommit=False,
                             options=f"-c statement_timeout={self._timeout_ms} -c default_transaction_read_only=on") as conn:
            with conn.cursor() as cur:
                cur.execute(DAILY_SQL, {"provider": provider, "start": start, "end": end})
                out = cur.fetchall()
            conn.rollback()
        return [{k: (float(v) if hasattr(v, "as_tuple") else v) for k, v in r.items()} for r in out]


def get_repository(settings: Settings | None = None) -> MetricsRepository:
    s = settings or get_settings()
    return PostgresMetricsRepository(s) if s.data_backend == "postgres" else SyntheticMetricsRepository(s)


def _sum(rows: list[dict[str, Any]], key: str) -> float:
    return float(sum(r[key] or 0 for r in rows))


def compute_metric(metric: str, rows: list[dict[str, Any]], days: int) -> tuple[float | None, str]:
    """Devolve (valor, unidade). Aditivas: valor por período; razões: razão de somas; indefinido => None."""
    if metric == "spend":
        return round(_sum(rows, "cost_eur"), 2), "EUR"
    if metric in ("impressions", "clicks", "conversions"):
        return int(_sum(rows, metric)), "count"
    num_den = {"cpc": ("cost_eur", "clicks", "EUR"), "ctr": ("clicks", "impressions", "ratio"),
               "cr": ("conversions", "clicks", "ratio"), "roas": ("revenue_eur", "cost_eur", "ratio")}[metric]
    den = _sum(rows, num_den[1])
    if den == 0:
        return None, num_den[2]
    return _sum(rows, num_den[0]) / den, num_den[2]


def _round(metric: str, v: float | None) -> float | None:
    if v is None:
        return None
    return round(v, 4 if metric in ("ctr", "cr") else 4 if metric == "cpc" else 2 if metric == "roas" else 2)


def get_campaign_metrics_impl(q: MetricsQuery, repo: MetricsRepository | None = None,
                              settings: Settings | None = None) -> dict[str, Any]:
    s = settings or get_settings()
    repo = repo or get_repository(s)
    days = (q.end_date - q.start_date).days + 1
    b_start, b_end = q.start_date - dt.timedelta(days=s.baseline_days), q.start_date - dt.timedelta(days=1)
    providers = list(PROVIDERS) if q.provider == "all" else [q.provider]
    cur_all = repo.rows(None if q.provider == "all" else q.provider, q.start_date, q.end_date)
    base_all = repo.rows(None if q.provider == "all" else q.provider, b_start, b_end)

    out_rows = []
    for p in providers:
        cur = [r for r in cur_all if r["provider"] == p]
        base = [r for r in base_all if r["provider"] == p]
        row: dict[str, Any] = {"provider": p}
        if q.metric == "roas" and p not in REVENUE_PROVIDERS:
            row.update(value=None, unit="ratio", note=f"{p} does not report revenue: ROAS is unavailable (NULL, not 0).")
            out_rows.append(row)
            continue
        if not cur:
            row.update(value=None, unit="", note="no data for this provider and period (not zero).")
            out_rows.append(row)
            continue
        value, unit = compute_metric(q.metric, cur, days)
        row.update(value=_round(q.metric, value), unit=unit,
                   campaigns_with_data_on_end_date=len({r["campaign_id"] for r in cur if r["date"] == q.end_date}))
        if base:
            b_days = len({r["date"] for r in base})
            b_value, _ = compute_metric(q.metric, base, b_days)
            additive = q.metric in ("spend", "impressions", "clicks", "conversions")
            comparable_cur = value / days if additive and value is not None else value       # por dia vs por dia
            comparable_base = b_value / b_days if additive and b_value is not None else b_value
            row["baseline"] = {
                "window": f"{b_start.isoformat()}..{b_end.isoformat()}", "days_with_data": b_days,
                "value": _round(q.metric, comparable_base), "basis": "per day average" if additive else "ratio of sums",
                "avg_campaigns_per_day": round(len({(r["date"], r["campaign_id"]) for r in base}) / b_days, 1),
            }
            row["change_vs_baseline_pct"] = (round((comparable_cur / comparable_base - 1) * 100, 1)
                                             if comparable_cur is not None and comparable_base else None)
        out_rows.append(row)
    return {"metric": q.metric, "definition": _DEFINITIONS[q.metric], "start_date": q.start_date.isoformat(),
            "end_date": q.end_date.isoformat(), "rows": out_rows, "source": repo.source}


_DEFINITIONS = {
    "spend": "SUM(cost_eur)", "impressions": "SUM(impressions)", "clicks": "SUM(clicks)",
    "conversions": "SUM(conversions) (approved)", "cpc": "SUM(cost)/SUM(clicks)", "ctr": "SUM(clicks)/SUM(impressions)",
    "cr": "SUM(conversions)/SUM(clicks)", "roas": "SUM(revenue)/SUM(cost), voluum only",
}
