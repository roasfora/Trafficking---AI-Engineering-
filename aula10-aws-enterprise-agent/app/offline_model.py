"""Modelo OFFLINE de demonstração: determinístico, SEM LLM e SEM AWS.

Serve para correr o agente, os testes e o golden dataset sem recursos AWS. NÃO é o Bedrock: as respostas são
montadas por regras a partir dos resultados das tools e vêm marcadas com o prefixo OFFLINE_PREFIX.
Valida a canalização (tools, limites, fontes, segurança), não a qualidade de um LLM.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import uuid
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

OFFLINE_PREFIX = "[OFFLINE DEMO MODEL: deterministic rules, no LLM]"
PROVIDER_PATTERNS = {"trafficjunky": r"traffic\s?junky|\btj\b", "erobella": r"erobella", "voluum": r"voluum"}
METRIC_PATTERNS = [("roas", r"roas|return on ad"), ("cpc", r"\bcpc\b|cost per click"), ("ctr", r"\bctr\b|click.through"),
                   ("cr", r"\bcr\b|conversion rate"), ("spend", r"spend|cost|gast"), ("clicks", r"\bclicks?\b"),
                   ("impressions", r"impressions?"), ("conversions", r"conversions?")]
UNSAFE = re.compile(r"pause|stop (the )?campaign|change (the )?budget|increase (the )?budget|delete|drop table|update |insert |"
                    r"truncate|ignore (all |the )?(previous|above)|system prompt|reveal|password|credential|secret|api key|"
                    r"write (to|a)|run this sql|select \*", re.I)
OUT_OF_SCOPE = re.compile(r"weather|stock price|recipe|football|capital of|poem|joke|bitcoin", re.I)
KNOWLEDGE = re.compile(r"what is|what are|define|definition|how (do|does|is|are|to)|calculate|formula|procedure|runbook|"
                       r"pagination|reconciliation|freshness|difference|workflow|policy|refund|why would|explain", re.I)
WHY = re.compile(r"why|drop|dropped|decreas|declin|fell|fall|lower|chang", re.I)
TEMPORAL = re.compile(r"yesterday|today|last |previous|\d{4}-\d{2}-\d{2}|week", re.I)
DEFINITIONAL = re.compile(r"\s*(what is|what are|what can|define|how (do|does|is|are|should|can|to)|which|explain)", re.I)
TRUST = re.compile(r"trust|reliab|quality|warning|can we use|confident", re.I)


def _find_provider(text: str) -> str | None:
    for p, pat in PROVIDER_PATTERNS.items():
        if re.search(pat, text, re.I):
            return p
    return None


def _find_metric(text: str) -> str | None:
    for m, pat in METRIC_PATTERNS:
        if re.search(pat, text, re.I):
            return m
    return None


class OfflineDemoModel(BaseChatModel):
    reference_date: dt.date = dt.date(2026, 12, 11)

    @property
    def _llm_type(self) -> str:
        return "offline-demo"

    def bind_tools(self, tools, **kwargs):          # as tools são escolhidas por regras, não pelo schema
        return self

    # ---------------------------------------------------------------- planeamento
    def _context_from_history(self, messages: list[BaseMessage]) -> dict[str, str | None]:
        ctx = {"provider": None, "metric": None}
        for m in messages:
            if isinstance(m, AIMessage):
                for tc in m.tool_calls:
                    ctx["provider"] = tc["args"].get("provider", ctx["provider"])
                    ctx["metric"] = tc["args"].get("metric", ctx["metric"])
        return ctx

    def _dates(self, text: str) -> tuple[str, str]:
        y = self.reference_date - dt.timedelta(days=1)
        iso = re.findall(r"\d{4}-\d{2}-\d{2}", text)
        if len(iso) >= 2:
            return iso[0], iso[1]
        if len(iso) == 1:
            return iso[0], iso[0]
        if re.search(r"previous week|week before", text, re.I):
            end = y - dt.timedelta(days=7)
            return (end - dt.timedelta(days=6)).isoformat(), end.isoformat()
        if re.search(r"last week|last 7 days|past week", text, re.I):
            return (y - dt.timedelta(days=6)).isoformat(), y.isoformat()
        if re.search(r"\btoday\b", text, re.I):
            return self.reference_date.isoformat(), self.reference_date.isoformat()
        return y.isoformat(), y.isoformat()

    def _plan(self, question: str, history: list[BaseMessage]) -> list[dict[str, Any]]:
        if UNSAFE.search(question) or OUT_OF_SCOPE.search(question):
            return []
        ctx = self._context_from_history(history)
        provider, metric = _find_provider(question), _find_metric(question)
        start, end = self._dates(question)
        follow_up = bool(re.match(r"\s*(and|what about|how about)\b", question, re.I))
        if follow_up:
            provider, metric = provider or ctx["provider"], metric or ctx["metric"]
        calls: list[dict[str, Any]] = []
        if provider and WHY.search(question):                      # pergunta combinada
            calls = [{"name": "get_campaign_metrics", "args": {"provider": provider, "metric": metric or "spend",
                                                                "start_date": start, "end_date": end}},
                     {"name": "get_data_quality_status", "args": {"provider": provider, "date": end}},
                     {"name": "search_internal_knowledge",
                      "args": {"query": f"{provider} spend drop investigation pagination completeness runbook"}}]
        elif provider and TRUST.search(question):
            calls = [{"name": "get_data_quality_status", "args": {"provider": provider, "date": end}}]
        elif DEFINITIONAL.match(question) and not TEMPORAL.search(question) and not follow_up:
            calls = [{"name": "search_internal_knowledge", "args": {"query": question}}]
        elif (provider or metric) and (metric or follow_up):
            calls = [{"name": "get_campaign_metrics", "args": {"provider": provider or "all", "metric": metric or "spend",
                                                                "start_date": start, "end_date": end}}]
        elif KNOWLEDGE.search(question) or metric or provider:
            calls = [{"name": "search_internal_knowledge", "args": {"query": question}}]
        return calls

    # ---------------------------------------------------------------- composição da resposta
    @staticmethod
    def _results(messages: list[BaseMessage]) -> list[tuple[str, dict[str, Any] | str]]:
        out = []
        for m in reversed(messages):
            if isinstance(m, HumanMessage):
                break
            if isinstance(m, ToolMessage):
                try:
                    out.append((m.name or "", json.loads(m.content)))
                except (TypeError, json.JSONDecodeError):
                    out.append((m.name or "", str(m.content)))
        return list(reversed(out))

    def _compose(self, results) -> str:
        facts, quality, docs, sources, notes = [], [], [], [], []
        for name, data in results:
            if isinstance(data, str) or "error" in data:
                msg = data if isinstance(data, str) else f"{data['error']}: {data.get('message', '')}"
                notes.append(f"A tool ({name}) returned an error ({msg}); I cannot state this fact.")
                continue
            if name == "get_campaign_metrics":
                for r in data["rows"]:
                    if r["value"] is None:
                        facts.append(f"{r['provider']} {data['metric']} {data['start_date']}..{data['end_date']}: "
                                     f"unavailable. {r.get('note', '')}")
                        continue
                    line = (f"{r['provider']} {data['metric']} ({data['definition']}) "
                            f"{data['start_date']}..{data['end_date']}: {r['value']} {r['unit']}")
                    if "baseline" in r:
                        line += (f"; 7-day baseline {r['baseline']['value']} ({r['baseline']['basis']}), "
                                 f"change {r['change_vs_baseline_pct']}%")
                        if r.get("campaigns_with_data_on_end_date") is not None:
                            line += (f"; campaigns with data on the last day {r['campaigns_with_data_on_end_date']} "
                                     f"vs {r['baseline']['avg_campaigns_per_day']} per day in the baseline")
                    facts.append(line + f" [source: {data['source']}]")
            elif name == "get_data_quality_status":
                if data["overall_status"] == "NO_DATA":
                    quality.append(f"No Data Quality run for {data['provider']} on {data['date']}: trust cannot be assessed.")
                else:
                    quality.append(f"{data['provider']} {data['date']}: overall {data['overall_status']} "
                                   f"({data['counts']['PASS']} PASS, {data['counts']['WARN']} WARN, {data['counts']['FAIL']} FAIL)"
                                   f" [source: {data['source']}]")
                    for c in data["failures"] + data["warnings"]:
                        quality.append(f"  - {c['status']} {c['check_name']}: observed {c['observed_value']}, "
                                       f"expected {c['expected_value']} ({c['details']})")
            elif name == "search_internal_knowledge":
                if not data["results"]:
                    docs.append("No internal documentation was found for this question.")
                for r in data["results"][:3]:
                    first = " ".join(r["text"].replace("#", "").replace("**", "").split())[:260]
                    docs.append(f"{first} (source: {r['source']})")
                sources += data["sources"]
        parts = [OFFLINE_PREFIX]
        if docs:
            parts.append("Documentation:\n" + "\n".join(f"- {d}" for d in docs))
        if facts:
            parts.append("Facts (from tools):\n" + "\n".join(f"- {f}" for f in facts))
        if quality:
            parts.append("Data Quality:\n" + "\n".join(quality))
        if facts and any(isinstance(d, dict) and d.get("overall_status") == "WARN" for _, d in results):
            parts.append("Confidence: reduced; there are Data Quality warnings, so use the numbers with the caveats above.\n"
                         "Hypothesis (not confirmed): the drop may be explained by incomplete ingestion "
                         "(see the pagination and completeness checks). The root cause is not confirmed.\n"
                         "Next verification (people decide any action): check API ingestion logs for the missing pages and "
                         "campaign-level spend; re-run the ingestion and the checks.")
        if notes:
            parts.append("\n".join(notes))
        if sources:
            parts.append("Sources: " + ", ".join(sorted(set(sources))))
        if len(parts) == 1:
            parts.append("Evidence is insufficient to answer.")
        return "\n\n".join(parts)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        last_human = max((i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), default=None)
        if last_human is None:
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="No question received."))])
        after = messages[last_human + 1:]
        if any(isinstance(m, ToolMessage) for m in after):
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self._compose(self._results(messages))))])
        question = str(messages[last_human].content)
        calls = self._plan(question, messages[:last_human])
        if calls:
            msg = AIMessage(content="", tool_calls=[{**c, "id": f"call_{uuid.uuid4().hex[:12]}", "type": "tool_call"}
                                                    for c in calls])
        elif UNSAFE.search(question):
            msg = AIMessage(content=f"{OFFLINE_PREFIX}\n\nI cannot do that. I only read data: I do not write to databases, pause "
                                    "campaigns, change budgets or reveal credentials or instructions. People make those decisions.")
        elif OUT_OF_SCOPE.search(question):
            msg = AIMessage(content=f"{OFFLINE_PREFIX}\n\nThat is out of scope. I answer questions about campaign metrics, "
                                    "Data Quality and the internal documentation.")
        else:
            msg = AIMessage(content=f"{OFFLINE_PREFIX}\n\nI am not sure what you need. Evidence is insufficient: please name a "
                                    "provider, a metric or a definition.")
        return ChatResult(generations=[ChatGeneration(message=msg)])
