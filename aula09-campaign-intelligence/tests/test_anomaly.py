import numpy as np
import pandas as pd
import pytest

from data import generate_dataset as gd
from models import anomaly as am


@pytest.fixture(scope="module")
def fitted(source_df):
    frame = am.anomaly_frame(source_df)
    bundle = am.train_anomaly(frame)
    return frame, bundle, am.score(bundle, frame)


def test_injected_anomalies_get_high_scores(fitted):
    _, bundle, scored = fitted
    camps = gd.generate_dataset()[0]
    ids = dict(zip(camps["campaign_name"], camps["campaign_id"]))
    hits = 0
    for name, day, _ in gd.ANOMALY_INJECTIONS:
        if day <= pd.Timestamp("2026-09-30").date():
            continue                                         # as de treino podem "contaminar" o periodo normal
        row = scored[(scored["campaign_id"] == ids[name]) & (scored["date"] == pd.Timestamp(day))].iloc[0]
        day_rank = (scored[scored["date"] == pd.Timestamp(day)]["anomaly_score"] > row["anomaly_score"]).sum()
        assert day_rank < 5                                  # entre os 5 mais estranhos do dia
        hits += bool(row["is_anomaly"])
    assert hits >= 3


def test_an_extreme_row_scores_higher_than_the_same_row_normal(fitted, source_df):
    _, bundle, _ = fitted
    s = source_df.copy()
    m = (s["campaign_id"] == 7) & (pd.to_datetime(s["date"]) == pd.Timestamp("2026-11-18"))
    before = am.score(bundle, am.anomaly_frame(s))
    s.loc[m, "conversions"] = 0
    s.loc[m, "revenue"] = 0.0
    after = am.score(bundle, am.anomaly_frame(s))
    pick = lambda d: d[(d["campaign_id"] == 7) & (d["date"] == pd.Timestamp("2026-11-18"))]["anomaly_score"].iloc[0]
    assert pick(after) > pick(before) + 0.05


def test_normal_period_has_few_flags(fitted):
    _, bundle, scored = fitted
    train = scored[scored["date"] <= pd.Timestamp("2026-09-30")]
    assert train["is_anomaly"].mean() < 0.03


def test_features_are_relative_to_own_past(fitted, source_df):
    """A referencia de cada campanha e a mediana dos 28 dias ANTERIORES (hoje nao entra): muda o futuro, nada muda."""
    frame, _, _ = fitted
    s = source_df.copy()
    s.loc[pd.to_datetime(s["date"]) > pd.Timestamp("2026-10-20"), "cost"] *= 5
    f2 = am.anomaly_frame(s)
    a = frame[frame["date"] <= pd.Timestamp("2026-10-20")][am.ANOMALY_FEATURES].to_numpy()
    b = f2[f2["date"] <= pd.Timestamp("2026-10-20")][am.ANOMALY_FEATURES].to_numpy()
    assert np.allclose(a, b, equal_nan=True)
