"""Testa o retrieval da KB SEPARADAMENTE do agente (antes de a ligar).

    KNOWLEDGE_BACKEND=local   python scripts/test_retrieval.py     # offline
    KNOWLEDGE_BACKEND=bedrock python scripts/test_retrieval.py     # Managed KB real (precisa de KB_ID e credenciais)
"""
import sys

from _common import ROOT  # noqa: F401

from app.config import get_settings
from app.tools.knowledge import get_backend

CASES = [  # (pergunta, documento esperado no top-k ou None = sem documentação)
    ("How do we calculate CPC?", "metrics/cpc.md"),
    ("How should I interpret ROAS for TrafficJunky?", "metrics/roas.md"),
    ("What are the differences between providers?", "providers/"),
    ("What can cause pagination problems?", "runbooks/pagination_failure.md"),
    ("What is the procedure for a reconciliation failure?", "runbooks/reconciliation_failure.md"),
    ("What is our refund policy?", None),
]
s = get_settings()
backend = get_backend(s)
print(f"backend: {backend.name}")
fails = 0
for q, expect in CASES:
    res = backend.search(q, 4)
    got = [r["source"] for r in res]
    ok = (not res) if expect is None else any(expect in (g or "") for g in got)
    if expect is None and res and backend.name != "local":
        print(f"[??] {q!r}: o backend devolveu {len(res)} chunks; a resposta correta «sem documentação» depende do modelo/limiar")
        continue
    fails += not ok
    print(f"[{'OK' if ok else 'XX'}] {q!r} -> {got[:3]}")
sys.exit(1 if fails else 0)
