"""Model Quality Gate: um modelo novo so e ativado se passar. "A model must beat a simple baseline to be useful."

    FAIL -> NAO ativa o modelo novo; o modelo ativo anterior continua a servir (mesmo que o novo seja "melhor" no papel).
    PASS -> regista e ativa.

Os thresholds sao pedagogicos e vivem em config/model_config.yaml. Funcoes puras: recebem metricas, devolvem decisao.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from common import config


@dataclass
class GateDecision:
    passed: bool
    checks: list[dict] = field(default_factory=list)   # [{name, observed, required, passed}]
    reason: str = ""

    @property
    def status(self) -> str:
        return "PASS" if self.passed else "FAIL"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status
        return d


def _check(name: str, observed, required: str, ok: bool) -> dict:
    return {"name": name, "observed": None if observed is None else round(float(observed), 4), "required": required, "passed": bool(ok)}


def risk_model_gate(candidate_test: dict, baseline_test: dict, gate_cfg: dict | None = None) -> GateDecision:
    """Gate do modelo de risco, sobre as metricas de TEST (dados que a escolha do modelo nunca viu)."""
    cfg = gate_cfg or config.model_config()["risk"]["gate"]
    auc, rec = candidate_test.get("roc_auc"), candidate_test.get("recall")
    checks = [
        _check("roc_auc", auc, f">= {cfg['min_roc_auc']}", auc is not None and auc >= cfg["min_roc_auc"]),
        _check("recall", rec, f">= {cfg['min_recall']}", rec is not None and rec >= cfg["min_recall"]),
    ]
    if cfg.get("must_beat_baseline", True):
        f1, f1_base = candidate_test.get("f1", 0.0), baseline_test.get("f1", 0.0)
        checks.append(_check("f1_vs_baseline", f1, f"> baseline f1 ({f1_base:.3f})", f1 > f1_base))
    failed = [c["name"] for c in checks if not c["passed"]]
    return GateDecision(not failed, checks, "" if not failed else f"falhou: {', '.join(failed)}")


def forecast_model_gate(model_metrics: dict, baseline_metrics: dict, gate_cfg: dict | None = None) -> GateDecision:
    """O Ridge so substitui o seasonal naive se o MAE for menor."""
    cfg = gate_cfg or config.model_config()["forecast"]["gate"]
    checks = []
    if cfg.get("must_beat_baseline", True):
        checks.append(_check("mae_vs_baseline", model_metrics["mae"], f"< baseline mae ({baseline_metrics['mae']:.0f})",
                             model_metrics["mae"] < baseline_metrics["mae"]))
    failed = [c["name"] for c in checks if not c["passed"]]
    return GateDecision(not failed, checks, "" if not failed else f"falhou: {', '.join(failed)}")


def apply_gate(conn, decision: GateDecision, model_name: str, version: int) -> str:
    """PASS -> ativa a versao (desativa a anterior, atomicamente). FAIL -> marca 'rejected' e deixa o ativo como esta."""
    from models import registry

    if decision.passed:
        registry.activate(conn, model_name, version)
        return "activated"
    registry.reject(conn, model_name, version)
    return "kept_previous"
