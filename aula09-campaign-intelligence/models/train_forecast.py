"""Modelo 2 - Forecast de receita diaria total.

Baseline: seasonal naive -> "amanha = o mesmo dia da semana na semana passada".
Modelo  : Ridge Regression (regressao linear regularizada) sobre lags e medias moveis. Sem Prophet, sem ARIMA.

Para prever o dia T usamos so a serie ate T-1:
    lag_1, lag_7, rolling_mean_7, rolling_mean_28, day_of_week(T),
    gasto medio 7d por provider (ate T-1), campaign_count (ate T-1).

Formulacao SCALE-FREE (licao aprendida): a primeira versao previa a receita em EUR e perdeu para o baseline, porque o nivel
da receita mudou em Nov (campanhas novas) e o Ridge puxava a previsao para o nivel do treino. Agora o Ridge preve
`receita(T) / rolling_mean_7` (um racio perto de 1) a partir de lags relativos, e multiplica-se de volta. Assim o nivel vem
da media recente e o modelo so aprende o padrao semanal e a reversao a media.
Intervalo: previsao + quantis dos residuos da validation (pedagogico: nao e inferencia estatistica sofisticada).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.linear_model import Ridge
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from common import config
from evaluation.forecasting import forecast_metrics, interval_coverage

PROVIDER_COLS = ["spend_erobella", "spend_trafficjunky", "spend_voluum"]
SHARE_COLS = ["share_erobella", "share_trafficjunky", "share_voluum"]
NUM_COLS = ["lag_1_rel", "lag_7_rel", "rolling_mean_28_rel"] + SHARE_COLS + ["campaign_count"]
CAT_COLS = ["day_of_week"]
FEATURES = NUM_COLS + CAT_COLS


def daily_frame(source: pd.DataFrame) -> pd.DataFrame:
    """Uma linha por dia: receita total, gasto por provider (media 7d) e n.o de campanhas ativas."""
    s = source.copy()
    s["date"] = pd.to_datetime(s["date"])
    d = s.groupby("date").agg(revenue=("revenue", "sum"), campaign_count=("campaign_id", "nunique"))
    spend = s.pivot_table(index="date", columns="provider", values="cost", aggfunc="sum").fillna(0.0)
    for p in ("erobella", "trafficjunky", "voluum"):
        d[f"spend_{p}"] = spend.get(p, 0.0)
    return d.asfreq("D").astype(float)


def _row_for(target_day: pd.Timestamp, rev: pd.Series, exog: dict) -> dict | None:
    """Features do dia `target_day` a partir de `rev` (serie ate target_day-1) e dos exogenos conhecidos."""
    hist = rev[rev.index < target_day]
    if len(hist) < 28:
        return None
    last28 = hist.iloc[-28:]
    rm7 = float(hist.iloc[-7:].mean())
    spend_tot = sum(exog[c] for c in PROVIDER_COLS)
    return {
        "lag_1": float(hist.iloc[-1]), "lag_7": float(hist.iloc[-7]),
        "rolling_mean_7": rm7, "rolling_mean_28": float(last28.mean()),
        "lag_1_rel": float(hist.iloc[-1]) / rm7, "lag_7_rel": float(hist.iloc[-7]) / rm7,
        "rolling_mean_28_rel": float(last28.mean()) / rm7,
        **{f"share_{c.split('_', 1)[1]}": exog[c] / spend_tot for c in PROVIDER_COLS},
        "campaign_count": exog["campaign_count"], "day_of_week": int(target_day.weekday()),
    }


def _exog_at(daily: pd.DataFrame, day_before: pd.Timestamp) -> dict:
    sub = daily.loc[:day_before]
    out = {c: float(sub[c].iloc[-7:].mean()) for c in PROVIDER_COLS}
    out["campaign_count"] = float(sub["campaign_count"].iloc[-1])
    return out


def supervised_frame(daily: pd.DataFrame) -> pd.DataFrame:
    """Linhas (target_date, features, y, y_naive) para todos os dias com historico suficiente."""
    rows = []
    for T in daily.index:
        r = _row_for(T, daily["revenue"], _exog_at(daily, T - pd.Timedelta(days=1)) if T > daily.index[0] else {})
        if r is None:
            continue
        r.update({"target_date": T, "y": float(daily.loc[T, "revenue"]), "y_naive": r["lag_7"]})   # seasonal naive == lag_7
        rows.append(r)
    return pd.DataFrame(rows)


def make_ridge(alpha: float | None = None) -> Pipeline:
    a = config.model_config()["forecast"]["ridge_alpha"] if alpha is None else alpha
    prep = ColumnTransformer([("num", StandardScaler(), NUM_COLS),
                              ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), CAT_COLS)])
    return Pipeline([("prep", prep), ("reg", Ridge(alpha=a))])


def split_frame(frame: pd.DataFrame, cfg: dict | None = None) -> dict[str, pd.DataFrame]:
    cfg = cfg or config.model_config()["splits"]
    t = frame["target_date"]
    return {"train": frame[t <= pd.Timestamp(cfg["train_end"])],
            "validation": frame[(t > pd.Timestamp(cfg["train_end"])) & (t <= pd.Timestamp(cfg["validation_end"]))],
            "test": frame[t > pd.Timestamp(cfg["validation_end"])]}


def train_forecast(daily: pd.DataFrame) -> dict:
    """Treina o Ridge no train, avalia (Ridge vs seasonal naive) em validation e test, calcula o intervalo."""
    cfg = config.model_config()["forecast"]
    splits = split_frame(supervised_frame(daily))
    tr = splits["train"]
    model = make_ridge()
    model.fit(tr[FEATURES], tr["y"] / tr["rolling_mean_7"])          # aprende o RACIO, nao os EUR
    metrics = {}
    for name in ("validation", "test"):
        d = splits[name]
        pred = predict_level(model, d)
        metrics[name] = {"ridge": forecast_metrics(d["y"], pred), "baseline": forecast_metrics(d["y"], d["y_naive"])}
    val = splits["validation"]
    resid = val["y"].to_numpy() - predict_level(model, val)
    q_lo, q_hi = (float(np.quantile(resid, q)) for q in cfg["interval_quantiles"])
    te = splits["test"]
    te_pred = predict_level(model, te)
    metrics["test"]["interval_coverage"] = interval_coverage(te["y"], te_pred + q_lo, te_pred + q_hi)
    return {"pipeline": model, "metrics": metrics, "residual_quantiles": [q_lo, q_hi],
            "bounds": {k: (v["target_date"].min().date(), v["target_date"].max().date()) for k, v in splits.items() if len(v)}}


def predict_level(model: Pipeline, rows: pd.DataFrame) -> np.ndarray:
    """racio previsto x media dos ultimos 7 dias = receita prevista em EUR."""
    return model.predict(rows[FEATURES]) * rows["rolling_mean_7"].to_numpy(float)


def predict_one_step(model: Pipeline, daily: pd.DataFrame, target_day: pd.Timestamp) -> float | None:
    r = _row_for(target_day, daily["revenue"], _exog_at(daily, target_day - pd.Timedelta(days=1)))
    return None if r is None else float(predict_level(model, pd.DataFrame([r]))[0])


def predict_recursive(model: Pipeline, daily: pd.DataFrame, last_day: pd.Timestamp, end_day: pd.Timestamp) -> pd.DataFrame:
    """Previsao multi-passo: cada dia previsto entra como lag do seguinte. Exogenos mantidos no ultimo valor real."""
    rev = daily.loc[:last_day, "revenue"].copy()
    exog = _exog_at(daily, last_day)
    out = []
    for T in pd.date_range(last_day + pd.Timedelta(days=1), end_day):
        r = _row_for(T, rev, exog)
        p = float(predict_level(model, pd.DataFrame([r]))[0])
        rev.loc[T] = p
        out.append({"target_date": T, "prediction": p, "horizon": len(out) + 1})
    return pd.DataFrame(out)
