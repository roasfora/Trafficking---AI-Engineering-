"""Apaga SÓ os recursos que este projeto criou e registou em .deploy_state.json. Plan por omissão.

    python scripts/cleanup.py            # lista o que apagaria
    python scripts/cleanup.py --apply    # apaga após confirmação escrita
Não toca em: roles IAM, buckets que não criámos, recursos sem registo, nem noutros projetos.
"""
import sys

from _common import STATE, load_state

from app.config import get_settings

s, state = get_settings(), load_state()
plan = []
if state.get("agent_runtime_id"):
    plan.append(("AgentCore Runtime", state["agent_runtime_id"]))
if state.get("memory_id"):
    plan.append(("AgentCore Memory", state["memory_id"]))
if state.get("deploy_bucket") and state.get("deploy_key"):
    plan.append(("S3 object (zip do deployment)", f"s3://{state['deploy_bucket']}/{state['deploy_key']}"))
if state.get("kb_data_source_id") and state.get("kb_id"):
    plan.append(("KB data source", f"{state['kb_id']}/{state['kb_data_source_id']}"))
if state.get("kb_id"):
    plan.append(("Managed Knowledge Base", state["kb_id"]))
if not plan:
    raise SystemExit(f"Nada registado em {STATE.name}: nada a apagar.")
print("Recursos registados por este projeto:")
for kind, ident in plan:
    print(f"  - {kind}: {ident}")
print("Não são apagados: IAM roles, buckets (deploy e documentos da KB), log groups, Transaction Search, configurações de Evaluations (rever na consola).")
for k in ("manual_iam_roles", "kb_bucket", "deploy_bucket"):
    if state.get(k):
        print(f"  (manual) {k}: {state[k]}")
if "--apply" not in sys.argv:
    raise SystemExit("Nada foi apagado (usar --apply).")
if input("Escrever 'delete' para confirmar: ").strip() != "delete":
    raise SystemExit("Cancelado.")
import boto3  # noqa: E402

ctl = boto3.client("bedrock-agentcore-control", region_name=s.aws_region)
agent = boto3.client("bedrock-agent", region_name=s.aws_region)
for kind, ident in plan:
    try:
        if kind == "AgentCore Runtime":
            ctl.delete_agent_runtime(agentRuntimeId=ident)
        elif kind == "AgentCore Memory":
            ctl.delete_memory(memoryId=ident)
        elif kind.startswith("S3"):
            bucket, key = ident[5:].split("/", 1)
            boto3.client("s3", region_name=s.aws_region).delete_object(Bucket=bucket, Key=key)
        elif kind == "KB data source":
            kb, ds = ident.split("/")
            agent.delete_data_source(knowledgeBaseId=kb, dataSourceId=ds)
        else:
            agent.delete_knowledge_base(knowledgeBaseId=ident)
        print("apagado:", kind, ident)
    except Exception as e:                                  # noqa: BLE001
        print("ERRO:", kind, ident, type(e).__name__, "(verificar na consola)")
STATE.unlink(missing_ok=True)
