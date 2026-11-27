"""Forecast de receita: persiste em ml.forecasts (a) um backtest a 1 passo dos ultimos dias e (b) o resto do mes."""

from __future__ import annotations

import calendar
from datetime import date, timedelta

import numpy as np
import pandas as pd

from common import config
from models import train_forecast as tf


def month_end(day: date) -> date:
    """Ultimo dia do mes de `day`; se `day` ja e o ultimo, o do mes seguinte."""
    last = date(day.year, day.month, calendar.monthrange(day.year, day.month)[1])
    return last if last > day else month_end(last + timedelta(days=1))


def _target_lookup(conn) -> dict:
    rows = conn.execute("SELECT month, target FROM ml.business_targets WHERE metric = 'revenue'").fetchall()
    return {r["month"]: float(r["target"]) for r in rows}


def _daily_pace(targets: dict, day: date) -> float | None:
    t = targets.get(date(day.year, day.month, 1))
    return None if t is None else t / calendar.monthrange(day.year, day.month)[1]


def forecast_rows(bundle: dict, daily: pd.DataFrame, as_of: date, targets: dict, version: int) -> list[dict]:
    """Funcao pura: bundle + serie diaria -> linhas para ml.forecasts."""
    cfg = config.model_config()["forecast"]
    model, (q_lo, q_hi) = bundle["pipeline"], bundle["residual_quantiles"]
    last = pd.Timestamp(as_of)
    rows = []

    def add(fdate: date, tdate: date, pred: float, h: int) -> None:
        s = np.sqrt(h)                                   # o erro cresce com o horizonte (heuristica pedagogica)
        rows.append({"forecast_date": fdate, "target_date": tdate, "metric": cfg["metric"], "model_version": version,
                     "prediction": pred, "lower_bound": max(pred + q_lo * s, 0.0), "upper_bound": pred + q_hi * s,
                     "business_target": _daily_pace(targets, tdate)})

    for T in pd.date_range(last - pd.Timedelta(days=cfg["backtest_days"] - 1), last):       # backtest a 1 passo
        p = tf.predict_one_step(model, daily, T)
        if p is not None:
            add((T - pd.Timedelta(days=1)).date(), T.date(), p, 1)
    fut = tf.predict_recursive(model, daily, last, pd.Timestamp(month_end(as_of)))          # resto do mes
    for r in fut.itertuples():
        add(as_of, r.target_date.date(), r.prediction, r.horizon)
    return rows


def persist_forecasts(conn, rows: list[dict]) -> int:
    for r in rows:
        conn.execute(
            "INSERT INTO ml.forecasts (forecast_date, target_date, metric, model_version, prediction, lower_bound, upper_bound, business_target) "
            "VALUES (%(forecast_date)s, %(target_date)s, %(metric)s, %(model_version)s, %(prediction)s, %(lower_bound)s, %(upper_bound)s, %(business_target)s) "
            "ON CONFLICT (forecast_date, target_date, metric, model_version) DO UPDATE SET prediction = EXCLUDED.prediction, "
            "lower_bound = EXCLUDED.lower_bound, upper_bound = EXCLUDED.upper_bound, business_target = EXCLUDED.business_target, created_at = now()",
            r)
    conn.commit()
    return len(rows)
