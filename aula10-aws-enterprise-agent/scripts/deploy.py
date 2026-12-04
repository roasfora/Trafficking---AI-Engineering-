"""Deployment do agente LangChain no AgentCore Runtime (direct code deployment: zip em S3).

    python scripts/deploy.py                    # PLAN: valida ficheiros, mostra recursos, permissões e custos. Não cria nada.
    python scripts/deploy.py --build-only       # constrói build/deployment_package.zip (sem AWS)
    python scripts/deploy.py --apply            # CRIA/ATUALIZA recursos (faturáveis). Pede confirmação escrita.

Não cria roles IAM nem o bucket: RUNTIME_ROLE_ARN e DEPLOY_BUCKET têm de existir (infrastructure/iam/, docs/AWS_DEPLOYMENT.md).
Estado em .deploy_state.json (usado pelo cleanup.py). A criação real não foi testada sem credenciais.
"""
from __future__ import annotations

import hashlib
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import time
import tomllib
import zipfile

from _common import ROOT, load_state, save_state

from app.config import get_settings

BUILD = ROOT / "build"
PACKAGE_DIR, ZIP_PATH = BUILD / "package", BUILD / "deployment_package.zip"
RUNTIME_PY = {"PYTHON_3_11": "3.11", "PYTHON_3_12": "3.12", "PYTHON_3_13": "3.13"}
CODE_DIRS = ["app", "data", "knowledge"]
CODE_FILES = ["main.py"]
MAX_ZIP_MB = 250                                     # limite documentado (zip) do direct code deployment


def dependencies(observability: bool) -> list[str]:
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    deps = list(cfg["dependencies"])
    if observability:
        deps += cfg["optional-dependencies"]["observability"]
    return deps


def install_dependencies(deps: list[str], py: str) -> None:
    """Rodas linux/arm64 (arquitetura por omissão do Runtime), só binários."""
    if PACKAGE_DIR.exists():
        shutil.rmtree(PACKAGE_DIR)
    PACKAGE_DIR.mkdir(parents=True)
    cmd = [sys.executable, "-m", "pip", "install", "--quiet", "--target", str(PACKAGE_DIR), "--platform", "manylinux2014_aarch64",
           "--implementation", "cp", "--python-version", py, "--only-binary=:all:", *deps]
    subprocess.run(cmd, check=True)


def copy_code() -> None:
    PACKAGE_DIR.mkdir(parents=True, exist_ok=True)
    for f in CODE_FILES:
        shutil.copy2(ROOT / f, PACKAGE_DIR / f)
    for d in CODE_DIRS:
        shutil.copytree(ROOT / d, PACKAGE_DIR / d, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))


def make_zip() -> pathlib.Path:
    ZIP_PATH.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(PACKAGE_DIR.rglob("*")):
            if "__pycache__" in p.parts or p.suffix == ".pyc":
                continue
            rel = p.relative_to(PACKAGE_DIR).as_posix()
            info = zipfile.ZipInfo(rel + ("/" if p.is_dir() else ""), date_time=(2026, 1, 1, 0, 0, 0))
            info.external_attr = ((stat.S_IFDIR | 0o755) if p.is_dir() else (stat.S_IFREG | 0o644)) << 16    # 755 dirs, 644 files
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, b"" if p.is_dir() else p.read_bytes())
    return ZIP_PATH


def entry_point(observability: bool) -> list[str]:
    return ["opentelemetry-instrument", "main.py"] if observability else ["main.py"]


def runtime_environment(s) -> dict[str, str]:
    env = {"AWS_REGION": s.aws_region, "MODEL_BACKEND": "bedrock", "BEDROCK_MODEL_ID": s.bedrock_model_id,
           "KNOWLEDGE_BACKEND": s.knowledge_backend, "DATA_BACKEND": "synthetic",
           "REFERENCE_DATE": s.reference_date.isoformat(), "MAX_ITERATIONS": str(s.max_iterations)}
    if os.getenv("ENABLE_OBSERVABILITY", "false").lower() == "true":
        env.update(ENABLE_OBSERVABILITY="true", AWS_GENAI_CONTENT_EXTRACTION_OPT_OUT="true",      # payloads nos spans (Evaluations)
                   AGENT_OBSERVABILITY_ENABLED="true", OTEL_PYTHON_DISTRO="aws_distro", OTEL_PYTHON_CONFIGURATOR="aws_configurator",
                   OTEL_EXPORTER_OTLP_PROTOCOL="http/protobuf", OTEL_TRACES_EXPORTER="otlp")   # variáveis OTEL da doc AgentCore
    if s.memory_id:
        env["MEMORY_ID"] = s.memory_id
    if s.knowledge_backend == "bedrock":
        env["KB_ID"] = s.kb_id
    if s.knowledge_backend == "gateway":
        env.update(GATEWAY_URL=s.gateway_url, GATEWAY_KB_TOOL=s.gateway_kb_tool)
    return env


