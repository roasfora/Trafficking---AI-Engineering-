"""Carrega knowledge/ para o S3. Dry-run por omissão.

    python scripts/upload_knowledge.py            # mostra o que faria
    python scripts/upload_knowledge.py --apply    # escreve em s3://$KB_BUCKET (bucket já existente, mesma região da KB)
"""
import sys

from _common import ROOT, need

from app.config import get_settings

s = get_settings()
need(KB_BUCKET=s.kb_bucket)
files = sorted(p for p in (ROOT / "knowledge").rglob("*") if p.is_file() and p.suffix in (".md", ".json"))
apply = "--apply" in sys.argv
if apply:
    import boto3
    s3 = boto3.client("s3", region_name=s.aws_region)
for f in files:
    key = f.relative_to(ROOT / "knowledge").as_posix()
    print(("upload  " if apply else "dry-run ") + f"s3://{s.kb_bucket}/{key}")
    if apply:
        s3.upload_file(str(f), s.kb_bucket, key)
print(f"{len(files)} ficheiros" + ("" if apply else " — nada foi carregado (usar --apply)"))
