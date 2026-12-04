"""StartIngestionJob na KB (a KB não observa o bucket). Sem --apply só mostra o pedido.

    python scripts/sync_knowledge_base.py [--apply]
"""
import sys
import time

from _common import need

from app.config import get_settings

s = get_settings()
need(KB_ID=s.kb_id, KB_DATA_SOURCE_ID=s.kb_data_source_id)
req = {"knowledgeBaseId": s.kb_id, "dataSourceId": s.kb_data_source_id, "description": "sync from scripts/sync_knowledge_base.py"}
print("start_ingestion_job", req)
if "--apply" not in sys.argv:
    raise SystemExit("Nada foi executado (usar --apply).")
import boto3  # noqa: E402

agent = boto3.client("bedrock-agent", region_name=s.aws_region)
job = agent.start_ingestion_job(**req)["ingestionJob"]
while job["status"] in ("STARTING", "IN_PROGRESS"):
    time.sleep(5)
    job = agent.get_ingestion_job(knowledgeBaseId=s.kb_id, dataSourceId=s.kb_data_source_id,
                                  ingestionJobId=job["ingestionJobId"])["ingestionJob"]
print(job["status"], job.get("statistics"))
raise SystemExit(0 if job["status"] == "COMPLETE" else f"ingestion falhou: {job.get('failureReasons')}")
