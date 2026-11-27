"""Workflow SEMANAL de treino. Cada funcao e um passo da DAG `weekly_model_training` (e do fallback sem Airflow).

    python -m workflows.train                 # corre o fluxo todo, sem Airflow
    python -m workflows.train --run-id demo1

Airflow orchestrates; it does not contain ML logic. A DAG so chama estas funcoes, que por sua vez chamam
features/, models/, evaluation/ e quality/. O estado entre passos (cada task Airflow e um processo diferente) vive em
artifacts/runs/<run_id>/ e na base de dados, nunca no XCom.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime

import joblib

from common import config, db
from evaluation import model_gate
from features import build_features as bf
from models import anomaly as am
from models import clustering as cl
from models import explain, registry
from models import train_forecast as tf
from models import train_risk as tr
from quality import data_quality_gate as dq

RISK = config.model_config()["risk"]["model_name"]
FORECAST = config.model_config()["forecast"]["model_name"]
ANOMALY = config.model_config()["anomaly"]["model_name"]


def new_run_id(prefix: str = "train") -> str:
    return f"{prefix}-{datetime.now():%Y%m%dT%H%M%S}"


def run_dir(run_id: str):
    d = config.artifact_dir() / "runs" / run_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def _save_json(run_id: str, name: str, obj) -> None:
    (run_dir(run_id) / f"{name}.json").write_text(json.dumps(obj, indent=2, default=str), encoding="utf-8")


def _load_json(run_id: str, name: str):
    return json.loads((run_dir(run_id) / f"{name}.json").read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- 1. data quality
def check_data_quality(run_id: str) -> dict:
    """"Bad data should not produce a new model." FAIL -> o run fica BLOCKED e nada mais corre."""
    with db.connect() as conn:
        result = dq.run_data_quality_gate(conn)
        if result.blocked:
            registry.start_run(conn, run_id, RISK)
            failed = [{"check": c.name, "message": c.message} for c in result.checks if c.status == "FAIL"]
            registry.finish_run(conn, run_id, "BLOCKED", details={"data_quality_gate": result.gate_run_id, "failed_checks": failed})
            raise dq.DataQualityGateFailed(result)
        return {"gate": result.status, "gate_run_id": result.gate_run_id,
                "warnings": [c.name for c in result.checks if c.status == "WARN"]}


# --------------------------------------------------------------------------- 2. dataset
def build_training_dataset(run_id: str) -> dict:
    with db.connect() as conn:
        info = bf.build_and_store(conn)                       # inclui a verificacao anti-leakage
        splits = bf.temporal_split(bf.load_features(conn))
        bounds = bf.split_bounds(splits)
        registry.start_run(conn, run_id, RISK, bounds)
    _save_json(run_id, "bounds", bounds)
    return {"features": info, "split_rows": {k: len(v) for k, v in splits.items()}, "bounds": bounds}


def _splits() -> dict:
    with db.connect() as conn:
        return bf.temporal_split(bf.load_features(conn))


# --------------------------------------------------------------------------- 3. treino: baseline vs logistic vs boosting
def train_baseline(run_id: str) -> dict:
    s = _splits()
    out = {"validation": tr.evaluate_baseline(s["validation"]), "test": tr.evaluate_baseline(s["test"])}
    _save_json(run_id, "baseline", out)
    return out


def _train_candidate(run_id: str, name: str) -> dict:
    cand = tr.train_candidate(name, _splits())
    joblib.dump(cand, run_dir(run_id) / f"{name}.joblib")
    return cand["metrics"]


def train_logistic(run_id: str) -> dict:
    return _train_candidate(run_id, "logistic")


def train_boosting(run_id: str) -> dict:
    return _train_candidate(run_id, "boosting")


# --------------------------------------------------------------------------- 4. avaliar, escolher, gate
def evaluate_models(run_id: str) -> list[dict]:
    """Tabela comparativa (baseline vs candidatos) em validation e test."""
    base = _load_json(run_id, "baseline")
    rows = [{"model": "baseline", **{f"{k}": base[k] for k in ("validation", "test")}}]
    for name in tr.MODEL_NAMES:
        rows.append({"model": name, **joblib.load(run_dir(run_id) / f"{name}.joblib")["metrics"]})
    _save_json(run_id, "evaluation", rows)
    return rows


def select_candidate(run_id: str) -> str:
    """Escolhe pelo ROC-AUC da validation (nunca por accuracy, nunca pelo test)."""
    cands = [joblib.load(run_dir(run_id) / f"{n}.joblib") for n in tr.MODEL_NAMES]
    best = tr.select_candidate(cands)["name"]
    _save_json(run_id, "selection", {"selected": best})
    return best


def model_quality_gate(run_id: str) -> str:
    """Devolve "PASS" ou "FAIL". Decide sobre o TEST: dados que a escolha do candidato nunca viu."""
    selected = _load_json(run_id, "selection")["selected"]
    cand = joblib.load(run_dir(run_id) / f"{selected}.joblib")
    decision = model_gate.risk_model_gate(cand["metrics"]["test"], _load_json(run_id, "baseline")["test"])
    _save_json(run_id, "gate", decision.to_dict())
    return decision.status


# --------------------------------------------------------------------------- 5. registar (+ ativar se PASS)
def _finalize(run_id: str, passed: bool) -> dict:
    selected = _load_json(run_id, "selection")["selected"]
    cand = joblib.load(run_dir(run_id) / f"{selected}.joblib")
    decision_dict, baseline, bounds = _load_json(run_id, "gate"), _load_json(run_id, "baseline"), _load_json(run_id, "bounds")
    with db.connect() as conn:
        s = bf.temporal_split(bf.load_features(conn))
        cfg = config.model_config()["risk"]
        imp = explain.global_importance(cand["pipeline"], s["validation"], cfg["explain"]["permutation_repeats"])
        metrics = {"algorithm": selected, "validation": cand["metrics"]["validation"], "test": cand["metrics"]["test"],
                   "baseline": baseline, "gate": decision_dict, "global_importance": imp[:12], "run_id": run_id,
                   "note": "important to model != causal effect"}
        sample = s["train"].sample(n=min(300, len(s["train"])), random_state=42)[bf.FEATURE_COLUMNS].reset_index(drop=True)
        bundle = {"pipeline": cand["pipeline"], "algorithm": selected, "reference_stats": cand["reference_stats"],
                  "reference_scores": cand["reference_scores"], "reference_sample": sample, "feature_columns": bf.FEATURE_COLUMNS}
        version = registry.register(conn, RISK, bundle, metrics, bounds["train_start"], bounds["train_end"])
        decision = model_gate.GateDecision(decision_dict["passed"], decision_dict["checks"], decision_dict["reason"])
        action = model_gate.apply_gate(conn, decision, RISK, version)        # PASS -> activated ; FAIL -> kept_previous
        active = registry.get_active(conn, RISK)
        registry.finish_run(conn, run_id, "PASS" if passed else "FAIL", metrics,
                            artifact_path=registry.artifact_filename(RISK, version),
                            details={"candidate_version": version, "action": action, "active_version": active["version"] if active else None})
    return {"candidate_version": version, "action": action, "active_version": active["version"] if active else None}


def register_and_activate(run_id: str) -> dict:
    return _finalize(run_id, True)


def keep_old_model(run_id: str) -> dict:
    """Gate FAIL: o candidato fica registado como 'rejected' (auditavel) e o modelo ativo anterior continua."""
    return _finalize(run_id, False)


# --------------------------------------------------------------------------- 6. outros modelos (forecast, anomalias, segmentos)
def train_forecast_model(run_id: str) -> dict:
    with db.connect() as conn:
        daily = tf.daily_frame(bf.load_source(conn))
        res = tf.train_forecast(daily)
        rid = f"{run_id}-forecast"
        b = res["bounds"]
        registry.start_run(conn, rid, FORECAST, {f"{k}_{e}": b[k][i] for k in b for i, e in enumerate(("start", "end"))})
        decision = model_gate.forecast_model_gate(res["metrics"]["test"]["ridge"], res["metrics"]["test"]["baseline"])
        metrics = {**res["metrics"], "gate": decision.to_dict(), "interval_quantiles": res["residual_quantiles"]}
        bundle = {"pipeline": res["pipeline"], "residual_quantiles": res["residual_quantiles"]}
        version = registry.register(conn, FORECAST, bundle, metrics, b["train"][0], b["train"][1])
        action = model_gate.apply_gate(conn, decision, FORECAST, version)
        registry.finish_run(conn, rid, decision.status, metrics, registry.artifact_filename(FORECAST, version), {"action": action, "version": version})
    return {"version": version, "action": action, "gate": decision.status, "metrics": res["metrics"]}


def train_anomaly_model(run_id: str) -> dict:
    with db.connect() as conn:
        frame = am.anomaly_frame(bf.load_source(conn))
        res = am.train_anomaly(frame)
        rid = f"{run_id}-anomaly"
        registry.start_run(conn, rid, ANOMALY, {"train_start": res["train_start"], "train_end": res["train_end"]})
        ok = res["n_train"] >= 500                                   # gate minima: ha dados "normais" suficientes?
        decision = model_gate.GateDecision(ok, [{"name": "n_train", "observed": res["n_train"], "required": ">= 500", "passed": ok}], "" if ok else "poucos dados")
        metrics = {"n_train": res["n_train"], "score_threshold": res["threshold"], "gate": decision.to_dict()}
        bundle = {"model": res["model"], "threshold": res["threshold"]}
        version = registry.register(conn, ANOMALY, bundle, metrics, res["train_start"], res["train_end"])
        action = model_gate.apply_gate(conn, decision, ANOMALY, version)
        registry.finish_run(conn, rid, decision.status, metrics, registry.artifact_filename(ANOMALY, version), {"action": action, "version": version})
    return {"version": version, "action": action, **metrics}


def build_segments_snapshot() -> dict:
    from inference.segments import persist_segments

    with db.connect() as conn:
        seg = cl.build_segments(bf.load_source(conn), config.as_of_date())
        n = persist_segments(conn, seg, config.as_of_date())
    return {"campaigns": n, "clusters": seg["cluster_label"].value_counts().to_dict()}


# --------------------------------------------------------------------------- fallback sem Airflow
def run_all(run_id: str | None = None, verbose: bool = True) -> dict:
    """Mesma ordem da DAG weekly_model_training. Devolve um resumo (status: ACTIVATED | KEPT_PREVIOUS | BLOCKED)."""
    run_id = run_id or new_run_id()
    say = print if verbose else (lambda *a, **k: None)
    say(f"== weekly_model_training  run_id={run_id}")
    try:
        say("[1] check_data_quality   ", check_data_quality(run_id))
    except dq.DataQualityGateFailed as e:
        say("   BLOCKED:", e)
        return {"run_id": run_id, "status": "BLOCKED", "reason": str(e), "failed": [c.name for c in e.result.checks if c.status == "FAIL"]}
    say("[2] build_training_dataset", build_training_dataset(run_id))
    train_baseline(run_id); train_logistic(run_id); train_boosting(run_id)
    table = evaluate_models(run_id)
    if verbose:
        _print_table(table)
    selected = select_candidate(run_id)
    gate = model_quality_gate(run_id)
    g = _load_json(run_id, "gate")
    say(f"[5] selected={selected}  model_quality_gate={gate}  {[(c['name'], c['observed'], c['required']) for c in g['checks']]}")
    outcome = register_and_activate(run_id) if gate == "PASS" else keep_old_model(run_id)
    say("[6]", "register + activate" if gate == "PASS" else "keep old model", outcome)
    fc, an = train_forecast_model(run_id), train_anomaly_model(run_id)
    say(f"[7] forecast: {fc['action']} (Ridge MAE {fc['metrics']['test']['ridge']['mae']:.0f} vs seasonal naive {fc['metrics']['test']['baseline']['mae']:.0f})")
    say(f"[8] anomaly : {an['action']} (n_train={an['n_train']})")
    say("[9] segments:", build_segments_snapshot())
    return {"run_id": run_id, "status": "ACTIVATED" if gate == "PASS" else "KEPT_PREVIOUS", "selected": selected, "gate": gate, **outcome}


def _print_table(rows: list[dict]) -> None:
    print("\n   TEST set                 ROC-AUC  precision  recall    F1   accuracy")
    for r in rows:
        t = r["test"]
        auc = f"{t['roc_auc']:.3f}" if t["roc_auc"] is not None else "  -  "
        print(f"   {r['model']:<24} {auc:>7}  {t['precision']:>9.3f}  {t['recall']:>6.3f}  {t['f1']:.3f}  {t['accuracy']:.3f}")
    print()


def main() -> None:
    ap = argparse.ArgumentParser(description="Treino semanal sem Airflow")
    ap.add_argument("--run-id")
    args = ap.parse_args()
    out = run_all(args.run_id)
    raise SystemExit(1 if out["status"] == "BLOCKED" else 0)


if __name__ == "__main__":
    main()
