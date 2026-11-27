import numpy as np
import pandas as pd
import pytest

from inference import predict_forecast as pf
from models import train_forecast as tf


@pytest.fixture(scope="module")
def daily(source_df):
    return tf.daily_frame(source_df)


@pytest.fixture(scope="module")
def trained(daily):
    return tf.train_forecast(daily)


def test_seasonal_naive_baseline_is_same_weekday_last_week(daily):
    f = tf.supervised_frame(daily)
    r = f.iloc[60]
    assert r["y_naive"] == daily.loc[r["target_date"] - pd.Timedelta(days=7), "revenue"]


def test_ridge_is_evaluated_against_baseline(trained):
    for split in ("validation", "test"):
        m = trained["metrics"][split]
        assert set(m["ridge"]) >= {"mae", "mape"} and set(m["baseline"]) >= {"mae", "mape"}
    assert trained["metrics"]["test"]["ridge"]["mae"] < trained["metrics"]["test"]["baseline"]["mae"]    # tem de bater o baseline


def test_forecast_features_use_only_the_past(daily):
    """Alterar a receita do proprio dia previsto nao muda a sua feature/previsao."""
    model = tf.train_forecast(daily)["pipeline"]
    T = pd.Timestamp("2026-11-10")
    p1 = tf.predict_one_step(model, daily, T)
    d2 = daily.copy()
    d2.loc[T, "revenue"] *= 10
    assert tf.predict_one_step(model, d2, T) == pytest.approx(p1)


def test_prediction_intervals_are_generated(trained, daily):
    lo, hi = trained["residual_quantiles"]
    assert lo < 0 < hi
    rows = pf.forecast_rows({"pipeline": trained["pipeline"], "residual_quantiles": trained["residual_quantiles"]}, daily,
                            pd.Timestamp("2026-11-20").date(), {pd.Timestamp("2026-11-01").date(): 545000.0}, 1)
    fut = [r for r in rows if r["target_date"] > pd.Timestamp("2026-11-20").date()]
    assert [r["target_date"].day for r in fut] == list(range(21, 31))                      # resto do mes
    assert all(r["lower_bound"] < r["prediction"] < r["upper_bound"] for r in fut)
    w = [r["upper_bound"] - r["lower_bound"] for r in fut]
    assert w[-1] > w[0]                                                                    # o intervalo alarga com o horizonte
    assert all(r["business_target"] == pytest.approx(545000 / 30) for r in fut)


def test_interval_coverage_is_reported(trained):
    assert 0.5 <= trained["metrics"]["test"]["interval_coverage"] <= 1.0


def test_month_end_rolls_over_on_last_day():
    from datetime import date
    assert pf.month_end(date(2026, 11, 20)) == date(2026, 11, 30) and pf.month_end(date(2026, 11, 30)) == date(2026, 12, 31)
