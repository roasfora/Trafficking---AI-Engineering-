"""Feature engineering: campaign_id x date -> features ate D + target (ROAS de D+1 < 1).

Regras (cada uma tem um teste em tests/test_features.py):
  * as features da linha D usam SO dados ate D (inclusive): rolling para tras, nunca `center=True`;
  * `shift(-1)` aparece APENAS no target;
  * o ultimo dia de cada campanha fica sem target (D+1 ainda nao aconteceu) e nunca entra no treino;
  * tudo e calculado por campanha (groupby): campanhas nunca se misturam;
  * janelas de N dias exigem N dias de historico (min_periods=N): nos primeiros dias as features sao NULL.
  * os racios sao "ratio of sums" (soma do numerador / soma do denominador), nunca media de racios.

Pressupoe uma linha por campanha e dia, sem buracos (verificado por `check_no_gaps`).
"""

from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

from common import config

NUMERIC_FEATURES = [
    "spend_1d", "spend_3d_avg", "spend_7d_avg",
    "clicks_1d", "clicks_3d_avg",
    "ctr_1d", "cpc_1d", "cr_1d", "roas_1d",
    "cpc_3d", "cr_3d", "roas_3d",
    "cpc_7d", "cr_7d", "roas_7d",
    "spend_change_3d", "cpc_change_3d", "cr_change_3d", "cr_vs_7d",
    "campaign_age_days",
]
CATEGORICAL_FEATURES = ["provider", "traffic_source", "geo", "day_of_week"]
FEATURE_COLUMNS = NUMERIC_FEATURES + CATEGORICAL_FEATURES
KEY_COLUMNS = ["campaign_id", "date"]
TARGET = "underperform_tomorrow"

SOURCE_COLUMNS = ["date", "campaign_id", "provider", "traffic_source", "geo", "impressions", "clicks",
                  "conversions", "cost", "revenue"]


class LeakageError(AssertionError):
    """As features de uma linha D dependem de dados depois de D (ou o target nao e o de D+1)."""


def safe_div(num: pd.Series, den: pd.Series) -> pd.Series:
    """num/den com NULL (NaN) quando o denominador e 0: um racio sem volume nao e 0, e desconhecido."""
    den = den.astype(float)
    return (num.astype(float) / den.where(den != 0)).replace([np.inf, -np.inf], np.nan)


def check_no_gaps(source: pd.DataFrame) -> None:
    """Rolling por linhas == rolling por dias SO se nao houver buracos. Verifica-se, nao se assume."""
    d = pd.to_datetime(source["date"])
    span = d.groupby(source["campaign_id"]).agg(lambda s: (s.max() - s.min()).days + 1)
    rows = source.groupby("campaign_id").size()
    bad = (span != rows)
    if bad.any():
        raise ValueError(f"campanhas com dias em falta ou duplicados: {sorted(bad[bad].index.tolist())}")


