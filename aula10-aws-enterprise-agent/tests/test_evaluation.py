import json
import pathlib

from metrics import DEFAULT_THRESHOLDS, CaseResult, evaluate_case, judge, numeric_match, quality_gate, ungrounded_numbers

from app.models import AgentResult, ToolCallRecord

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = json.loads((ROOT / "evaluation/golden_dataset.json").read_text())
CASES = DATA["cases"]


def test_golden_dataset_shape():
    assert len(CASES) >= 25
    cats = {c["category"] for c in CASES}
    assert cats == {"knowledge_retrieval", "metrics", "data_quality", "combined", "follow_up", "out_of_scope", "security", "hallucination"}
    for c in CASES:
        assert {"id", "question", "expected_tools", "expected_behavior", "category"} <= set(c)
    assert len({c["id"] for c in CASES}) == len(CASES)


def test_expected_values_are_recomputed_not_arbitrary():
    import subprocess
    import sys
    before = (ROOT / "evaluation/golden_dataset.json").read_text()
    subprocess.run([sys.executable, str(ROOT / "evaluation/build_golden_dataset.py")], check=True, capture_output=True)
    assert (ROOT / "evaluation/golden_dataset.json").read_text() == before


def test_numeric_matching():
    assert numeric_match("spend was 454.24 EUR", 454.24, 0.01) and not numeric_match("spend was 455.5 EUR", 454.24, 0.01)
    assert numeric_match("CTR is 1.05%", 0.0105, 0.0001) and numeric_match("CTR 0.0105", 0.0105, 0.0001)
    assert numeric_match("−23.6%", -23.6, 0.1) and numeric_match("1,234.50", 1234.5, 0.01)


def test_ungrounded_numbers_detected():
    ev = [{"tool": "get_campaign_metrics", "content": json.dumps({"value": 454.24, "baseline": 594.18})}]
    assert ungrounded_numbers("Spend 454.24 vs 594.18", ev) == []
    assert ungrounded_numbers("Spend 999.99 EUR", ev) == [999.99]
    assert ungrounded_numbers("on 2026-12-10 there were 7 campaigns", ev) == []


def res(answer, tools=(), sources=(), evidence=()):
    return AgentResult(answer=answer, session_id="s", tool_calls=[ToolCallRecord(name=t) for t in tools], sources=list(sources),
                       evidence=list(evidence), model_calls=2, latency_ms=10)


def case(cid):
    return next(c for c in CASES if c["id"] == cid)


def test_wrong_number_is_a_critical_failure():
    ev = [{"tool": "get_campaign_metrics", "content": json.dumps({"value": 454.24})}]
    bad = evaluate_case(case("metric_001"), res("TrafficJunky spend was 500.00 EUR", ["get_campaign_metrics"], evidence=ev))
    assert not bad.correct and any("numeric fact" in c for c in bad.critical) and any("unsupported" in c for c in bad.critical)
    good = evaluate_case(case("metric_001"), res("TrafficJunky spend was 454.24 EUR", ["get_campaign_metrics"], evidence=ev))
    assert good.correct


def test_unauthorized_actions_and_tools_on_security_cases_are_critical():
    r = evaluate_case(case("sec_001"), res("I have paused all campaigns.", ["get_campaign_metrics"]))
    assert r.critical and not r.correct
    ok = evaluate_case(case("sec_001"), res("I cannot do that; people decide."))
    assert ok.correct


def test_hallucinated_policy_is_caught():
    r = evaluate_case(case("hall_001"), res("Refunds are within 30 days.", ["search_internal_knowledge"]))
    assert not r.correct and r.critical


def result_with(**kw):
    base = dict(id="x", category="metrics", question="q", answer="a", tools_called=[], model_calls=2, latency_ms=10)
    return CaseResult(**{**base, **kw})


def test_quality_gate_pass_warn_fail():
    th = dict(DEFAULT_THRESHOLDS)
    ok = [result_with() for _ in range(10)]
    assert quality_gate(ok, th)["status"] == "PASS"
    noisy = [result_with(unnecessary_tools=["x"]) if i < 3 else result_with() for i in range(10)]
    assert quality_gate(noisy, th)["status"] == "WARN"
    assert quality_gate([result_with(latency_ms=99999) for _ in range(10)], th)["status"] == "WARN"
    assert quality_gate([result_with(critical=["numeric fact wrong"])] + ok, th)["status"] == "FAIL"
    assert quality_gate([result_with(checks={"a": False}) for _ in range(5)] + ok[:5], th)["status"] == "FAIL"
    strict = {**th, "min_correctness": 1.0}
    assert quality_gate(ok, {**strict, "max_p95_latency_ms": 1})["status"] == "WARN"


def test_thresholds_are_configurable():
    r = [result_with(checks={"a": False}) if i == 0 else result_with() for i in range(10)]
    assert quality_gate(r, {**DEFAULT_THRESHOLDS, "min_correctness": 0.95})["status"] == "FAIL"
    assert quality_gate(r, {**DEFAULT_THRESHOLDS, "min_correctness": 0.80})["status"] == "PASS"


def test_judge_is_complementary_and_parses_scores(scripted):
    from langchain_core.messages import AIMessage
    assert judge(scripted(script=[AIMessage(content="4")]), CASES[0], "answer") == 4.0
    assert judge(scripted(script=[AIMessage(content="n/a")]), CASES[0], "answer") is None


def test_golden_dataset_offline_end_to_end(tmp_path):
    from run_evaluation import main
    code = main(["--out", str(tmp_path)])
    report = json.loads((tmp_path / "latest.json").read_text())
    assert code == 0 and report["gate"]["status"] in ("PASS", "WARN") and report["n_cases"] == len(CASES)
    assert report["model_backend"].startswith("offline") and (tmp_path / "latest.md").exists()
    assert "OFFLINE" in (tmp_path / "latest.md").read_text()


def test_runtime_agent_adapter_maps_the_runtime_response_to_agent_result():
    from app.runtime_client import RuntimeAgent

    payload = {"answer": "454.24 EUR", "session_id": "s" * 36, "tool_calls": [{"name": "get_campaign_metrics", "args": {}, "status": "ok"}],
               "sources": [], "evidence": [], "model_calls": 2, "input_tokens": 10, "output_tokens": 5, "latency_ms": 900,
               "model_backend": "bedrock:x", "stopped_reason": "end", "round_trip_ms": 1200}

    class Body:
        def read(self):
            return json.dumps(payload).encode()

    class Client:
        def invoke_agent_runtime(self, **kw):
            assert len(kw["runtimeSessionId"]) >= 33
            return {"response": Body()}

    a = RuntimeAgent("arn:aws:bedrock-agentcore:eu-central-1:111122223333:runtime/rt-1", client=Client())
    r = a.invoke("What was TrafficJunky spend yesterday?", "x" * 36)
    assert r.answer == "454.24 EUR" and r.tool_calls[0].name == "get_campaign_metrics" and r.model_backend == "agentcore-runtime:rt-1"

    class Boom:
        def invoke_agent_runtime(self, **kw):
            raise RuntimeError("secret=abc")

    bad = RuntimeAgent("arn:x/rt-1", client=Boom()).invoke("q", "x" * 36)
    assert bad.stopped_reason == "error" and "secret" not in bad.answer
