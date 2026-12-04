"""Expõe as funções de negócio ao LangChain. Cada tool: schema Pydantic, timeout, erros sanitizados."""
from __future__ import annotations

import concurrent.futures as cf
import logging
import time
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import ValidationError

from app.config import Settings, get_settings
from app.models import KnowledgeQuery, MetricsQuery, QualityQuery
from app.tools.data_quality import QualityRepository, get_data_quality_status_impl
from app.tools.knowledge import KnowledgeBackend, search_internal_knowledge_impl
from app.tools.metrics import MetricsRepository, get_campaign_metrics_impl

log = logging.getLogger("agent.tools")
TOOL_NAMES = ("search_internal_knowledge", "get_campaign_metrics", "get_data_quality_status")
_POOL = cf.ThreadPoolExecutor(max_workers=4, thread_name_prefix="tool")


def run_guarded(name: str, fn, timeout: float) -> dict[str, Any]:
    """Executa com timeout. Nunca lança: erros viram {"error": ...} sem detalhes internos."""
    t0 = time.perf_counter()
    fut = _POOL.submit(fn)
    try:
        out = fut.result(timeout=timeout)
        status = "ok"
    except cf.TimeoutError:
        out, status = {"error": "timeout", "message": f"{name} exceeded {timeout:g}s"}, "timeout"
    except ValueError as exc:                       # validação de negócio: o modelo pode corrigir
        out, status = {"error": "invalid_input", "message": str(exc)[:300]}, "invalid"
    except Exception as exc:                        # dependência falhou: sem stack trace nem segredos
        log.exception("tool failed: %s", name)
        out, status = {"error": "tool_failed", "message": type(exc).__name__}, "failed"
    log.info("tool_call", extra={"tool": name, "status": status, "ms": int((time.perf_counter() - t0) * 1000)})
    return out


def _validation_message(exc: ValidationError) -> str:
    return "Invalid input: " + "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())[:400]


def build_tools(settings: Settings | None = None, *, knowledge_backend: KnowledgeBackend | None = None,
                metrics_repo: MetricsRepository | None = None, quality_repo: QualityRepository | None = None
                ) -> list[BaseTool]:
    s = settings or get_settings()
    t = s.tool_timeout_seconds

    def search_internal_knowledge(query: str) -> dict[str, Any]:
        """Search internal documentation: metric definitions (CPC, CTR, CR, ROAS), provider notes, runbooks and the
        investigation workflow. Use for definitions and procedures, never for current numbers."""
        return run_guarded("search_internal_knowledge",
                           lambda: search_internal_knowledge_impl(KnowledgeQuery(query=query), knowledge_backend), t)

    def get_campaign_metrics(provider: str, metric: str, start_date: str, end_date: str) -> dict[str, Any]:
        """Get a campaign metric from the published analytics data, with a comparison against the previous 7 days.
        Use for any current or historical number: spend, impressions, clicks, conversions, cpc, ctr, cr, roas."""
        def go():
            q = MetricsQuery(provider=provider, metric=metric, start_date=start_date, end_date=end_date)
            return get_campaign_metrics_impl(q, metrics_repo, s)
        return run_guarded("get_campaign_metrics", go, t)

    def get_data_quality_status(provider: str, date: str) -> dict[str, Any]:
        """Get the Data Quality status (PASS/WARN/FAIL) and the individual checks for a provider and day.
        Call before saying that numbers can be trusted."""
        return run_guarded("get_data_quality_status",
                           lambda: get_data_quality_status_impl(QualityQuery(provider=provider, date=date), quality_repo), t)

    specs = [(search_internal_knowledge, KnowledgeQuery), (get_campaign_metrics, MetricsQuery),
             (get_data_quality_status, QualityQuery)]
    return [StructuredTool.from_function(func=f, name=f.__name__, description=f.__doc__.strip(), args_schema=m,
                                         handle_validation_error=_validation_message_handler)
            for f, m in specs]


def _validation_message_handler(exc: ValidationError) -> str:
    return _validation_message(exc)
