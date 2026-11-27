"""Explicabilidade do modelo de risco.

  Global : permutation importance (quanto cai o ROC-AUC se baralharmos uma feature) - funciona com qualquer modelo.
  Local  : contribuicao de cada feature para ESTA previsao.
             - Logistic Regression: coeficiente x valor (padronizado), somado por feature original (exato no espaco do logit);
             - outros modelos: oclusao (substitui a feature pela mediana/moda do treino e mede a mudanca de probabilidade).

  AVISO: "important to model != causal effect". Dizem o que o modelo USA para prever, nao o que causa o risco.
  Se o CPC aparece como driver nao significa que baixar o CPC reduz o risco: pode so ser um sintoma.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression

from features.build_features import CATEGORICAL_FEATURES, FEATURE_COLUMNS, NUMERIC_FEATURES, TARGET

CAUSAL_WARNING = "important to model != causal effect"


def global_importance(pipe, df: pd.DataFrame, n_repeats: int = 5, random_state: int = 42) -> list[dict]:
    """Permutation importance em dados que o modelo nao usou para treinar (validation)."""
    r = permutation_importance(pipe, df[FEATURE_COLUMNS], df[TARGET], scoring="roc_auc", n_repeats=n_repeats,
                               random_state=random_state)
    rows = [{"feature": f, "importance": float(m), "std": float(s)} for f, m, s in zip(FEATURE_COLUMNS, r.importances_mean, r.importances_std)]
    return sorted(rows, key=lambda x: -x["importance"])


def _linear_contributions(pipe, X: pd.DataFrame) -> pd.DataFrame:
    """contribuicao_j = coef_j * x_j (padronizado), agregada pelas colunas one-hot de cada feature original."""
    prep, clf = pipe.named_steps["prep"], pipe.named_steps["clf"]
    Z = prep.transform(X[FEATURE_COLUMNS])
    names = prep.get_feature_names_out()
    contrib = Z * clf.coef_[0]
    out = pd.DataFrame(0.0, index=X.index, columns=FEATURE_COLUMNS)
    for j, n in enumerate(names):
        kind, rest = n.split("__", 1)
        feat = rest if kind == "num" else next(c for c in CATEGORICAL_FEATURES if rest.startswith(c + "_"))
        out[feat] = out[feat].to_numpy() + contrib[:, j]
    return out


def _occlusion_contributions(pipe, X: pd.DataFrame, reference: pd.DataFrame) -> pd.DataFrame:
    base = pipe.predict_proba(X[FEATURE_COLUMNS])[:, 1]
    out = pd.DataFrame(0.0, index=X.index, columns=FEATURE_COLUMNS)
    for f in FEATURE_COLUMNS:
        Xm = X[FEATURE_COLUMNS].copy()
        Xm[f] = reference[f].median() if f in NUMERIC_FEATURES else reference[f].mode().iloc[0]
        out[f] = base - pipe.predict_proba(Xm)[:, 1]
    return out


def local_drivers(pipe, X: pd.DataFrame, reference: pd.DataFrame, top_k: int = 4) -> list[list[dict]]:
    """Top-k drivers por linha: [{feature, contribution, value}], ordenados por |contribuicao| (positivo = aumenta o risco)."""
    is_linear = isinstance(pipe.named_steps["clf"], LogisticRegression)
    contrib = _linear_contributions(pipe, X) if is_linear else _occlusion_contributions(pipe, X, reference)
    result = []
    for idx in X.index:
        row = contrib.loc[idx]
        top = row.reindex(row.abs().sort_values(ascending=False).index).head(top_k)
        result.append([{"feature": f, "contribution": round(float(v), 4),
                        "value": (None if pd.isna(X.loc[idx, f]) else (round(float(X.loc[idx, f]), 4) if f in NUMERIC_FEATURES else str(X.loc[idx, f])))}
                       for f, v in top.items()])
    return result
