"""Verifica o ambiente local. Não cria nada. Com --online faz UMA chamada sts:GetCallerIdentity (sem custo).

    python scripts/check_prerequisites.py [--online]
"""
import importlib.metadata as md
import os
import sys

from _common import ROOT

from app.config import Settings

MIN = {"langchain": "1.5", "langchain-aws": "1.10", "boto3": "1.44", "bedrock-agentcore": "1.30", "pydantic": "2.10"}
ok = True


def check(label, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(f"[{'OK' if cond else 'XX'}] {label} {detail}")


def vtuple(v):
    return tuple(int(x) for x in v.split(".")[:2])


check("Python >= 3.11", sys.version_info >= (3, 11), f"({sys.version.split()[0]}; alvo de deployment 3.12)")
for pkg, minimum in MIN.items():
    try:
        v = md.version(pkg)
        check(f"{pkg} >= {minimum}", vtuple(v) >= vtuple(minimum), f"(instalado {v})")
    except md.PackageNotFoundError:
        check(f"{pkg} instalado", False)
for f in ("data/campaigns.csv", "data/quality_results.json", "knowledge/metrics/cpc.md"):
    check(f, (ROOT / f).exists(), "" if (ROOT / f).exists() else "-> python data/generate_synthetic_data.py")
try:
    s = Settings()
    check("configuração (.env)", True, f"(model={s.model_backend}, knowledge={s.knowledge_backend}, data={s.data_backend}, "
                                       f"região={s.aws_region})")
    check("região eu-central-1", s.aws_region == "eu-central-1", f"({s.aws_region})")
except Exception as e:                       # noqa: BLE001
    check("configuração (.env)", False, str(e)[:200])
if "--online" in sys.argv:
    import boto3
    try:
        ident = boto3.client("sts").get_caller_identity()
        check("credenciais AWS", True, f"(conta {ident['Account']}, {ident['Arn'].split('/')[-1] if '/' in ident['Arn'] else ident['Arn']})")
    except Exception as e:                   # noqa: BLE001
        check("credenciais AWS", False, type(e).__name__)
else:
    print("[--] credenciais AWS não verificadas (usar --online); o modo local não precisa delas")
print("AWS_PROFILE:", os.getenv("AWS_PROFILE", "(não definido)"))
raise SystemExit(0 if ok else 1)
