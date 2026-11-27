"""Metricas de forecast: MAE (erro medio em EUR) e MAPE (erro medio em %)."""

from __future__ import annotations

import numpy as np


def mae(actual, predicted) -> float:
    a, p = np.asarray(actual, float), np.asarray(predicted, float)
    return float(np.mean(np.abs(a - p)))


def mape(actual, predicted) -> float:
    """Em percentagem. Ignora dias com valor real 0 (MAPE nao esta definido ai)."""
    a, p = np.asarray(actual, float), np.asarray(predicted, float)
    m = a != 0
    return float(np.mean(np.abs((a[m] - p[m]) / a[m])) * 100) if m.any() else float("nan")


def forecast_metrics(actual, predicted) -> dict:
    return {"mae": mae(actual, predicted), "mape": mape(actual, predicted), "n": int(len(actual))}


def interval_coverage(actual, lower, upper) -> float:
    """Fracao de dias em que o real caiu dentro do intervalo previsto."""
    a, lo, hi = (np.asarray(x, float) for x in (actual, lower, upper))
    return float(np.mean((a >= lo) & (a <= hi)))
