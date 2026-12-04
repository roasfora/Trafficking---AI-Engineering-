"""Cria a Managed Knowledge Base + data source S3 + 1.ª ingestão. PLAN por omissão; só cria com --apply.

    python scripts/provision_knowledge_base.py            # plano
    python scripts/provision_knowledge_base.py --apply    # cria recursos faturáveis (KB Managed)

Pré-requisitos (não criados aqui): bucket S3 com os documentos (scripts/upload_knowledge.py) e uma service role da KB
(KB_ROLE_ARN; a consola cria-a em «Create and use a new service role»). Os IDs reais ficam em .deploy_state.json.
Os pedidos estão validados contra o botocore (tests/test_scripts.py); a criação real **não foi testada** sem credenciais.
"""
import os
import sys
import time

from _common import need, save_state

from app.config import get_settings

NAME = os.getenv("KB_NAME", "aula10-enterprise-agent-kb")


def kb_request(role_arn: str) -> dict:
    return {"name": NAME, "description": "Aula 10 — internal docs (synthetic)", "roleArn": role_arn,
            "knowledgeBaseConfiguration": {"type": "MANAGED",
                                           "managedKnowledgeBaseConfiguration": {"embeddingModelType": "MANAGED"}}}


def data_source_request(kb_id: str, bucket: str, account_id: str) -> dict:
    """Managed KB: conector gerido (NÃO o formato s3Configuration.bucketArn das KB com vector store)."""
    return {"knowledgeBaseId": kb_id, "name": "s3-docs",
            "dataSourceConfiguration": {"type": "MANAGED_KNOWLEDGE_BASE_CONNECTOR", "managedKnowledgeBaseConnectorConfiguration": {
                "connectorParameters": {"type": "S3", "version": "1",
                                        "connectionConfiguration": {"bucketName": bucket, "bucketOwnerAccountId": account_id}}}}}


if __name__ == "__main__":
    s = get_settings()
    role = os.getenv("KB_ROLE_ARN", "")
    need(KB_BUCKET=s.kb_bucket, KB_ROLE_ARN=role)
    print(f"PLAN · região {s.aws_region}\n  1. create_knowledge_base type=MANAGED name={NAME} role={role}\n"
          f"  2. create_data_source S3 s3://{s.kb_bucket}\n  3. start_ingestion_job (espera COMPLETE)\n"
          "  Custos: ingestão, armazenamento e queries da Managed KB (ver docs/COSTS_AND_CLEANUP.md).")
    if "--apply" not in sys.argv:
        raise SystemExit("Nada foi criado. Usar --apply para criar.")
    import boto3
    agent = boto3.client("bedrock-agent", region_name=s.aws_region)
    kb = agent.create_knowledge_base(**kb_request(role))["knowledgeBase"]
    save_state({"kb_id": kb["knowledgeBaseId"], "kb_name": NAME})
    print("KB_ID=" + kb["knowledgeBaseId"])
    while agent.get_knowledge_base(knowledgeBaseId=kb["knowledgeBaseId"])["knowledgeBase"]["status"] not in ("ACTIVE", "AVAILABLE", "FAILED"):
        time.sleep(5)
    account = boto3.client("sts").get_caller_identity()["Account"]
    ds = agent.create_data_source(**data_source_request(kb["knowledgeBaseId"], s.kb_bucket, account))["dataSource"]
    save_state({"kb_data_source_id": ds["dataSourceId"]})
    while agent.get_data_source(knowledgeBaseId=kb["knowledgeBaseId"], dataSourceId=ds["dataSourceId"])["dataSource"]["status"] not in ("AVAILABLE", "FAILED"):
        time.sleep(5)
    print("KB_DATA_SOURCE_ID=" + ds["dataSourceId"], "\n-> copiar para o .env e correr scripts/sync_knowledge_base.py --apply")
