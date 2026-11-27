import pandas as pd

from common import config
from features import build_features as bf


def test_temporal_order_train_before_validation_before_test(feats_df):
    s = bf.temporal_split(feats_df)
    assert s["train"]["target_date"].max() < s["validation"]["target_date"].min()
    assert s["validation"]["target_date"].max() < s["test"]["target_date"].min()


def test_split_boundaries_follow_config(feats_df):
    cfg = config.model_config()["splits"]
    s = bf.temporal_split(feats_df)
    assert s["train"]["target_date"].max() <= pd.Timestamp(cfg["train_end"])
    assert s["validation"]["target_date"].max() <= pd.Timestamp(cfg["validation_end"])
    assert s["test"]["target_date"].min() > pd.Timestamp(cfg["validation_end"])


def test_only_labelled_complete_rows_enter(feats_df):
    s = bf.temporal_split(feats_df)
    for d in s.values():
        assert d[bf.TARGET].notna().all() and d[bf.NUMERIC_FEATURES].notna().all().all()
    assert pd.Timestamp("2026-11-21") not in set(s["test"]["target_date"])          # o ultimo dia (sem target) nao entra


def test_split_is_not_random(feats_df):
    """Todas as linhas de treino sao mais antigas que qualquer linha de teste: nada de baralhar no tempo."""
    s = bf.temporal_split(feats_df)
    assert pd.to_datetime(s["train"]["date"]).max() < pd.to_datetime(s["test"]["date"]).min()


def test_split_sizes_are_reasonable(feats_df):
    s = bf.temporal_split(feats_df)
    assert len(s["train"]) > len(s["validation"]) > 0 and len(s["test"]) > 300
