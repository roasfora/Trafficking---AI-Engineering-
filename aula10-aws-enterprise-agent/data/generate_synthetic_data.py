"""Gera dados sintéticos DETERMINÍSTICOS: data/campaigns.csv e data/quality_results.json.

    python data/generate_synthetic_data.py

Cenário: "ontem" = 2026-12-10. A TrafficJunky tem 9 campanhas; ontem só 7 chegaram (a paginação da API ficou em 3 de 4
páginas), por isso o spend desce e os checks `completeness_row_count` e `pagination` ficam em WARN. O spend NÃO está
escrito à mão: resulta dos custos por campanha. Os estados dos checks são calculados por regras (abaixo), não escritos.

Disponibilidade por provider (como no curso): só o Voluum reporta revenue. Erobella e TrafficJunky: revenue vazio.
Todos os valores são fictícios.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import pathlib
import random
import statistics

HERE = pathlib.Path(__file__).resolve().parent
START, END = dt.date(2026, 11, 1), dt.date(2026, 12, 10)
SEED = 20261210
GEOS = ["PT", "DE", "FR", "ES", "IT", "NL"]
# provider -> (nº de campanhas, custo médio diário por campanha em EUR, CTR, CR)
SPEC = {"erobella": (6, 68.0, 0.012, 0.030), "trafficjunky": (9, 65.6, 0.0085, 0.025), "voluum": (11, 58.0, 0.0105, 0.034)}
IMPR_PER_EUR = 480
MISSING_TJ_ON_END = {"TJ-C08", "TJ-C09"}          # campanhas que não chegaram em 2026-12-10 (paginação incompleta)
VOLUUM_REVENUE_GAP = 1.28
COLUMNS = ["date", "campaign_id", "campaign_name", "provider", "geo", "impressions", "clicks", "conversions",
           "cost_eur", "revenue_eur"]
PREFIX = {"erobella": "ER", "trafficjunky": "TJ", "voluum": "VO"}
# regras dos checks
COMPLETENESS_WARN, COMPLETENESS_FAIL = 0.90, 0.60
RECONCILIATION_WARN, RECONCILIATION_FAIL = 0.02, 0.10
FRESHNESS_WARN_H, FRESHNESS_FAIL_H = 6, 30


def build_rows() -> list[dict]:
    rng = random.Random(SEED)
    rows = []
    day = START
    while day <= END:
        weekend = 0.93 if day.weekday() >= 5 else 1.0
        for provider, (n, base, ctr, cr) in SPEC.items():
            for i in range(1, n + 1):
                cid = f"{PREFIX[provider]}-C{i:02d}"
                if provider == "trafficjunky" and day == END and cid in MISSING_TJ_ON_END:
                    continue
                skew = 0.6 + 0.8 * ((i * 37) % 11) / 10                       # campanhas grandes e pequenas
                cost = round(base * skew * weekend * rng.uniform(0.92, 1.08), 2)
                impressions = int(cost * IMPR_PER_EUR * rng.uniform(0.95, 1.05))
                clicks = int(impressions * ctr * rng.uniform(0.93, 1.07))
                conversions = int(clicks * cr * rng.uniform(0.85, 1.15))
                revenue = round(cost * VOLUUM_REVENUE_GAP * rng.uniform(0.9, 1.1), 2) if provider == "voluum" else ""
                rows.append({"date": day.isoformat(), "campaign_id": cid, "campaign_name": f"{provider}-{GEOS[i % 6].lower()}-{i:02d}",
                             "provider": provider, "geo": GEOS[i % 6], "impressions": impressions, "clicks": clicks,
                             "conversions": conversions, "cost_eur": cost, "revenue_eur": revenue})
        day += dt.timedelta(days=1)
    return rows


def _chk(run_id, provider, dataset, layer, name, status, observed, expected, details, checked_at):
    # data_date = dia a que os dados se referem (extensão aos campos pedidos; checked_at é o momento do run)
    return {"data_date": run_id.rsplit("-", 3)[-3] + "-" + run_id.rsplit("-", 2)[-2] + "-" + run_id.rsplit("-", 1)[-1],
            "run_id": run_id, "provider": provider, "dataset": dataset, "layer": layer, "check_name": name,
            "status": status, "observed_value": observed, "expected_value": expected, "details": details,
            "checked_at": checked_at}


def build_quality(rows: list[dict]) -> list[dict]:
    """Calcula os checks por provider/dia com regras determinísticas."""
    by = {}
    for r in rows:
        by.setdefault((r["provider"], r["date"]), []).append(r)
    out = []
    for provider in SPEC:
        day = START + dt.timedelta(days=8)
        while day <= END:
            d = day.isoformat()
            today = by.get((provider, d), [])
            prev = [len(by.get((provider, (day - dt.timedelta(days=k)).isoformat()), [])) for k in range(1, 8)]
            median = statistics.median(prev)
            run = f"dq-{provider}-{d}"
            at = f"{(day + dt.timedelta(days=1)).isoformat()}T06:05:00Z"
            dataset = "analytics.campaign_performance_daily"

            # freshness (horas desde a última carga); incidente fixo: erobella 2026-12-05 chegou tarde
            lag = 31 if (provider == "erobella" and d == "2026-12-05") else 4
            st = "FAIL" if lag > FRESHNESS_FAIL_H else "WARN" if lag > FRESHNESS_WARN_H else "PASS"
            out.append(_chk(run, provider, dataset, "bronze", "freshness", st, lag, FRESHNESS_WARN_H,
                            f"last load {lag} h ago (WARN limit {FRESHNESS_WARN_H} h, FAIL limit {FRESHNESS_FAIL_H} h)", at))
            # completeness: linhas vs mediana dos 7 dias anteriores
            ratio = len(today) / median if median else 1.0
            st = "FAIL" if ratio < COMPLETENESS_FAIL else "WARN" if ratio < COMPLETENESS_WARN else "PASS"
            out.append(_chk(run, provider, dataset, "silver", "completeness_row_count", st, len(today), int(median),
                            f"{len(today)} campaigns with rows; median of the previous 7 days = {int(median)}", at))
            # pagination: páginas pedidas vs total
            pages_ok = 3 if (provider == "trafficjunky" and d == END.isoformat()) else 4
            st = "WARN" if pages_ok < 4 else "PASS"
            out.append(_chk(run, provider, dataset, "bronze", "pagination", st, pages_ok, 4,
                            f"API pages fetched: {pages_ok} of 4", at))
            # validity: custo não negativo e cliques <= impressões
            bad = sum(1 for r in today if r["clicks"] > r["impressions"] or r["cost_eur"] < 0)
            out.append(_chk(run, provider, dataset, "silver", "validity_non_negative_cost", "FAIL" if bad else "PASS",
                            bad, 0, f"{bad} invalid rows", at))
            # reconciliation: custo da camada gold vs total reportado pelo provider (±)
            diff = 0.043 if (provider == "voluum" and d == "2026-12-02") else \
                0.031 if (provider == "trafficjunky" and d == END.isoformat()) else 0.004
            st = "FAIL" if diff > RECONCILIATION_FAIL else "WARN" if diff > RECONCILIATION_WARN else "PASS"
            out.append(_chk(run, provider, dataset, "gold", "reconciliation_cost", st, diff, RECONCILIATION_WARN,
                            f"cost differs from the provider total by {diff:.1%}", at))
            # anomalies: custo do dia vs média dos 7 dias anteriores (só sinal; não é erro)
            cost = sum(r["cost_eur"] for r in today)
            base = [sum(r["cost_eur"] for r in by.get((provider, (day - dt.timedelta(days=k)).isoformat()), []))
                    for k in range(1, 8)]
            avg = sum(base) / 7
            dev = (cost / avg - 1) if avg else 0.0
            st = "WARN" if abs(dev) > 0.20 else "PASS"
            out.append(_chk(run, provider, dataset, "gold", "anomaly_daily_cost", st, round(dev, 3), 0.20,
                            f"daily cost {dev:+.1%} vs the average of the previous 7 days (an anomaly is a signal, not an error)", at))
            day += dt.timedelta(days=1)
    return out


def main() -> None:
    rows = build_rows()
    with open(HERE / "campaigns.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    quality = build_quality(rows)
    (HERE / "quality_results.json").write_text(json.dumps(quality, indent=1, ensure_ascii=False) + "\n")
    print(f"campaigns.csv: {len(rows)} linhas · quality_results.json: {len(quality)} checks")


if __name__ == "__main__":
    main()
