import numpy as np
import pandas as pd
import pytest

from features import build_features as bf


def _row(feats, name_id, day):
    f = feats[(feats["campaign_id"] == name_id) & (pd.to_datetime(feats["date"]) == pd.Timestamp(day))]
    return f.iloc[0]


def test_rolling_windows_never_use_future(source_df, feats_df):
    """Muda TODOS os dados depois de um dia de corte: as features ate esse dia nao podem mexer."""
    cut = pd.Timestamp("2026-10-15")
    s = source_df.copy()
    s["date"] = pd.to_datetime(s["date"])
    later = s["date"] > cut
    s.loc[later, ["cost", "revenue", "clicks", "conversions", "impressions"]] *= 7
    changed = bf.build_features(s)
    a, b = feats_df.copy(), changed.copy()
    for d in (a, b):
        d["date"] = pd.to_datetime(d["date"])
    a, b = a[a["date"] <= cut], b[b["date"] <= cut]
    cols = bf.NUMERIC_FEATURES
    assert np.allclose(a[cols].to_numpy(float), b[cols].to_numpy(float), equal_nan=True)


def test_target_uses_next_day(source_df, feats_df):
    cid, day = 13, pd.Timestamp("2026-11-10")
    nxt = source_df[(source_df["campaign_id"] == cid) & (pd.to_datetime(source_df["date"]) == day + pd.Timedelta(days=1))].iloc[0]
    expected = float(nxt["revenue"] / nxt["cost"] < 1.0)
    assert _row(feats_df, cid, day)[bf.TARGET] == expected


def test_target_is_not_todays_roas(source_df, feats_df):
    """Se o target usasse ROAS(D) em vez de ROAS(D+1), coincidiria sempre com roas_1d < 1. Nao pode."""
    f = feats_df.dropna(subset=[bf.TARGET, "roas_1d"])
    same = ((f["roas_1d"] < 1).astype(float) == f[bf.TARGET]).mean()
    assert same < 0.95


def test_last_day_has_null_target(feats_df):
    last = feats_df.groupby("campaign_id")["date"].transform("max") == feats_df["date"]
    assert feats_df.loc[last, bf.TARGET].isna().all()


def test_campaign_groups_never_mix(source_df, feats_df):
    """Apagar outra campanha nao altera as features da campanha 1."""
    reduced = bf.build_features(source_df[source_df["campaign_id"] != 2])
    a = feats_df[feats_df["campaign_id"] == 1].reset_index(drop=True)
    b = reduced[reduced["campaign_id"] == 1].reset_index(drop=True)
    assert np.allclose(a[bf.NUMERIC_FEATURES].to_numpy(float), b[bf.NUMERIC_FEATURES].to_numpy(float), equal_nan=True)


def test_first_days_have_null_windows(feats_df):
    c1 = feats_df[feats_df["campaign_id"] == 1].sort_values("date")
    assert c1["roas_7d"].iloc[:6].isna().all() and c1["roas_7d"].iloc[6:].notna().all()


def test_ratios_are_ratio_of_sums(source_df, feats_df):
    cid, day = 1, pd.Timestamp("2026-09-10")
    w = source_df[(source_df["campaign_id"] == cid) & (pd.to_datetime(source_df["date"]).between(day - pd.Timedelta(days=6), day))]
    assert _row(feats_df, cid, day)["cpc_7d"] == pytest.approx(w["cost"].sum() / w["clicks"].sum())


def test_leakage_check_passes_on_clean_features(source_df, feats_df):
    assert bf.check_no_leakage(source_df, feats_df)["status"] == "no leakage detected"


def test_leakage_check_catches_future_information(source_df, feats_df):
    """Uma feature 'roas_7d' calculada com janela centrada (usa o futuro) tem de ser apanhada."""
    leaky = feats_df.copy()
    leaky["date"] = pd.to_datetime(leaky["date"])
    leaky = leaky.sort_values(["campaign_id", "date"])
    leaky["roas_7d"] = leaky.groupby("campaign_id")["roas_1d"].transform(lambda s: s.rolling(7, center=True, min_periods=7).mean())
    leaky["date"] = leaky["date"].dt.date
    with pytest.raises(bf.LeakageError):
        bf.check_no_leakage(source_df, leaky)


def test_leakage_check_catches_wrong_target(source_df, feats_df):
    bad = feats_df.copy()
    bad[bf.TARGET] = (bad["roas_1d"] < 1).astype(float).where(bad[bf.TARGET].notna())     # ROAS(D) em vez de ROAS(D+1)
    with pytest.raises(bf.LeakageError):
        bf.check_no_leakage(source_df, bad)


def test_gaps_are_detected(source_df):
    holes = source_df[~((source_df["campaign_id"] == 1) & (pd.to_datetime(source_df["date"]) == pd.Timestamp("2026-08-01")))]
    with pytest.raises(ValueError):
        bf.check_no_gaps(holes)
