"""Dataset sintetico DETERMINISTICO (seed fixo) para a Aula 09. Sem dados pessoais, sem APIs externas.

36 campanhas, 3 providers, varios geos, de 2026-06-01 ate AS_OF_DATE (~5,6 meses). Padroes plantados:
estaveis, a deteriorar, novas, high/low volume, high CPC, high ROAS e algumas anomalias. O ruido e deliberado:
um dataset perfeito ensinaria que o ML e facil.

  python -m data.generate_dataset --init-schema          # cria schemas e carrega o dataset
  python -m data.generate_dataset --fault stale          # injeta um problema (ver FAULTS) para a demo do gate
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd

from common import config, db

SEED = 42
START_DATE = date(2026, 6, 1)
DOW_FACTOR = [0.95, 0.95, 0.97, 1.00, 1.05, 1.12, 1.02]     # Seg..Dom: o trafego tem sazonalidade semanal
DATA_SCALE = 1.2                                            # ajusta o nivel global (receita ~ 500k/mes)
PROVIDERS = {"ER": "erobella", "TJ": "trafficjunky", "VO": "voluum"}

# (codigo provider, formato, geo, perfil, data de inicio / deterioracao)
CAMPAIGN_SPECS = [
    ("ER", "Banner", "DE", "stable", None), ("ER", "Banner", "FR", "stable", None),
    ("ER", "Popunder", "ES", "high_volume", None), ("ER", "Popunder", "IT", "stable", None),
    ("ER", "Native", "FR", "deteriorating", date(2026, 8, 18)), ("ER", "Native", "UK", "stable", None),
    ("ER", "Video", "DE", "high_roas", None), ("ER", "Video", "PT", "low_volume", None),
    ("ER", "Push", "NL", "low_volume", None), ("ER", "Banner", "US", "high_cpc", None),
    ("ER", "Native", "ES", "new", date(2026, 10, 20)), ("ER", "Popunder", "UK", "deteriorating", date(2026, 9, 1)),
    ("TJ", "Banner", "DE", "deteriorating", date(2026, 11, 1)), ("TJ", "Banner", "FR", "high_volume", None),
    ("TJ", "Banner", "UK", "stable", None), ("TJ", "Popunder", "DE", "high_volume", None),
    ("TJ", "Popunder", "US", "high_cpc", None), ("TJ", "Native", "IT", "deteriorating", date(2026, 9, 15)),
    ("TJ", "Native", "ES", "stable", None), ("TJ", "Video", "FR", "stable", None),
    ("TJ", "Video", "DE", "high_roas", None), ("TJ", "Push", "PT", "low_volume", None),
    ("TJ", "Push", "NL", "new", date(2026, 11, 2)), ("TJ", "Native", "UK", "low_volume", None),
    ("VO", "Banner", "DE", "stable", None), ("VO", "Banner", "ES", "stable", None),
    ("VO", "Popunder", "FR", "deteriorating", date(2026, 7, 5)), ("VO", "Popunder", "UK", "high_volume", None),
    ("VO", "Native", "IT", "stable", None), ("VO", "Native", "DE", "high_roas", None),
    ("VO", "Native", "US", "high_cpc", None), ("VO", "Video", "ES", "low_volume", None),
    ("VO", "Video", "UK", "deteriorating", date(2026, 11, 5)), ("VO", "Push", "FR", "deteriorating", date(2026, 10, 28)),
    ("VO", "Push", "DE", "new", date(2026, 10, 8)), ("VO", "Banner", "NL", "deteriorating", date(2026, 11, 3)),
]

# perfil -> (spend/dia, cpc, roas base)  [intervalos U(a, b)]
PROFILES = {
    "stable":        ((150, 380), (0.06, 0.12), (1.10, 1.60)),
    "high_volume":   ((600, 900), (0.05, 0.09), (1.10, 1.50)),
    "low_volume":    ((35, 80),   (0.07, 0.14), (0.90, 1.60)),
    "high_cpc":      ((250, 450), (0.22, 0.30), (0.90, 1.10)),
    "high_roas":     ((70, 130),  (0.05, 0.08), (2.30, 3.20)),
    "deteriorating": ((250, 400), (0.07, 0.10), (1.60, 1.90)),
    "new":           ((120, 300), (0.06, 0.10), (1.10, 1.70)),
}

# Anomalias plantadas (campanha, data, tipo). As de Nov 20 sao as "anomalias de hoje" da demo.
ANOMALY_INJECTIONS = [
    ("ER-Banner-FR", date(2026, 8, 3), "spend_spike"),
    ("TJ-Native-ES", date(2026, 9, 9), "cr_collapse"),
    ("VO-Banner-ES", date(2026, 10, 5), "cpc_spike"),
    ("TJ-Video-FR", date(2026, 11, 12), "cr_collapse"),
    ("ER-Popunder-ES", date(2026, 11, 20), "spend_spike"),
    ("VO-Native-IT", date(2026, 11, 20), "cr_collapse"),
    ("TJ-Video-FR", date(2026, 11, 20), "cpc_spike"),
]

FAULTS = {
    "stale": "apaga os 2 ultimos dias (o job de ingestao nao correu)  -> freshness FAIL",
    "row_drop": "apaga metade das linhas do ultimo dia  -> row_count FAIL",
    "nulls": "coloca clicks=NULL em varias linhas  -> nulls FAIL",
    "duplicates": "duplica linhas do ultimo dia  -> duplicate_grain FAIL",
    "negative_cost": "cost negativo numa linha  -> negative_cost FAIL",
    "reconciliation": "desvia o gasto de um provider +4% vs daily_control  -> reconciliation WARN",
}


def _det_factor(day: date, t0: date) -> float:
    """Deterioracao: o ROAS cai 50% em 15 dias, fica baixo 10 dias e recupera em 10."""
    d = (day - t0).days
    if d < 0:
        return 1.0
    if d <= 15:
        return 1.0 - 0.5 * d / 15
    if d <= 25:
        return 0.5
    if d <= 35:
        return 0.5 + 0.5 * (d - 25) / 10
    return 1.0


def _ar1(rng: np.random.Generator, n: int, phi: float, sigma: float) -> np.ndarray:
    out = np.zeros(n)
    for i in range(1, n):
        out[i] = phi * out[i - 1] + rng.normal(0, sigma)
    return out


def campaign_name(code: str, source: str, geo: str) -> str:
    return f"{code}-{source}-{geo}"


def generate_dataset(end: date | None = None, seed: int = SEED) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Devolve (campaigns, performance_daily, daily_control). Puro e determinístico."""
    end = end or config.as_of_date()
    days = [START_DATE + timedelta(days=i) for i in range((end - START_DATE).days + 1)]
    n = len(days)
    dow = np.array([DOW_FACTOR[d.weekday()] for d in days])
    camp_rows, perf = [], []
    for cid, (code, source, geo, profile, special) in enumerate(CAMPAIGN_SPECS, start=1):
        rng = np.random.default_rng(seed * 1000 + cid)
        (s0, s1), (c0, c1), (r0, r1) = PROFILES[profile]
        spend0, cpc0, roas0 = rng.uniform(s0, s1) * DATA_SCALE, rng.uniform(c0, c1), rng.uniform(r0, r1)
        cr0, ctr0 = rng.uniform(0.008, 0.02), rng.uniform(0.008, 0.02)
        payout = roas0 * cpc0 / cr0                       # receita por conversao (constante da campanha)
        start = special if profile == "new" else START_DATE
        det_t0 = special if profile == "deteriorating" else None

        level = np.exp(_ar1(rng, n, 0.90, 0.03))          # o volume deriva devagar
        roas_drift = np.exp(_ar1(rng, n, 0.85, 0.05))     # a qualidade do trafego tem memoria
        name = campaign_name(code, source, geo)
        camp_rows.append((cid, name, PROVIDERS[code], source.lower(), geo, start))
        for i, day in enumerate(days):
            if day < start:
                continue
            age = (day - start).days
            ramp = min(1.0, 0.35 + 0.65 * age / 10) if profile == "new" else 1.0
            det = _det_factor(day, det_t0) if det_t0 else 1.0
            cpc_t = cpc0 * float(np.exp(rng.normal(0, 0.04))) * (1 + 0.5 * (1 - det))
            clicks_exp = spend0 / cpc0 * dow[i] * level[i] * ramp
            clicks = int(rng.poisson(max(clicks_exp, 1.0)))
            ctr_t = ctr0 * float(np.exp(rng.normal(0, 0.05)))
            impressions = int(clicks / ctr_t)
            roas_t = roas0 * det * roas_drift[i]
            cr_t = min(roas_t * cpc_t / payout, 0.5)
            conversions = int(rng.binomial(clicks, cr_t))
            cost = round(clicks * cpc_t, 4)
            revenue = round(conversions * payout * float(np.exp(rng.normal(0, 0.08))), 4)
            perf.append([day, cid, name, PROVIDERS[code], source.lower(), geo, impressions, clicks, conversions,
                         cost, revenue, round(revenue - cost, 4)])
    cols = ["date", "campaign_id", "campaign_name", "provider", "traffic_source", "geo", "impressions", "clicks",
            "conversions", "cost", "revenue", "profit"]
    df = pd.DataFrame(perf, columns=cols)
    df = _inject_anomalies(df)
    campaigns = pd.DataFrame(camp_rows, columns=["campaign_id", "campaign_name", "provider", "traffic_source", "geo", "start_date"])
    # daily_control: uma fonte INDEPENDENTE do gasto por provider (com um ruido minimo de arredondamento).
    rng = np.random.default_rng(seed)
    control = df.groupby(["date", "provider"], as_index=False)["cost"].sum().rename(columns={"cost": "spend_reported"})
    control["spend_reported"] = (control["spend_reported"] * (1 + rng.normal(0, 0.002, len(control)))).round(4)
    return campaigns, df, control


