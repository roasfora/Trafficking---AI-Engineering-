"""Data Quality Gate (versao simplificada da Aula 08).  "Bad data should not produce a new model."

Checks sobre analytics.campaign_performance_daily:
    freshness           o ultimo dia esta atualizado?                          critical
    row_count           o ultimo dia tem linhas suficientes?                   critical
    nulls_critical      ha NULLs em colunas criticas (ultimos 30 dias)?        critical
    duplicate_grain     ha mais de uma linha por campanha x dia?               critical
    negative_cost       ha custos negativos?                                   critical
    reconciliation      o gasto bate com daily_control (fonte independente)?   warning

Gate: algum critical a falhar -> FAIL (treino/previsao BLOQUEADOS); so warnings -> WARN (continua e avisa); senao PASS.
Cada execucao fica em ml.dq_gate_results: "Data Quality is data".
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date

from common import config

CPD = "analytics.campaign_performance_daily"


class DataQualityGateFailed(RuntimeError):
    def __init__(self, result: "GateResult"):
        failed = ", ".join(c.name for c in result.checks if c.status == "FAIL")
        super().__init__(f"data quality gate FAIL ({failed}): treino/previsao bloqueados")
        self.result = result


@dataclass
class CheckResult:
    name: str
    severity: str                  # critical | warning
    status: str                    # PASS | WARN | FAIL
    observed: float | None
    expected: str
    message: str


@dataclass
class GateResult:
    gate_run_id: str
    as_of: date
    checks: list[CheckResult] = field(default_factory=list)

    @property
    def status(self) -> str:
        if any(c.status == "FAIL" for c in self.checks):
            return "FAIL"
        return "WARN" if any(c.status == "WARN" for c in self.checks) else "PASS"

    @property
    def blocked(self) -> bool:
        return self.status == "FAIL"


def _mk(name: str, severity: str, ok: bool, observed, expected: str, message: str) -> CheckResult:
    status = "PASS" if ok else ("FAIL" if severity == "critical" else "WARN")
    return CheckResult(name, severity, status, None if observed is None else float(observed), expected, message)


def check_freshness(conn, as_of: date, cfg: dict) -> CheckResult:
    last = conn.execute(f"SELECT max(date) AS d FROM {CPD}").fetchone()["d"]
    lag = None if last is None else (as_of - last).days
    ok = lag is not None and lag <= cfg["max_staleness_days"]
    return _mk("freshness", "critical", ok, lag, f"<= {cfg['max_staleness_days']} dia(s) de atraso",
               f"ultimo dia com dados: {last} (as_of {as_of})")


def check_row_count(conn, as_of: date, cfg: dict) -> CheckResult:
    r = conn.execute(
        f"WITH last AS (SELECT max(date) AS d FROM {CPD}), c AS (SELECT date, count(*) AS n FROM {CPD} GROUP BY date) "
        "SELECT (SELECT n FROM c, last WHERE c.date = last.d) AS latest, "
        "(SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY n) FROM (SELECT n FROM c, last WHERE c.date < last.d "
        " ORDER BY c.date DESC LIMIT 7) t) AS typical").fetchone()
    latest, typical = r["latest"], r["typical"]
    ratio = None if not typical else float(latest) / float(typical)
    ok = ratio is not None and ratio >= cfg["min_rows_ratio"]
    return _mk("row_count", "critical", ok, ratio, f">= {cfg['min_rows_ratio']:.0%} da mediana dos 7 dias anteriores",
               f"ultimo dia: {latest} linhas; tipico: {typical}")


def check_nulls(conn, as_of: date, cfg: dict) -> CheckResult:
    cols = cfg["critical_columns"]
    expr = " + ".join(f"count(*) FILTER (WHERE {c} IS NULL)" for c in cols)
    n = conn.execute(f"SELECT ({expr}) AS n FROM {CPD} WHERE date > %s::date - 30", (as_of,)).fetchone()["n"]
    return _mk("nulls_critical", "critical", n == 0, n, "0 NULLs em colunas criticas (30d)", f"{n} NULLs em {cols}")


def check_duplicate_grain(conn, as_of: date, cfg: dict) -> CheckResult:
    n = conn.execute(f"SELECT count(*) AS n FROM (SELECT 1 FROM {CPD} GROUP BY campaign_id, date HAVING count(*) > 1) t").fetchone()["n"]
    return _mk("duplicate_grain", "critical", n == 0, n, "0 duplicados em campaign_id x date", f"{n} pares campaign_id x date duplicados")


def check_negative_cost(conn, as_of: date, cfg: dict) -> CheckResult:
    n = conn.execute(f"SELECT count(*) AS n FROM {CPD} WHERE cost < 0").fetchone()["n"]
    return _mk("negative_cost", "critical", n == 0, n, "0 linhas com cost < 0", f"{n} linhas com custo negativo")


def check_reconciliation(conn, as_of: date, cfg: dict) -> CheckResult:
    r = conn.execute(
        f"SELECT coalesce(max(abs(p.spend - c.spend_reported) / nullif(c.spend_reported, 0)) * 100, 0) AS pct FROM "
        f"(SELECT date, provider, sum(cost) AS spend FROM {CPD} GROUP BY 1, 2) p "
        "JOIN analytics.daily_control c USING (date, provider) WHERE p.date > %s::date - 7", (as_of,)).fetchone()
    pct = float(r["pct"])
    return _mk("reconciliation", "warning", pct <= cfg["reconciliation_warn_pct"], pct,
               f"<= {cfg['reconciliation_warn_pct']}% de diferenca (7d)", f"maior desvio gasto vs daily_control: {pct:.2f}%")


CHECKS = [check_freshness, check_row_count, check_nulls, check_duplicate_grain, check_negative_cost, check_reconciliation]


def run_data_quality_gate(conn, as_of: date | None = None, persist: bool = True) -> GateResult:
    as_of = as_of or config.as_of_date()
    cfg = config.model_config()["data_quality"]
    result = GateResult(gate_run_id=f"dq-{uuid.uuid4().hex[:10]}", as_of=as_of)
    for check in CHECKS:
        result.checks.append(check(conn, as_of, cfg))
    if persist:
        for c in result.checks:
            conn.execute(
                "INSERT INTO ml.dq_gate_results (gate_run_id, as_of_date, check_name, severity, status, observed, expected, message, gate_status) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (result.gate_run_id, as_of, c.name, c.severity, c.status, c.observed, c.expected, c.message, result.status))
        conn.commit()
    return result


def enforce(conn, as_of: date | None = None, persist: bool = True) -> GateResult:
    """Corre a gate; FAIL levanta DataQualityGateFailed (o treino/inferencia nao arranca)."""
    result = run_data_quality_gate(conn, as_of, persist=persist)
    if result.blocked:
        raise DataQualityGateFailed(result)
    return result
