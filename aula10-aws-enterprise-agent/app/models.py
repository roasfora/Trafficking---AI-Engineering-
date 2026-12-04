"""Contratos de entrada e saída. Validação com Pydantic = primeira barreira (allowlists, datas, limites)."""
from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Provider = Literal["erobella", "trafficjunky", "voluum"]
Metric = Literal["spend", "impressions", "clicks", "conversions", "cpc", "ctr", "cr", "roas"]
MAX_RANGE_DAYS = 31


class KnowledgeQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=3, max_length=500, description="Natural-language question about internal definitions, "
                       "providers or runbooks.")

    @field_validator("query")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()


class MetricsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Provider | Literal["all"] = Field(description="erobella, trafficjunky, voluum or all")
    metric: Metric = Field(description="spend, impressions, clicks, conversions, cpc, ctr, cr or roas")
    start_date: dt.date = Field(description="YYYY-MM-DD (Europe/Lisbon day)")
    end_date: dt.date = Field(description="YYYY-MM-DD (Europe/Lisbon day)")

    @model_validator(mode="after")
    def _range(self):
        if self.end_date < self.start_date:
            raise ValueError("end_date is before start_date")
        if (self.end_date - self.start_date).days + 1 > MAX_RANGE_DAYS:
            raise ValueError(f"date range is limited to {MAX_RANGE_DAYS} days")
        return self


class QualityQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Provider = Field(description="erobella, trafficjunky or voluum")
    date: dt.date = Field(description="YYYY-MM-DD, the day the data refers to")


class ToolCallRecord(BaseModel):
    name: str
    args: dict[str, Any] = {}
    status: Literal["ok", "error"] = "ok"


class AgentResult(BaseModel):
    answer: str
    session_id: str
    tool_calls: list[ToolCallRecord] = []
    sources: list[str] = []
    evidence: list[dict[str, Any]] = []        # saídas das tools desta resposta (para avaliação/auditoria)
    model_calls: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int = 0
    model_backend: str = ""
    stopped_reason: Literal["end", "iteration_limit", "timeout", "error"] = "end"


class RuntimeRequest(BaseModel):
    """Payload aceite pelo entrypoint do AgentCore Runtime."""
    model_config = ConfigDict(extra="forbid")
    prompt: str = Field(min_length=1, max_length=2000)
    session_id: str | None = Field(default=None, min_length=1, max_length=128)
    actor_id: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.@-]+$")

    @field_validator("prompt")
    @classmethod
    def _strip(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("prompt vazio")
        return v.strip()
