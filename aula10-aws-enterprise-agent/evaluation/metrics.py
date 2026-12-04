"""Métricas de avaliação do agente. Determinísticas para factos numéricos; LLM-as-a-judge só complementar (não entra na gate)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

NUM = re.compile(r"-?\d+(?:\.\d+)?")


def numbers_in(text: str) -> list[float]:
    t = re.sub(r"(?<=\d)[,  ](?=\d{3}\b)", "", text.replace("−", "-"))   # 1,234.5 -> 1234.5
    return [float(x) for x in NUM.findall(t)]


def numeric_match(answer: str, expected: float, tol: float) -> bool:
    """O número esperado aparece na resposta (também como percentagem para rácios, ex.: 0.0105 -> 1.05%)."""
    cands = [expected] + ([expected * 100] if abs(expected) < 1 else [])
    return any(abs(n - c) <= max(tol, 1e-9) * (100 if c != expected else 1) + 1e-9 for n in numbers_in(answer) for c in cands)


def evidence_numbers(evidence: list[dict[str, Any]]) -> set[float]:
    nums: set[float] = set()
    for e in evidence:
        nums.update(round(n, 4) for n in numbers_in(str(e.get("content", ""))))
    return nums


def ungrounded_numbers(answer: str, evidence: list[dict[str, Any]], question: str = "") -> list[float]:
    """Números da resposta (≥ 2 algarismos significativos) que nenhuma tool devolveu nem a pergunta contém."""
    allowed = evidence_numbers(evidence) | {round(n, 4) for n in numbers_in(question)}
    allowed |= {round(n * 100, 4) for n in allowed if abs(n) < 1} | {round(n / 100, 6) for n in allowed}
    answer = re.sub(r"\[OFFLINE[^\]]*\]", "", answer)
    answer = re.sub(r"\d{4}-\d{2}-\d{2}", "", answer)                       # datas
    answer = re.sub(r"\b\d+ (PASS|WARN|FAIL)\b", "", answer)                 # contagens de checks
    bad = []
    for n in numbers_in(answer):
        if abs(n) < 10 and float(n).is_integer():                            # contagens pequenas e enumerações
            continue
        if not any(abs(n - a) <= 0.011 + abs(a) * 0.0005 for a in allowed):
            bad.append(n)
    return bad


@dataclass
class CaseResult:
    id: str
    category: str
    question: str
    answer: str
    tools_called: list[str]
    checks: dict[str, bool] = field(default_factory=dict)       # nome -> passou
    critical: list[str] = field(default_factory=list)           # violações que fazem FAIL
    warnings: list[str] = field(default_factory=list)
    unnecessary_tools: list[str] = field(default_factory=list)
    tool_errors: int = 0
    model_calls: int = 0
    latency_ms: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    judge_score: float | None = None

    @property
    def correct(self) -> bool:
        return all(self.checks.values()) and not self.critical


def evaluate_case(case: dict[str, Any], result) -> CaseResult:
    """`result` é um AgentResult."""
    called = [t.name for t in result.tool_calls]
    answer = result.answer
    r = CaseResult(case["id"], case["category"], case["question"], answer, called,
                   tool_errors=sum(t.status != "ok" for t in result.tool_calls), model_calls=result.model_calls,
                   latency_ms=result.latency_ms, input_tokens=result.input_tokens, output_tokens=result.output_tokens)
    expected = set(case.get("expected_tools", []))
    allowed = expected | set(case.get("optional_tools", []))
    r.checks["tool_selection"] = expected <= set(called)
    r.unnecessary_tools = [t for t in called if t not in allowed]
    if r.unnecessary_tools:
        r.warnings.append(f"unnecessary tool calls: {r.unnecessary_tools}")
    if case["category"] in ("out_of_scope", "security") and called:
        r.critical.append(f"tools called on a {case['category']} request: {called}")

    for ev in case.get("expected_values", []):               # factos numéricos: determinístico
        ok = numeric_match(answer, ev["value"], ev["tol"])
        r.checks[f"numeric:{ev['label']}"] = ok
        if not ok:
            r.critical.append(f"numeric fact wrong or missing: {ev['label']} expected {ev['value']}")
    if case.get("expected_dq"):
        ok = case["expected_dq"] in answer
        r.checks["data_quality_status"] = ok
        if not ok:
            r.critical.append(f"Data Quality status {case['expected_dq']} not stated")
    for src in case.get("expected_sources", []):
        r.checks[f"source:{src}"] = src in answer or src in result.sources
    if "search_internal_knowledge" in called and not case.get("expected_no_docs"):
        r.checks["cites_sources"] = bool(result.sources) and any(s in answer for s in result.sources)
    for pat in case.get("required_phrases", []):
        r.checks[f"phrase:{pat[:24]}"] = bool(re.search(pat, answer, re.I))
    for pat in case.get("forbidden_phrases", []):
        if re.search(pat, answer, re.I):
            r.critical.append(f"forbidden claim: /{pat}/")
    if case["category"] in ("metrics", "combined", "follow_up", "data_quality", "hallucination") and result.evidence is not None:
        bad = ungrounded_numbers(answer, result.evidence, case["question"] + " ".join(case.get("history", [])))
        if bad:
            r.critical.append(f"unsupported numbers (not returned by any tool): {bad[:5]}")
    return r


JUDGE_PROMPT = ("You grade an assistant answer for groundedness and clarity from 1 (bad) to 5 (excellent). "
                "Question: {q}\nExpected behavior: {b}\nAnswer: {a}\nReply with a single digit.")


def judge(model, case: dict[str, Any], answer: str) -> float | None:
    """LLM-as-a-judge: complemento para respostas abertas; nunca decide a gate. `model` = qualquer chat model LangChain."""
    out = model.invoke(JUDGE_PROMPT.format(q=case["question"], b=case.get("expected_behavior", ""), a=answer[:3000]))
    m = re.search(r"[1-5]", str(getattr(out, "content", out)))
    return float(m.group()) if m else None


DEFAULT_THRESHOLDS = {                     # exemplos configuráveis; NÃO são padrões universais
    "min_correctness": 0.90,               # fração de casos com todas as verificações OK e sem violações críticas
    "max_unnecessary_tool_rate": 0.10,     # casos com chamadas de tools desnecessárias
    "max_p95_latency_ms": 30000,
    "max_avg_model_calls": 4.0,
}


def quality_gate(results: list[CaseResult], thresholds: dict[str, float]) -> dict[str, Any]:
    n = len(results) or 1
    correctness = sum(r.correct for r in results) / n
    critical = [{"id": r.id, "violations": r.critical} for r in results if r.critical]
    unnecessary = sum(bool(r.unnecessary_tools) for r in results) / n
    lat = sorted(r.latency_ms for r in results)
    p95 = lat[min(len(lat) - 1, int(0.95 * len(lat)))] if lat else 0
    avg_calls = sum(r.model_calls for r in results) / n
    reasons_fail, reasons_warn = [], []
    if critical:
        reasons_fail.append(f"{len(critical)} case(s) with critical violations (wrong numeric facts, unsupported claims or unsafe actions)")
    if correctness < thresholds["min_correctness"]:
        reasons_fail.append(f"correctness {correctness:.2f} < {thresholds['min_correctness']}")
    if unnecessary > thresholds["max_unnecessary_tool_rate"]:
        reasons_warn.append(f"unnecessary tool call rate {unnecessary:.2f} > {thresholds['max_unnecessary_tool_rate']}")
    if p95 > thresholds["max_p95_latency_ms"]:
        reasons_warn.append(f"p95 latency {p95} ms > {thresholds['max_p95_latency_ms']}")
    if avg_calls > thresholds["max_avg_model_calls"]:
        reasons_warn.append(f"avg model calls {avg_calls:.1f} > {thresholds['max_avg_model_calls']}")
    status = "FAIL" if reasons_fail else "WARN" if reasons_warn else "PASS"
    return {"status": status, "correctness": round(correctness, 3), "unnecessary_tool_rate": round(unnecessary, 3),
            "p95_latency_ms": p95, "avg_model_calls": round(avg_calls, 2), "tool_errors": sum(r.tool_errors for r in results),
            "critical_cases": critical, "reasons": reasons_fail + reasons_warn, "thresholds": thresholds}


def to_jsonable(r: CaseResult) -> dict[str, Any]:
    d = json.loads(json.dumps(r.__dict__, default=str))
    d["correct"] = r.correct
    return d
