import numpy as np
import pytest

from features import build_features as bf
from models import train_risk as tr


@pytest.fixture(scope="module")
def splits(feats_df):
    return bf.temporal_split(feats_df)


def test_baseline_rule_works(splits):
    d = splits["test"]
    pred = tr.baseline_predict(d)
    assert set(np.unique(pred)) <= {0, 1}
    assert np.array_equal(pred, (d["cr_vs_7d"] < 0.70).astype(int))
    m = tr.evaluate_baseline(d)
    assert 0 <= m["precision"] <= 1 and 0 <= m["recall"] <= 1 and m["confusion_matrix"]["tp"] + m["confusion_matrix"]["fn"] == int(d[bf.TARGET].sum())


@pytest.mark.parametrize("name", ["logistic", "boosting"])
def test_model_produces_probabilities(splits, name):
    cand = tr.train_candidate(name, splits)
    p = tr.predict_proba(cand["pipeline"], splits["test"])
    assert p.shape == (len(splits["test"]),) and ((p >= 0) & (p <= 1)).all() and p.std() > 0.01
    for k in ("accuracy", "precision", "recall", "f1", "roc_auc"):
        assert k in cand["metrics"]["test"]


def test_logistic_beats_baseline_on_test(splits):
    cand = tr.train_candidate("logistic", splits)
    assert cand["metrics"]["test"]["roc_auc"] > tr.evaluate_baseline(splits["test"])["roc_auc"] + 0.1


def test_preprocessing_is_fitted_on_train_only(splits):
    """O StandardScaler vive dentro do Pipeline: as medias sao as do TRAIN, nao as de todo o dataset."""
    pipe = tr.make_logistic().fit(splits["train"][bf.FEATURE_COLUMNS], splits["train"][bf.TARGET])
    scaler = pipe.named_steps["prep"].named_transformers_["num"]
    assert np.allclose(scaler.mean_, splits["train"][bf.NUMERIC_FEATURES].mean().to_numpy())
    assert not np.allclose(scaler.mean_, splits["test"][bf.NUMERIC_FEATURES].mean().to_numpy())


def test_selection_ignores_accuracy_and_test():
    def cand(name, auc, rec, acc):
        return {"name": name, "metrics": {"validation": {"roc_auc": auc, "recall": rec, "accuracy": acc}, "test": {"roc_auc": 0.1}}}
    best = tr.select_candidate([cand("a", 0.80, 0.4, 0.99), cand("b", 0.85, 0.5, 0.70)])
    assert best["name"] == "b"           # maior ROC-AUC na validation, apesar de accuracy menor


def test_metrics_are_persisted(pipeline_db, conn):
    m = conn.execute("SELECT metrics, status, is_active FROM ml.models WHERE model_name = 'campaign_risk' AND is_active").fetchone()
    assert m["metrics"]["test"]["roc_auc"] > 0.75 and "baseline" in m["metrics"] and m["metrics"]["global_importance"]
    run = conn.execute("SELECT * FROM ml.model_runs WHERE run_id = %s", (m["metrics"]["run_id"],)).fetchone()
    assert run["status"] == "PASS" and run["metrics"]["test"]["recall"] > 0 and run["train_end"] < run["validation_start"] < run["test_start"]
