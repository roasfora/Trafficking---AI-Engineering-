"""Corre o golden dataset contra o agente e aplica a Agent Quality Gate.

    python evaluation/run_evaluation.py                       # MODEL_BACKEND do .env (offline por omissão)
    python evaluation/run_evaluation.py --runtime             # agente PUBLICADO no AgentCore Runtime (custo; cria sessões/traces)
    MODEL_BACKEND=bedrock python evaluation/run_evaluation.py # avalia o LLM real (custo de inferência; precisa de credenciais)
    ... --judge                                               # + LLM-as-a-judge (Bedrock) nas respostas abertas; não entra na gate
    ... --thresholds evaluation/thresholds.json --category combined --max-cases 5

IMPORTANTE: com MODEL_BACKEND=offline avalia-se a canalização (tools, limites, fontes, segurança) com um modelo por regras,
NÃO a qualidade de um LLM. O relatório regista o backend usado.
Exit code: 0 PASS/WARN, 1 FAIL.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import sys
import uuid

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "evaluation"))

from metrics import DEFAULT_THRESHOLDS, evaluate_case, judge, quality_gate, to_jsonable  # noqa: E402

from app.agent import BusinessAgent  # noqa: E402
from app.config import get_settings  # noqa: E402


def run(agent: BusinessAgent, cases: list[dict], judge_model=None):
    results = []
    run_id = uuid.uuid4().hex[:8]  # único por corrida: com a AgentCore Memory ligada, IDs fixos herdavam o histórico da corrida anterior
    for i, case in enumerate(cases):
        session = f"eval-{run_id}-{case['id']}-{i:03d}".ljust(36, "x")  # sessão nova por caso e por corrida (sem contaminação)
        for q in case.get("history", []):
            agent.invoke(q, session)
        res = agent.invoke(case["question"], session)
        r = evaluate_case(case, res)
        if judge_model is not None and case["category"] in ("combined", "knowledge_retrieval", "hallucination"):
            r.judge_score = judge(judge_model, case, res.answer)
        results.append(r)
    return results


def markdown(report: dict) -> str:
    g = report["gate"]
    lines = [f"# Agent evaluation — {g['status']}", "",
             f"- generated: {report['generated_at']}", f"- model backend: `{report['model_backend']}`",
             f"- cases: {report['n_cases']} · correctness {g['correctness']} · unnecessary-tool rate {g['unnecessary_tool_rate']} · "
             f"p95 latency {g['p95_latency_ms']} ms · avg model calls {g['avg_model_calls']} · tool errors {g['tool_errors']}",
             f"- thresholds (configuráveis, não universais): `{json.dumps(g['thresholds'])}`", ""]
    if report["model_backend"].startswith("offline"):
        lines += ["> Avaliação com o modelo OFFLINE (regras, sem LLM): valida tools, limites, fontes e segurança; "
                  "não mede a qualidade de um LLM.", ""]
    if g["reasons"]:
        lines += ["## Reasons", *[f"- {r}" for r in g["reasons"]], ""]
    lines += ["## Cases", "", "| id | category | correct | tools | model calls | ms | notes |", "|---|---|---|---|---|---|---|"]
    for c in report["cases"]:
        notes = "; ".join(c["critical"] + c["warnings"] + [k for k, v in c["checks"].items() if not v])
        lines.append(f"| {c['id']} | {c['category']} | {'yes' if c['correct'] else '**NO**'} | {', '.join(c['tools_called']) or '-'} | "
                     f"{c['model_calls']} | {c['latency_ms']} | {notes[:140]} |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default=str(ROOT / "evaluation/golden_dataset.json"))
    ap.add_argument("--thresholds")
    ap.add_argument("--category")
    ap.add_argument("--max-cases", type=int)
    ap.add_argument("--judge", action="store_true")
    ap.add_argument("--runtime", action="store_true", help="avalia o agente PUBLICADO (AGENT_RUNTIME_ARN); gera sessões na consola")
    ap.add_argument("--out", default=str(ROOT / "evaluation/reports"))
    args = ap.parse_args(argv)
    cases = json.loads(pathlib.Path(args.dataset).read_text())["cases"]
    if args.category:
        cases = [c for c in cases if c["category"] == args.category]
    cases = cases[: args.max_cases] if args.max_cases else cases
    thresholds = {**DEFAULT_THRESHOLDS, **(json.loads(pathlib.Path(args.thresholds).read_text()) if args.thresholds else {})}
    settings = get_settings()
    if args.runtime:
        from app.runtime_client import RuntimeAgent
        if not settings.agent_runtime_arn:
            raise SystemExit("--runtime precisa de AGENT_RUNTIME_ARN no .env")
        agent = RuntimeAgent(settings.agent_runtime_arn, settings.aws_region)
    else:
        agent = BusinessAgent(settings)
    judge_model = None
    if args.judge:
        from langchain_aws import ChatBedrockConverse
        judge_model = ChatBedrockConverse(model=settings.bedrock_model_id, region_name=settings.aws_region, temperature=0)
    results = run(agent, cases, judge_model)
    gate = quality_gate(results, thresholds)
    report = {"generated_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), "model_backend": agent.backend_label,
              "n_cases": len(results), "gate": gate, "cases": [to_jsonable(r) for r in results]}
    out = pathlib.Path(args.out)
    out.mkdir(exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    (out / f"report-{stamp}.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))
    (out / f"report-{stamp}.md").write_text(markdown(report))
    (out / "latest.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))
    (out / "latest.md").write_text(markdown(report))
    print(markdown(report))
    return 1 if gate["status"] == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main())
