"""Modelo 1 - Campaign Risk: P(ROAS de amanha < 1). O modelo principal da aula.

Ordem pedagogica: BASELINE (regra simples) -> Logistic Regression -> HistGradientBoosting.
Tudo o que aprende com dados (scaler, one-hot) vive dentro de um Pipeline: assim e ajustado SO no train
e aplicado ao validation/test sem contaminacao ("fit on train, transform on the rest").

Este modulo nao fala com o Airflow nem com a base de dados: recebe DataFrames, devolve resultados.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from common import config
from evaluation.classification import classification_metrics
from features.build_features import CATEGORICAL_FEATURES, FEATURE_COLUMNS, NUMERIC_FEATURES, TARGET

MODEL_NAMES = ("logistic", "boosting")


# --------------------------------------------------------------------------- baseline
def baseline_predict(df: pd.DataFrame, cfg: dict | None = None) -> np.ndarray:
    """Regra: se o CR de ontem < 70% do CR dos ultimos 7 dias, risco HIGH (1). Sem aprendizagem."""
    cfg = cfg or config.model_config()["risk"]["baseline"]
    return (df["cr_vs_7d"].to_numpy(float) < cfg["cr_vs_7d_below"]).astype(int)


def baseline_score(df: pd.DataFrame) -> np.ndarray:
    """Score continuo da mesma regra (quanto mais o CR caiu, maior o score): so serve para calcular o ROC-AUC do baseline."""
    return -df["cr_vs_7d"].to_numpy(float)


def evaluate_baseline(df: pd.DataFrame) -> dict:
    return classification_metrics(df[TARGET], baseline_predict(df), baseline_score(df))


# --------------------------------------------------------------------------- pipelines
def _preprocessor(scale_numeric: bool) -> ColumnTransformer:
    num = StandardScaler() if scale_numeric else "passthrough"
    return ColumnTransformer([
        ("num", num, NUMERIC_FEATURES),
        ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), CATEGORICAL_FEATURES),
    ])


def make_logistic(cfg: dict | None = None) -> Pipeline:
    c = cfg or config.model_config()["risk"]["logistic"]
    return Pipeline([
        ("prep", _preprocessor(scale_numeric=True)),       # numerico -> StandardScaler ; categorico -> OneHot
        ("clf", LogisticRegression(C=c["C"], max_iter=c["max_iter"], random_state=config.model_config()["random_state"])),
    ])


def make_boosting(cfg: dict | None = None) -> Pipeline:
    c = cfg or config.model_config()["risk"]["boosting"]
    return Pipeline([
        ("prep", _preprocessor(scale_numeric=False)),      # arvores nao precisam de scaling
        ("clf", HistGradientBoostingClassifier(max_iter=c["max_iter"], learning_rate=c["learning_rate"],
                                               max_depth=c["max_depth"], random_state=config.model_config()["random_state"])),
    ])


MAKERS = {"logistic": make_logistic, "boosting": make_boosting}


def predict_proba(pipe: Pipeline, df: pd.DataFrame) -> np.ndarray:
    return pipe.predict_proba(df[FEATURE_COLUMNS])[:, 1]


def evaluate_model(pipe: Pipeline, df: pd.DataFrame, threshold: float | None = None) -> dict:
    """Metricas de decisao (no threshold configurado) + ROC-AUC (independente do threshold)."""
    thr = threshold if threshold is not None else config.model_config()["risk"]["decision_threshold"]
    proba = predict_proba(pipe, df)
    m = classification_metrics(df[TARGET], (proba >= thr).astype(int), proba)
    m["threshold"] = thr
    return m


def reference_stats(train: pd.DataFrame) -> dict:
    """Perfil do treino (media/std das features numericas): a referencia do data drift."""
    return {c: {"mean": float(train[c].mean()), "std": float(train[c].std(ddof=0))} for c in NUMERIC_FEATURES}


def train_candidate(name: str, splits: dict[str, pd.DataFrame]) -> dict:
    """Treina UM candidato no train e avalia em validation e test. Devolve o bundle + metricas (sem tocar em disco)."""
    if name not in MAKERS:
        raise ValueError(f"modelo desconhecido: {name}")
    train = splits["train"]
    pipe = MAKERS[name]()
    pipe.fit(train[FEATURE_COLUMNS], train[TARGET])
    return {
        "name": name,
        "pipeline": pipe,
        "metrics": {"validation": evaluate_model(pipe, splits["validation"]), "test": evaluate_model(pipe, splits["test"])},
        "reference_stats": reference_stats(train),
        "reference_scores": predict_proba(pipe, splits["validation"]).round(4).tolist(),
    }


def select_candidate(candidates: list[dict]) -> dict:
    """Escolhe pelo ROC-AUC da VALIDATION (desempate: recall). Nunca por accuracy; nunca pelo test."""
    return max(candidates, key=lambda c: (c["metrics"]["validation"]["roc_auc"] or 0.0, c["metrics"]["validation"]["recall"]))
