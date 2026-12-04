import json
import os
import subprocess
import sys
import zipfile

import boto3
import deploy
import pytest
from botocore.validate import validate_parameters
from conftest import ROOT

from app.config import Settings
from app.runtime_client import build_request, new_session_id

R = "eu-central-1"


def check(service, op, params):
    validate_parameters(params, boto3.client(service, region_name=R).meta.service_model.operation_model(op).input_shape)


def run(script, *args, env=None):
    e = {**os.environ, **(env or {})}
    return subprocess.run([sys.executable, str(ROOT / "scripts" / script), *args], capture_output=True, text=True, env=e,
                          cwd=ROOT, timeout=60)


def test_runtime_requests_are_valid_for_the_installed_sdk():
    s = Settings(_env_file=None, bedrock_model_id="example-model-id", model_backend="bedrock")
    req = deploy.create_request("campaign_intelligence_runtime", "bkt", "aula10-enterprise-agent/deployment_package.zip",
                                "arn:aws:iam::111122223333:role/rt", "PYTHON_3_12", True, deploy.runtime_environment(s))
    check("bedrock-agentcore-control", "CreateAgentRuntime", req)
    upd = {k: v for k, v in req.items() if k != "agentRuntimeName"}
    check("bedrock-agentcore-control", "UpdateAgentRuntime", {"agentRuntimeId": "rt-123", **upd})
    assert req["agentRuntimeArtifact"]["codeConfiguration"]["entryPoint"] == ["opentelemetry-instrument", "main.py"]
    assert deploy.entry_point(False) == ["main.py"]


def test_invoke_runtime_request_and_session_rules():
    sid = new_session_id()
    req = build_request("arn:aws:bedrock-agentcore:eu-central-1:111122223333:runtime/campaign_intelligence_runtime-AbC", "What is CPC?", sid)
    check("bedrock-agentcore", "InvokeAgentRuntime", req)
    assert len(sid) >= 33 and json.loads(req["payload"]) == {"prompt": "What is CPC?"}
    with pytest.raises(ValueError):
        build_request("arn", "x", "short")


def test_kb_provisioning_requests_use_managed_kb():
    import provision_knowledge_base as p
    kb = p.kb_request("arn:aws:iam::111122223333:role/kb")
    assert kb["knowledgeBaseConfiguration"]["type"] == "MANAGED" and "storageConfiguration" not in kb
    check("bedrock-agent", "CreateKnowledgeBase", kb)
    ds = p.data_source_request("KB12345678", "bkt", "111122223333")
    check("bedrock-agent", "CreateDataSource", ds)
    assert ds["dataSourceConfiguration"]["type"] == "MANAGED_KNOWLEDGE_BASE_CONNECTOR"
    assert "s3Configuration" not in json.dumps(ds)


def test_package_layout_and_permissions(tmp_path, monkeypatch):
    monkeypatch.setattr(deploy, "BUILD", tmp_path)
    monkeypatch.setattr(deploy, "PACKAGE_DIR", tmp_path / "package")
    monkeypatch.setattr(deploy, "ZIP_PATH", tmp_path / "pkg.zip")
    deploy.copy_code()                                   # sem dependências (rápido, offline)
    z = deploy.make_zip()
    with zipfile.ZipFile(z) as zf:
        names = set(zf.namelist())
        assert {"main.py", "app/runtime.py", "app/agent.py", "data/campaigns.csv", "knowledge/metrics/cpc.md"} <= names
        assert not any("__pycache__" in n or n.endswith(".pyc") for n in names)
        assert not any(n.startswith(("scripts/", "tests/", ".env")) or n == ".env" for n in names)
        info = zf.getinfo("main.py")
        assert (info.external_attr >> 16) & 0o777 == 0o644 and (zf.getinfo("app/").external_attr >> 16) & 0o777 == 0o755
    assert z.stat().st_size < deploy.MAX_ZIP_MB * 1e6


def test_dependencies_come_from_pyproject():
    deps = deploy.dependencies(False)
    assert any(d.startswith("langchain-aws") for d in deps) and not any("opentelemetry" in d for d in deps)
    assert any("opentelemetry" in d for d in deploy.dependencies(True))
    assert not any(d.startswith(("streamlit", "pytest")) for d in deps)


def test_deploy_plan_is_dry_and_blocks_apply_without_config():
    out = run("deploy.py", env={"MODEL_BACKEND": "offline", "RUNTIME_ROLE_ARN": "", "DEPLOY_BUCKET": ""})
    assert out.returncode == 1 and "PLAN" in out.stdout and "falta RUNTIME_ROLE_ARN" in out.stdout
    out = run("deploy.py", "--apply", env={"RUNTIME_ROLE_ARN": "", "DEPLOY_BUCKET": ""})
    assert out.returncode == 1 and "Traceback" not in out.stderr


def test_scripts_do_nothing_without_apply():
    env = {"KB_BUCKET": "b", "KB_ID": "KB12345678", "KB_DATA_SOURCE_ID": "DS12345678", "KB_ROLE_ARN": "arn:aws:iam::111122223333:role/kb"}
    for s in ("upload_knowledge.py", "sync_knowledge_base.py", "provision_knowledge_base.py"):
        out = run(s, env=env)
        assert "usar --apply" in out.stdout + out.stderr or "Nada foi" in out.stdout + out.stderr, s
        assert "Traceback" not in out.stderr, s


def test_cleanup_only_acts_on_registered_resources(tmp_path, monkeypatch):
    out = run("cleanup.py", env={"AULA10_STATE_FILE": str(tmp_path / "nao_existe.json")})
    assert out.returncode != 0 and "Nada registado" in out.stdout + out.stderr


def test_check_prerequisites_runs_offline():
    out = run("check_prerequisites.py")
    assert out.returncode == 0 and "[OK] langchain-aws" in out.stdout and "não verificadas" in out.stdout


def test_retrieval_script_offline_passes():
    out = run("test_retrieval.py")
    assert out.returncode == 0, out.stdout + out.stderr


def test_observability_env_and_entrypoint(monkeypatch):
    s = Settings(_env_file=None, bedrock_model_id="x", model_backend="bedrock")
    monkeypatch.delenv("ENABLE_OBSERVABILITY", raising=False)
    assert "ENABLE_OBSERVABILITY" not in deploy.runtime_environment(s)
    monkeypatch.setenv("ENABLE_OBSERVABILITY", "true")
    env = deploy.runtime_environment(s)
    assert env["ENABLE_OBSERVABILITY"] == "true" and env["AWS_GENAI_CONTENT_EXTRACTION_OPT_OUT"] == "true"
    assert any("openinference" in d for d in deploy.dependencies(True))
