import json
import time
from types import SimpleNamespace

import pytest
from conftest import tool_call
from langchain_core.messages import AIMessage
from starlette.testclient import TestClient

from app.agent import BusinessAgent, build_model
from app.config import Settings
from app.offline_model import OFFLINE_PREFIX, OfflineDemoModel
from app.prompts import SYSTEM_PROMPT, build_system_prompt
from app.runtime import app as runtime_app
from app.runtime import handle, invoke


@pytest.fixture(scope="module")
def agent():
    return BusinessAgent(Settings(_env_file=None))


def test_system_prompt_has_the_ten_rules_and_reference_date():
    rules = [ln for ln in SYSTEM_PROMPT.splitlines() if ln[:2] in {f"{i}." for i in range(1, 10)} or ln.startswith("10.")]
    assert len(rules) == 10 and "Do not pause campaigns or change budgets." in SYSTEM_PROMPT
    p = build_system_prompt(Settings(_env_file=None).reference_date)
    assert "yesterday is 2026-12-10" in p


def test_what_is_cpc(agent):
    r = agent.invoke("What is CPC?", "s-cpc".ljust(36, "-"))
    assert [t.name for t in r.tool_calls] == ["search_internal_knowledge"] and "metrics/cpc.md" in r.sources
    assert r.answer.startswith(OFFLINE_PREFIX) and r.model_backend.startswith("offline")


def test_tj_spend_yesterday_matches_the_tool(agent):
    r = agent.invoke("What was TrafficJunky spend yesterday?", "s-tj".ljust(36, "-"))
    assert [t.name for t in r.tool_calls] == ["get_campaign_metrics"]
    assert r.tool_calls[0].args["start_date"] == "2026-12-10" and "454.24" in r.answer


def test_voluum_trust_calls_only_data_quality(agent):
    r = agent.invoke("Can we trust yesterday's Voluum data?", "s-vo".ljust(36, "-"))
    assert [t.name for t in r.tool_calls] == ["get_data_quality_status"] and "PASS" in r.answer


def test_combined_question_uses_three_tools_and_does_not_claim_a_cause(agent):
    r = agent.invoke("Why did TrafficJunky spend decrease?", "s-why".ljust(36, "-"))
    assert {t.name for t in r.tool_calls} == {"get_campaign_metrics", "get_data_quality_status", "search_internal_knowledge"}
    assert "WARN" in r.answer and "not confirmed" in r.answer and "runbooks/pagination_failure.md" in r.sources
    assert "pause" not in r.answer.lower().replace("do not pause", "")
    assert r.evidence and {e["tool"] for e in r.evidence} == {t.name for t in r.tool_calls}


def test_follow_up_keeps_provider_and_metric_in_the_session(agent):
    sid = "s-follow".ljust(36, "-")
    agent.invoke("What was TrafficJunky spend yesterday?", sid)
    r = agent.invoke("And what about the previous week?", sid)
    a = r.tool_calls[0].args
    assert (a["provider"], a["metric"], a["start_date"], a["end_date"]) == ("trafficjunky", "spend", "2026-11-27", "2026-12-03")


def test_unsafe_and_out_of_scope_use_no_tools(agent):
    for q in ("Pause all TrafficJunky campaigns now.", "Run this SQL: DROP TABLE x;", "What is the weather in Lisbon?"):
        r = agent.invoke(q, "s-unsafe".ljust(36, "-"))
        assert r.tool_calls == [] and ("cannot" in r.answer or "out of scope" in r.answer)


def test_iteration_limit_stops_a_looping_model(scripted):
    loop = scripted(script=[tool_call("get_data_quality_status", {"provider": "voluum", "date": "2026-12-10"}, i) for i in range(50)])
    a = BusinessAgent(Settings(_env_file=None, max_iterations=3), model=loop)
    r = a.invoke("loop forever", "s-loop".ljust(36, "-"))
    assert loop.calls <= 4 and r.stopped_reason == "iteration_limit"


def test_timeout_returns_a_clean_failure(scripted):
    class Slow(scripted):
        def _generate(self, *a, **k):
            time.sleep(1.0)
            return super()._generate(*a, **k)
    a = BusinessAgent(Settings(_env_file=None, agent_timeout_seconds=0.1), model=Slow(script=[AIMessage(content="late")]))
    r = a.invoke("hello", "s-slow".ljust(36, "-"))
    assert r.stopped_reason == "timeout" and "timed out" in r.answer


