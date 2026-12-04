import json
import re

import boto3
import pytest
from botocore.validate import validate_parameters

from app.config import Settings
from app.models import KnowledgeQuery
from app.tools.gateway import parse_retrieve_content, sigv4_auth
from app.tools.knowledge import BedrockKnowledgeBackend, LocalKnowledgeBackend, _s3_key, get_backend, search_internal_knowledge_impl

S = Settings(_env_file=None)


def top(q):
    return [r["source"] for r in LocalKnowledgeBackend(S).search(q, 4)]


@pytest.mark.parametrize("q,doc", [
    ("How do we calculate CPC?", "metrics/cpc.md"), ("What is CTR?", "metrics/ctr.md"),
    ("What is the conversion rate formula?", "metrics/cr.md"), ("How should I interpret ROAS?", "metrics/roas.md"),
    ("What can cause pagination problems?", "runbooks/pagination_failure.md"),
    ("What is the procedure for reconciliation failure?", "runbooks/reconciliation_failure.md"),
    ("freshness failure runbook", "runbooks/freshness_failure.md"),
    ("tell me about the TrafficJunky provider", "providers/trafficjunky.md"),
])
def test_local_retrieval_finds_the_right_document(q, doc):
    assert doc in top(q)[:2]


def test_local_returns_nothing_for_undocumented_topics():
    assert LocalKnowledgeBackend(S).search("What is our refund policy?", 4) == []
    out = search_internal_knowledge_impl(KnowledgeQuery(query="What is our refund policy?"), LocalKnowledgeBackend(S))
    assert out["results"] == [] and "no documentation" in out["note"].lower()


def test_documents_have_correct_formulas_and_no_dynamic_facts():
    cpc = (S.knowledge_dir / "metrics/cpc.md").read_text()
    assert "CPC = SUM(cost) / SUM(clicks)" in cpc and "AVG(cpc)" in cpc            # a avisar contra a média
    assert "SUM(clicks) / SUM(impressions)" in (S.knowledge_dir / "metrics/ctr.md").read_text()
    assert "SUM(conversions) / SUM(clicks)" in (S.knowledge_dir / "metrics/cr.md").read_text()
    roas = (S.knowledge_dir / "metrics/roas.md").read_text()
    assert "SUM(revenue) / SUM(cost)" in roas and "only Voluum" in roas
    for p in S.knowledge_dir.rglob("*.md"):
        text = p.read_text()
        import csv
        yesterday = sum(float(r["cost_eur"]) for r in csv.DictReader(open(S.data_dir / "campaigns.csv")) if r["date"] == "2026-12-10")
        assert f"{yesterday:.0f}" not in text and not re.search(r"\b454\.\d\d\b|\b594\.\d\d\b", text), f"valor dinâmico em {p}"


def test_expected_structure():
    names = {p.relative_to(S.knowledge_dir).as_posix() for p in S.knowledge_dir.rglob("*.md")}
    assert names == {"metrics/cpc.md", "metrics/ctr.md", "metrics/cr.md", "metrics/roas.md", "providers/erobella.md",
                     "providers/trafficjunky.md", "providers/voluum.md", "runbooks/freshness_failure.md",
                     "runbooks/pagination_failure.md", "runbooks/reconciliation_failure.md",
                     "runbooks/data_quality_incidents.md", "business/investigation_workflow.md"}


def test_bedrock_backend_uses_managed_search_configuration():
    b = BedrockKnowledgeBackend(Settings(_env_file=None, knowledge_backend="bedrock", kb_id="KB12345678"),
                                client=boto3.client("bedrock-agent-runtime", region_name="eu-central-1"))
    req = b.build_request("What is CPC?", 4)
    assert list(req["retrievalConfiguration"]) == ["managedSearchConfiguration"]
    model = boto3.client("bedrock-agent-runtime", region_name="eu-central-1").meta.service_model
    validate_parameters(req, model.operation_model("Retrieve").input_shape)


def test_bedrock_backend_maps_results_to_the_common_contract():
    class Fake:
        def retrieve(self, **kw):
            return {"retrievalResults": [{"content": {"text": "CPC = ..."}, "score": 0.8,
                                          "location": {"s3Location": {"uri": "s3://bkt/metrics/cpc.md"}}}]}
    b = BedrockKnowledgeBackend(Settings(_env_file=None, knowledge_backend="bedrock", kb_id="KB12345678"), client=Fake())
    out = search_internal_knowledge_impl(KnowledgeQuery(query="CPC definition"), b)
    assert out["sources"] == ["metrics/cpc.md"] and out["results"][0]["score"] == 0.8 and out["backend"] == "bedrock"
    assert _s3_key("s3://bkt/a/b.md") == "a/b.md" and _s3_key(None) is None


def test_backend_selection_and_required_ids():
    assert get_backend(Settings(_env_file=None)).name == "local"
    with pytest.raises(ValueError):
        Settings(_env_file=None, knowledge_backend="bedrock")
    with pytest.raises(ValueError):
        Settings(_env_file=None, knowledge_backend="gateway")
    with pytest.raises(ValueError):
        Settings(_env_file=None, model_backend="bedrock")


def test_gateway_content_parsing_gives_same_contract():
    blocks = [{"text": json.dumps({"retrievalResults": [{"content": {"text": "ROAS ..."}, "score": 0.7,
                                                         "location": {"s3Location": {"uri": "s3://b/metrics/roas.md"}}}]})}]
    assert parse_retrieve_content(blocks) == [{"text": "ROAS ...", "source": "metrics/roas.md", "score": 0.7}]
    assert parse_retrieve_content([{"text": "plain text"}])[0]["source"] is None


def test_gateway_requests_are_signed_with_sigv4_and_no_hardcoded_secrets():
    import httpx
    auth = sigv4_auth("eu-central-1")
    req = httpx.Request("POST", "https://gw.gateway.bedrock-agentcore.eu-central-1.amazonaws.com/mcp", json={"jsonrpc": "2.0"})
    signed = next(auth.auth_flow(req))
    assert signed.headers["authorization"].startswith("AWS4-HMAC-SHA256") and "bedrock-agentcore" in signed.headers["authorization"]
    src = open("app/tools/gateway.py").read()
    assert "AKIA" not in src and not re.search(r"https?://", src)