def build_features(source: pd.DataFrame) -> pd.DataFrame:
    """Funcao pura: DataFrame de analytics.campaign_performance_daily -> DataFrame de features + target."""
    df = source[SOURCE_COLUMNS].copy()
    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values(KEY_COLUMNS).reset_index(drop=True)
    for c in ("impressions", "clicks", "conversions", "cost", "revenue"):
        df[c] = df[c].astype(float)
    g = df.groupby("campaign_id", sort=False)

    def rsum(col: str, w: int) -> pd.Series:          # soma dos ULTIMOS w dias (inclui D, nunca depois)
        return g[col].transform(lambda s: s.rolling(w, min_periods=w).sum())

    out = df[KEY_COLUMNS + ["provider", "traffic_source", "geo"]].copy()
    out["spend_1d"] = df["cost"]
    out["spend_3d_avg"] = rsum("cost", 3) / 3
    out["spend_7d_avg"] = rsum("cost", 7) / 7
    out["clicks_1d"] = df["clicks"]
    out["clicks_3d_avg"] = rsum("clicks", 3) / 3
    out["ctr_1d"] = safe_div(df["clicks"], df["impressions"])
    out["cpc_1d"] = safe_div(df["cost"], df["clicks"])
    out["cr_1d"] = safe_div(df["conversions"], df["clicks"])
    out["roas_1d"] = safe_div(df["revenue"], df["cost"])
    for w in (3, 7):
        out[f"cpc_{w}d"] = safe_div(rsum("cost", w), rsum("clicks", w))
        out[f"cr_{w}d"] = safe_div(rsum("conversions", w), rsum("clicks", w))
        out[f"roas_{w}d"] = safe_div(rsum("revenue", w), rsum("cost", w))

    # variacao 3d: janela 3d que acaba em D vs janela 3d que acabou ha 3 dias (D-5..D-3). Tambem so passado.
    def prev3(col: str) -> pd.Series:
        return out.groupby("campaign_id", sort=False)[col].shift(3)

    out["spend_change_3d"] = safe_div(out["spend_3d_avg"], prev3("spend_3d_avg")) - 1
    out["cpc_change_3d"] = safe_div(out["cpc_3d"], prev3("cpc_3d")) - 1
    out["cr_change_3d"] = safe_div(out["cr_3d"], prev3("cr_3d")) - 1
    out["cr_vs_7d"] = safe_div(out["cr_1d"], out["cr_7d"])

    first_seen = g["date"].transform("min")             # primeiro dia da campanha ate D (nunca depois)
    out["campaign_age_days"] = (df["date"] - first_seen).dt.days
    out["day_of_week"] = df["date"].dt.weekday

    # --- TARGET: o UNICO sitio com shift(-1). ROAS(D+1) < limiar; so vale se D+1 existe mesmo (dia seguinte). ---
    thr = config.targets_config()["risk_target"]["roas_threshold"]
    g2 = out.groupby("campaign_id", sort=False)
    next_roas = g2["roas_1d"].shift(-1)
    next_day = df.groupby("campaign_id", sort=False)["date"].shift(-1)
    has_next = (next_day - df["date"]) == pd.Timedelta(days=1)
    out[TARGET] = np.where(has_next & next_roas.notna(), (next_roas < thr).astype(float), np.nan)
    out["date"] = out["date"].dt.date
    return out[KEY_COLUMNS + ["provider", "traffic_source", "geo"] + NUMERIC_FEATURES + ["day_of_week", TARGET]]


# --------------------------------------------------------------------------- anti-leakage
def check_no_leakage(source: pd.DataFrame, features: pd.DataFrame, n_dates: int = 12, seed: int = 7) -> dict:
    """Prova por reconstrucao: recalcula as features de D com a fonte TRUNCADA em D. Se forem iguais as guardadas,
    a feature nao usou o futuro. Verifica tambem o target e o ultimo dia. Levanta LeakageError."""
    problems: list[str] = []
    src = source.copy()
    src["date"] = pd.to_datetime(src["date"])
    feats = features.copy()
    feats["date"] = pd.to_datetime(feats["date"])
    dates = sorted(feats["date"].unique())
    rng = np.random.default_rng(seed)
    sample = [dates[i] for i in rng.choice(len(dates), size=min(n_dates, len(dates)), replace=False)]
    for d in sample:
        trunc = build_features(src[src["date"] <= d])
        trunc["date"] = pd.to_datetime(trunc["date"])
        a = trunc[trunc["date"] == d].set_index("campaign_id")[NUMERIC_FEATURES].sort_index()
        b = feats[feats["date"] == d].set_index("campaign_id")[NUMERIC_FEATURES].sort_index()
        if not np.allclose(a.to_numpy(float), b.to_numpy(float), equal_nan=True, rtol=1e-9, atol=1e-9):
            problems.append(f"features de {d.date()} mudam quando se remove o futuro")
        if trunc.loc[trunc["date"] == d, TARGET].notna().any():
            problems.append(f"o target de {d.date()} existe sem dados de D+1")
    # target == ROAS(D+1) < 1, recalculado a partir da fonte
    thr = config.targets_config()["risk_target"]["roas_threshold"]
    roas = (src["revenue"].astype(float) / src["cost"].astype(float)).rename("roas")
    nxt = src.assign(roas=roas, date=src["date"] - pd.Timedelta(days=1))[["campaign_id", "date", "roas"]]
    chk = feats.merge(nxt, on=["campaign_id", "date"], how="left")
    labelled = chk[TARGET].notna()
    expected = (chk.loc[labelled, "roas"] < thr).astype(float)
    if not np.array_equal(chk.loc[labelled, TARGET].to_numpy(float), expected.to_numpy(float)):
        problems.append("o target nao e ROAS(D+1) < 1")
    if chk.loc[chk["roas"].isna(), TARGET].notna().any():
        problems.append("ha target nas linhas sem dia seguinte")
    last = feats.groupby("campaign_id")["date"].transform("max") == feats["date"]
    if feats.loc[last, TARGET].notna().any():
        problems.append("o ultimo dia de uma campanha tem target")
    if problems:
        raise LeakageError("; ".join(sorted(set(problems))))
    return {"dates_checked": len(sample), "rows": len(feats), "status": "no leakage detected"}


