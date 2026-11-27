"""PEDAGOGICAL EXAMPLE - NOT AUTOMATIC ACTION.

    ML predicts. Optimization decides. Humans define constraints.

O modelo preve o risco. Esta funcao so mostra COMO uma decisao se constroi a partir da previsao + restricoes definidas por
pessoas (orcamento minimo/maximo por campanha, exposicao maxima por provider). Devolve uma PROPOSTA: nada pausa campanhas nem
mexe em orcamentos. Prediction is not the decision.

"ROAS previsto" aqui = roas_7d x (1 - risk_probability): uma heuristica didatica, nao um modelo de regressao de ROAS.
"""

from __future__ import annotations

import pandas as pd

DISCLAIMER = "PEDAGOGICAL EXAMPLE - NOT AUTOMATIC ACTION"


def propose_budget_allocation(campaigns: pd.DataFrame, total_budget: float, min_share: float = 0.01,
                              max_share: float = 0.15, max_provider_share: float = 0.50) -> pd.DataFrame:
    """campaigns: campaign_id, provider, roas_7d, risk_probability. Devolve a mesma tabela + expected_roas e proposed_budget.

    Restricoes (definidas por humanos): cada campanha entre min_share e max_share do total; cada provider <= max_provider_share.
    Metodo: pesos proporcionais ao ROAS esperado, com clipping iterativo (water-filling) e corte por provider.
    """
    df = campaigns.copy()
    df["expected_roas"] = (df["roas_7d"] * (1 - df["risk_probability"])).clip(lower=0.0)
    lo, hi = min_share * total_budget, max_share * total_budget
    if lo * len(df) > total_budget + 1e-9 or hi * len(df) < total_budget - 1e-9:
        raise ValueError("restricoes impossiveis: min/max por campanha nao permitem somar o orcamento total")
    alloc = pd.Series(lo, index=df.index)
    free = set(df.index)
    remaining = total_budget - lo * len(df)
    for _ in range(len(df) + 1):                       # reparte o resto proporcionalmente ao ROAS esperado, respeitando o maximo
        if remaining <= 1e-9 or not free:
            break
        w = df.loc[list(free), "expected_roas"] + 1e-9
        add = remaining * w / w.sum()
        room = hi - alloc[list(free)]
        step = pd.concat([add, room], axis=1).min(axis=1)
        alloc[list(free)] += step
        remaining -= step.sum()
        free = {i for i in free if alloc[i] < hi - 1e-9}
    cap = max_provider_share * total_budget            # exposicao por provider: corta o excesso e redistribui
    for _ in range(5):
        by_p = alloc.groupby(df["provider"]).sum()
        over = by_p[by_p > cap + 1e-9]
        if over.empty:
            break
        for p, tot in over.items():
            idx = df.index[df["provider"] == p]
            alloc[idx] = (alloc[idx] * cap / tot).clip(lower=lo)
        spare = total_budget - alloc.sum()
        ok = df.index[~df["provider"].isin(over.index) & (alloc < hi - 1e-9)]
        if len(ok) and spare > 1e-9:
            w = df.loc[ok, "expected_roas"] + 1e-9
            alloc[ok] = (alloc[ok] + (spare * w / w.sum())).clip(upper=hi)
    df["proposed_budget"] = alloc.round(2)
    df.attrs["disclaimer"] = DISCLAIMER
    return df.sort_values("proposed_budget", ascending=False)