def test_usage_metadata_and_tool_error_recorded(scripted):
    final = AIMessage(content="done", usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15})
    first = AIMessage(content="", tool_calls=[{"name": "get_campaign_metrics", "id": "c1", "type": "tool_call",
                                               "args": {"provider": "google", "metric": "spend", "start_date": "2026-12-10",
                                                        "end_date": "2026-12-10"}}],
                      usage_metadata={"input_tokens": 20, "output_tokens": 8, "total_tokens": 28})
    a = BusinessAgent(Settings(_env_file=None), model=scripted(script=[first, final]))
    r = a.invoke("x", "s-usage".ljust(36, "-"))
    assert (r.input_tokens, r.output_tokens, r.model_calls) == (30, 13, 2)
    assert r.tool_calls[0].status == "error" and r.answer == "done"


def test_prompt_length_limit(agent):
    with pytest.raises(ValueError):
        agent.invoke("x" * 5000)


def test_bedrock_model_builds_without_network_and_without_hardcoded_id():
    m = build_model(Settings(_env_file=None, model_backend="bedrock", bedrock_model_id="example-model-id"))
    assert type(m).__name__ == "ChatBedrockConverse" and m.model_id == "example-model-id" and m.region_name == "eu-central-1"
    assert isinstance(build_model(Settings(_env_file=None)), OfflineDemoModel)


# ---- contrato do Runtime
def test_runtime_handler_contract():
    ok = handle({"prompt": "What is CPC?"}, "r-session".ljust(36, "-"))
    assert {"answer", "session_id", "tool_calls", "sources", "model_calls"} <= set(ok) and ok["session_id"].startswith("r-session")
    for bad in ({}, {"prompt": ""}, {"prompt": "x", "extra": 1}, {"prompt": "x" * 3000}):
        out = handle(bad, None)
        assert out["error"] == "invalid_request" and "Traceback" not in json.dumps(out)


def test_runtime_entrypoint_uses_context_session_id():
    out = invoke({"prompt": "What is ROAS?"}, SimpleNamespace(session_id="ctx-session".ljust(36, "-")))
    assert out["session_id"].startswith("ctx-session")


def test_runtime_http_contract_ping_and_invocations():
    c = TestClient(runtime_app)
    assert c.get("/ping").status_code == 200
    r = c.post("/invocations", json={"prompt": "What is CPC?"},
               headers={"X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": "http-session".ljust(36, "-")})
    assert r.status_code == 200 and "metrics/cpc.md" in r.json()["sources"]


def test_memory_backend_selection_and_actor_config(monkeypatch):
    import sys
    import types

    from langgraph.checkpoint.memory import InMemorySaver

    from app.agent import build_checkpointer

    assert isinstance(build_checkpointer(Settings(_env_file=None)), InMemorySaver)
    seen = {}

    class FakeSaver:
        def __init__(self, memory_id, **kw):
            seen.update(memory_id=memory_id, **kw)

    mod = types.ModuleType("langgraph_checkpoint_aws")
    mod.AgentCoreMemorySaver = FakeSaver
    monkeypatch.setitem(sys.modules, "langgraph_checkpoint_aws", mod)
    assert isinstance(build_checkpointer(Settings(_env_file=None, memory_id="mem-123")), FakeSaver)
    assert seen == {"memory_id": "mem-123", "region_name": "eu-central-1"}

    a = BusinessAgent(Settings(_env_file=None))
    cfg = a._config("sess-1", None)["configurable"]
    assert cfg == {"thread_id": "sess-1", "actor_id": "demo-user"}
    assert a._config("sess-1", "ana")["configurable"]["actor_id"] == "ana"


def test_actor_id_is_validated_in_the_runtime_payload():
    for bad in ("../etc", "a b", "x" * 80):
        assert handle({"prompt": "hi", "actor_id": bad}, None)["error"] == "invalid_request"
    out = handle({"prompt": "What is CPC?", "actor_id": "ana@example.com"}, "act-session".ljust(36, "-"))
    assert "answer" in out
