import numpy as np
import pandas as pd
import pytest

from features import build_features as bf
from inference.budget_allocation import DISCLAIMER, propose_budget_allocation
from models import explain
from models import train_risk as tr
from monitoring import drift


# ------------------------------------------------------------------ monitoring
def test_psi_is_zero_for_same_distribution_and_large_for_shift():
    rng = np.random.default_rng(0)
    ref = rng.beta(2, 8, 2000)
    assert drift.psi(ref, rng.beta(2, 8, 500)) < 0.10
    assert drift.psi(ref, rng.beta(8, 2, 500)) > 0.25


def test_prediction_drift_status():
    rng = np.random.default_rng(1)
    ref = rng.beta(2, 8, 2000)
    assert drift.prediction_drift(ref, rng.beta(2, 8, 300))[0]["status"] == "OK"
    assert drift.prediction_drift(ref, rng.beta(8, 2, 300))[0]["status"] == "ALERT"
    assert drift.prediction_drift(ref, np.array([0.1] * 5)) == []                 # amostra pequena: nao conclui


def test_data_drift_detects_a_shifted_feature(feats_df):
    s = bf.temporal_split(feats_df)
    ref = tr.reference_stats(s["train"])
    recent = feats_df.copy()
    recent["date"] = pd.to_datetime(recent["date"]).dt.date
    day = pd.Timestamp("2026-11-19").date()
    clean = {r["subject"]: r for r in drift.data_drift(recent, ref, day)}
    assert "campaign_age_days" not in clean                                          # calendario, nao drift
    shifted = recent.copy()
    shifted.loc[shifted["date"] > day - pd.Timedelta(days=7), "cpc_7d"] *= 3
    out = {r["subject"]: r for r in drift.data_drift(shifted, ref, day)}
    assert out["cpc_7d"]["status"] == "ALERT" and out["cpc_7d"]["value"] > clean["cpc_7d"]["value"]


def test_performance_drift_needs_labels(feats_df):
    f = feats_df.copy()
    f["date"] = pd.to_datetime(f["date"]).dt.date
    day = pd.Timestamp("2026-11-19").date()
    preds = f[f["date"] > day - pd.Timedelta(days=14)][["campaign_id", "date"]].rename(columns={"date": "prediction_date"})
    lab = f.set_index(["campaign_id", "date"])[bf.TARGET]
    good = preds.assign(risk_probability=[0.9 if lab.get((c, d)) == 1 else 0.1 for c, d in zip(preds["campaign_id"], preds["prediction_date"])])
    assert drift.performance_drift(good, f, day)[0]["status"] == "OK"
    bad = good.assign(risk_probability=1 - good["risk_probability"])
    assert drift.performance_drift(bad, f, day)[0]["status"] == "ALERT"
    assert drift.performance_drift(good.head(5), f, day)[0]["status"] == "WARN"


# ------------------------------------------------------------------ explainability
@pytest.fixture(scope="module")
def logistic(feats_df):
    s = bf.temporal_split(feats_df)
    return tr.train_candidate("logistic", s)["pipeline"], s


def test_local_contributions_sum_to_the_logit(logistic):
    """Para a Logistic Regression a explicacao local e EXATA: contribuicoes + intercepto = logit da previsao."""
    pipe, s = logistic
    X = s["test"].head(20)
    contrib = explain._linear_contributions(pipe, X)
    clf = pipe.named_steps["clf"]
    logit = contrib.sum(axis=1) + clf.intercept_[0]
    p = tr.predict_proba(pipe, X)
    assert np.allclose(1 / (1 + np.exp(-logit)), p)


def test_local_drivers_are_sorted_and_top_k(logistic):
    pipe, s = logistic
    drv = explain.local_drivers(pipe, s["test"].head(5)[bf.FEATURE_COLUMNS], s["train"], top_k=4)
    assert len(drv) == 5 and all(len(d) == 4 for d in drv)
    assert all(abs(d[i]["contribution"]) >= abs(d[i + 1]["contribution"]) for d in drv for i in range(3))


def test_occlusion_drivers_work_for_tree_models(feats_df):
    s = bf.temporal_split(feats_df)
    pipe = tr.train_candidate("boosting", s)["pipeline"]
    drv = explain.local_drivers(pipe, s["test"].head(3)[bf.FEATURE_COLUMNS], s["train"], top_k=3)
    assert len(drv) == 3 and all(len(d) == 3 for d in drv)


def test_global_importance_is_sorted_and_flags_roas(logistic):
    pipe, s = logistic
    imp = explain.global_importance(pipe, s["validation"], n_repeats=2)
    assert [i["importance"] for i in imp] == sorted((i["importance"] for i in imp), reverse=True)
    assert any(i["feature"].startswith(("roas", "cr")) for i in imp[:5])
    assert "causal" in explain.CAUSAL_WARNING


# ------------------------------------------------------------------ optimizacao (exemplo pedagogico)
def _campaigns():
    rng = np.random.default_rng(3)
    return pd.DataFrame({"campaign_id": range(12), "provider": ["erobella", "trafficjunky", "voluum"] * 4,
                         "roas_7d": rng.uniform(0.6, 2.5, 12), "risk_probability": rng.uniform(0, 0.9, 12)})


def test_budget_proposal_respects_constraints():
    out = propose_budget_allocation(_campaigns(), total_budget=10000, min_share=0.02, max_share=0.20, max_provider_share=0.40)
    assert out["proposed_budget"].sum() == pytest.approx(10000, rel=1e-3)
    assert out["proposed_budget"].between(200 - 0.01, 2000 + 0.01).all()
    assert out.groupby("provider")["proposed_budget"].sum().max() <= 4000 + 1
    assert out.attrs["disclaimer"] == DISCLAIMER == "PEDAGOGICAL EXAMPLE - NOT AUTOMATIC ACTION"


def test_budget_favours_better_risk_adjusted_roas():
    out = propose_budget_allocation(_campaigns(), 10000).set_index("campaign_id")
    top, bottom = out["expected_roas"].idxmax(), out["expected_roas"].idxmin()
    assert out.loc[top, "proposed_budget"] >= out.loc[bottom, "proposed_budget"]


def test_impossible_constraints_are_rejected():
    with pytest.raises(ValueError):
        propose_budget_allocation(_campaigns(), 10000, min_share=0.2, max_share=0.3)