def create_request(name: str, bucket: str, key: str, role_arn: str, py_enum: str, observability: bool, env: dict) -> dict:
    return {"agentRuntimeName": name,
            "agentRuntimeArtifact": {"codeConfiguration": {"code": {"s3": {"bucket": bucket, "prefix": key}},
                                                           "runtime": py_enum, "entryPoint": entry_point(observability)}},
            "roleArn": role_arn, "networkConfiguration": {"networkMode": "PUBLIC"},
            "protocolConfiguration": {"serverProtocol": "HTTP"}, "environmentVariables": env,
            "description": "Aula 10 — LangChain BI agent on AgentCore Runtime"}


def main() -> int:
    s = get_settings()
    obs = os.getenv("ENABLE_OBSERVABILITY", "false").lower() == "true"
    py_enum = os.getenv("RUNTIME_PYTHON", "PYTHON_3_12")
    name, role, bucket = os.getenv("RUNTIME_NAME", "campaign_intelligence_runtime"), os.getenv("RUNTIME_ROLE_ARN", ""), os.getenv("DEPLOY_BUCKET", "")
    key = "aula10-enterprise-agent/deployment_package.zip"
    if py_enum not in RUNTIME_PY:
        raise SystemExit(f"RUNTIME_PYTHON inválido: {py_enum}")

    if "--build-only" in sys.argv:
        install_dependencies(dependencies(obs), RUNTIME_PY[py_enum])
        copy_code()
        z = make_zip()
        print(f"{z} ({z.stat().st_size / 1e6:.1f} MB; limite {MAX_ZIP_MB} MB)")
        return 0

    problems = [f"falta {f}" for f in ("data/campaigns.csv", "data/quality_results.json", "main.py", "app/runtime.py") if not (ROOT / f).exists()]
    problems += [f"falta {k} no .env" for k, v in {"RUNTIME_ROLE_ARN": role, "DEPLOY_BUCKET": bucket, "BEDROCK_MODEL_ID": s.bedrock_model_id}.items() if not v]
    print("PLAN — nada é criado sem --apply\n"
          f"  região:            {s.aws_region}\n  runtime:           {name} ({py_enum}, arm64, PUBLIC, protocolo HTTP)\n"
          f"  artefacto:         s3://{bucket or '<DEPLOY_BUCKET>'}/{key} (zip construído localmente)\n"
          f"  entryPoint:        {entry_point(obs)}  (observabilidade {'ligada' if obs else 'desligada'})\n"
          f"  execution role:    {role or '<RUNTIME_ROLE_ARN>'}  (infrastructure/iam/)\n"
          f"  env no Runtime:    {sorted(runtime_environment(s))}\n"
          "  permissões do utilizador: s3:PutObject no bucket, bedrock-agentcore:CreateAgentRuntime/UpdateAgentRuntime/GetAgentRuntime, iam:PassRole na role\n"
          "  custos: Runtime (CPU/memória por sessão), inferência Bedrock, CloudWatch, S3 (docs/COSTS_AND_CLEANUP.md)")
    for p in problems:
        print("  [XX]", p)
    if "--apply" not in sys.argv:
        print("Plan concluído. Usar --apply para criar." if not problems else "Corrigir os problemas antes de --apply.")
        return 1 if problems else 0
    if problems:
        return 1
    if input(f"Escrever 'deploy {name}' para confirmar a criação de recursos faturáveis: ").strip() != f"deploy {name}":
        print("Cancelado.")
        return 1

    import boto3
    install_dependencies(dependencies(obs), RUNTIME_PY[py_enum])
    copy_code()
    z = make_zip()
    if z.stat().st_size > MAX_ZIP_MB * 1e6:
        raise SystemExit(f"zip demasiado grande: {z.stat().st_size / 1e6:.0f} MB")
    boto3.client("s3", region_name=s.aws_region).upload_file(str(z), bucket, key)
    save_state({"deploy_bucket": bucket, "deploy_key": key, "zip_sha256": hashlib.sha256(z.read_bytes()).hexdigest()})
    ctl = boto3.client("bedrock-agentcore-control", region_name=s.aws_region)
    req = create_request(name, bucket, key, role, py_enum, obs, runtime_environment(s))
    state = load_state()
    if state.get("agent_runtime_id"):
        rid = state["agent_runtime_id"]
        upd = {k: v for k, v in req.items() if k != "agentRuntimeName"}
        ctl.update_agent_runtime(agentRuntimeId=rid, **upd)
        arn = state["agent_runtime_arn"]
    else:
        out = ctl.create_agent_runtime(**req)
        rid, arn = out["agentRuntimeId"], out["agentRuntimeArn"]
        save_state({"agent_runtime_id": rid, "agent_runtime_arn": arn, "agent_runtime_name": name})
    while (status := ctl.get_agent_runtime(agentRuntimeId=rid)["status"]) not in ("READY", "CREATE_FAILED", "UPDATE_FAILED"):
        time.sleep(10)
    print(f"status={status}\nAGENT_RUNTIME_ARN={arn}\n-> python scripts/invoke_runtime.py \"What is CPC?\"")
    return 0 if status == "READY" else 1


if __name__ == "__main__":
    raise SystemExit(main())