def _inject_anomalies(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for name, day, kind in ANOMALY_INJECTIONS:
        m = (df["campaign_name"] == name) & (df["date"] == day)
        if not m.any():
            continue
        if kind == "spend_spike":       # orcamento a fugir: volume x4, custo x6 (CPC sobe), conversoes so x2 (CR cai)
            for c, k in (("impressions", 4), ("clicks", 4), ("cost", 6), ("conversions", 2), ("revenue", 2)):
                df.loc[m, c] = (df.loc[m, c] * k).round(4 if c in ("cost", "revenue") else 0)
        elif kind == "cr_collapse":     # o trafego chega, a conversao desaparece (tracking? fraude? oferta em baixo?)
            df.loc[m, "conversions"] = (df.loc[m, "conversions"] * 0.1).round(0)
            df.loc[m, "revenue"] = (df.loc[m, "revenue"] * 0.1).round(4)
        elif kind == "cpc_spike":       # o leilao encareceu de repente
            df.loc[m, "cost"] = (df.loc[m, "cost"] * 4).round(4)
        df.loc[m, "profit"] = (df.loc[m, "revenue"] - df.loc[m, "cost"]).round(4)
    return df


def load_to_db(conn, end: date | None = None) -> dict:
    """Substitui analytics.* pelo dataset sintetico e sincroniza os targets de negocio. Devolve um resumo."""
    campaigns, perf, control = generate_dataset(end)
    conn.execute("TRUNCATE analytics.campaign_performance_daily, analytics.daily_control, analytics.campaigns CASCADE")
    with conn.cursor() as cur:
        with cur.copy("COPY analytics.campaigns (campaign_id, campaign_name, provider, traffic_source, geo, start_date) FROM STDIN") as cp:
            for r in campaigns.itertuples(index=False):
                cp.write_row(tuple(r))
        with cur.copy("COPY analytics.campaign_performance_daily (date, campaign_id, campaign_name, provider, traffic_source, geo, "
                      "impressions, clicks, conversions, cost, revenue, profit) FROM STDIN") as cp:
            for r in perf.itertuples(index=False):
                cp.write_row(tuple(r))
        with cur.copy("COPY analytics.daily_control (date, provider, spend_reported) FROM STDIN") as cp:
            for r in control.itertuples(index=False):
                cp.write_row(tuple(r))
    sync_business_targets(conn)
    conn.commit()
    return {"campaigns": len(campaigns), "rows": len(perf), "date_min": perf["date"].min(), "date_max": perf["date"].max(),
            "providers": perf["provider"].nunique(), "geos": perf["geo"].nunique()}


def sync_business_targets(conn) -> None:
    """config/targets.yaml -> ml.business_targets (o dashboard le a tabela, nao o ficheiro)."""
    for month, target in config.targets_config()["business_targets"]["revenue"].items():
        conn.execute(
            "INSERT INTO ml.business_targets (month, metric, target) VALUES (%s, 'revenue', %s) "
            "ON CONFLICT (month, metric) DO UPDATE SET target = EXCLUDED.target",
            (date.fromisoformat(str(month)), float(target)),
        )


def inject_fault(conn, fault: str) -> None:
    """Estraga os dados de proposito (em `analytics`) para mostrar o data quality gate a bloquear o treino."""
    last = conn.execute("SELECT max(date) AS d FROM analytics.campaign_performance_daily").fetchone()["d"]
    cpd = "analytics.campaign_performance_daily"
    if fault == "stale":
        conn.execute(f"DELETE FROM {cpd} WHERE date > %s", (last - timedelta(days=2),))
    elif fault == "row_drop":
        conn.execute(f"DELETE FROM {cpd} WHERE date = %s AND campaign_id %% 2 = 0", (last,))
    elif fault == "nulls":
        conn.execute(f"UPDATE {cpd} SET clicks = NULL WHERE date = %s AND campaign_id %% 3 = 0", (last,))
    elif fault == "duplicates":
        conn.execute(f"INSERT INTO {cpd} SELECT * FROM {cpd} WHERE date = %s AND campaign_id <= 5", (last,))
    elif fault == "negative_cost":
        conn.execute(f"UPDATE {cpd} SET cost = -cost WHERE date = %s AND campaign_id = 3", (last,))
    elif fault == "reconciliation":
        conn.execute("UPDATE analytics.daily_control SET spend_reported = spend_reported * 0.96 "
                     "WHERE date = %s AND provider = 'trafficjunky'", (last,))
    else:
        raise ValueError(f"fault desconhecida: {fault}. Opcoes: {sorted(FAULTS)}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--init-schema", action="store_true", help="aplica sql/*.sql antes de carregar")
    ap.add_argument("--reset-ml", action="store_true", help="esvazia as tabelas ml.* (modelos, previsoes...) antes de carregar")
    ap.add_argument("--fault", choices=sorted(FAULTS), help="depois de carregar, injeta um problema de dados")
    a = ap.parse_args()
    with db.connect() as conn:
        if a.init_schema:
            db.apply_schema(conn)
        if a.reset_ml:
            db.reset_ml_tables(conn)
        info = load_to_db(conn)
        print(f"dataset: {info['rows']} linhas, {info['campaigns']} campanhas, {info['providers']} providers, "
              f"{info['geos']} geos, {info['date_min']} -> {info['date_max']}")
        if a.fault:
            inject_fault(conn, a.fault)
            conn.commit()
            print(f"fault injetada: {a.fault} ({FAULTS[a.fault]})")


if __name__ == "__main__":
    main()