# --------------------------------------------------------------------------- split temporal
def add_target_date(feats: pd.DataFrame) -> pd.DataFrame:
    out = feats.copy()
    out["target_date"] = pd.to_datetime(out["date"]) + pd.Timedelta(days=1)
    return out


def temporal_split(feats: pd.DataFrame, cfg: dict | None = None) -> dict[str, pd.DataFrame]:
    """past -> train, later -> validation, latest -> test. Por data do target; nunca aleatorio.
    So linhas com target e com todas as features entram."""
    cfg = cfg or config.model_config()["splits"]
    train_end = pd.Timestamp(cfg["train_end"])
    val_end = pd.Timestamp(cfg["validation_end"])
    df = add_target_date(feats)
    df = df[df[TARGET].notna()].dropna(subset=NUMERIC_FEATURES).copy()
    df[TARGET] = df[TARGET].astype(int)
    return {
        "train": df[df["target_date"] <= train_end],
        "validation": df[(df["target_date"] > train_end) & (df["target_date"] <= val_end)],
        "test": df[df["target_date"] > val_end],
    }


def split_bounds(splits: dict[str, pd.DataFrame]) -> dict:
    """Datas (do target) de cada split, para ml.model_runs."""
    out = {}
    for name, d in splits.items():
        out[f"{name}_start"] = d["target_date"].min().date() if len(d) else None
        out[f"{name}_end"] = d["target_date"].max().date() if len(d) else None
    return out


# --------------------------------------------------------------------------- base de dados
def load_source(conn) -> pd.DataFrame:
    rows = conn.execute(
        "SELECT date, campaign_id, provider, traffic_source, geo, impressions, clicks, conversions, cost, revenue "
        "FROM analytics.campaign_performance_daily ORDER BY campaign_id, date"
    ).fetchall()
    df = pd.DataFrame(rows, columns=SOURCE_COLUMNS)
    for c in ("impressions", "clicks", "conversions", "cost", "revenue"):
        df[c] = pd.to_numeric(df[c]).astype(float)
    return df


def write_features(conn, feats: pd.DataFrame) -> int:
    cols = KEY_COLUMNS + ["provider", "traffic_source", "geo"] + NUMERIC_FEATURES + ["day_of_week", TARGET]
    obj = feats[cols].astype(object).where(feats[cols].notna(), None)
    conn.execute("TRUNCATE ml.campaign_features_daily")
    with conn.cursor() as cur:
        with cur.copy(f"COPY ml.campaign_features_daily ({', '.join(cols)}) FROM STDIN") as cp:
            for r in obj.itertuples(index=False):
                row = list(r)
                for i, c in enumerate(cols):
                    if row[i] is not None and c in ("campaign_age_days", "day_of_week", TARGET, "campaign_id"):
                        row[i] = int(row[i])
                cp.write_row(row)
    conn.commit()
    return len(feats)


def load_features(conn) -> pd.DataFrame:
    rows = conn.execute("SELECT * FROM ml.campaign_features_daily ORDER BY campaign_id, date").fetchall()
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    for c in NUMERIC_FEATURES + [TARGET]:
        df[c] = pd.to_numeric(df[c]).astype(float)
    return df.drop(columns=["built_at"])


def build_and_store(conn, verify: bool = True) -> dict:
    """Passo `build_features` dos workflows: le analytics, constroi, VERIFICA leakage e guarda em ml."""
    source = load_source(conn)
    check_no_gaps(source)
    feats = build_features(source)
    report = check_no_leakage(source, feats) if verify else {"status": "skipped"}
    n = write_features(conn, feats)
    return {"rows": n, "leakage": report["status"], "last_date": feats["date"].max()}


def latest_feature_rows(conn, day) -> pd.DataFrame:
    """Features completas do dia D (para inferencia). Campanhas sem historico suficiente ficam de fora."""
    df = load_features(conn)
    d = df[df["date"] == day].dropna(subset=NUMERIC_FEATURES)
    return d.reset_index(drop=True)
