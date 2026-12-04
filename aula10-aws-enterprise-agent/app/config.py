"""Configuração por ambiente. Sem credenciais nem model IDs no código."""
from __future__ import annotations

import datetime as dt
import pathlib
from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = pathlib.Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    aws_region: str = "eu-central-1"
    reference_date: dt.date = dt.date(2026, 12, 11)          # "hoje" da demo sintética

    model_backend: Literal["offline", "bedrock"] = "offline"
    bedrock_model_id: str = ""
    knowledge_backend: Literal["local", "bedrock", "gateway"] = "local"
    kb_id: str = ""
    kb_data_source_id: str = ""
    kb_bucket: str = ""
    gateway_url: str = ""
    gateway_kb_tool: str = "kb___Retrieve"
    data_backend: Literal["synthetic", "postgres"] = "synthetic"
    pg_dsn: str = ""
    agent_runtime_arn: str = ""
    memory_id: str = ""                # AgentCore Memory (vazio = histórico em RAM, por sessão)
    default_actor_id: str = "demo-user"

    max_iterations: int = Field(8, ge=1, le=25)
    agent_timeout_seconds: float = Field(90, gt=0)
    tool_timeout_seconds: float = Field(15, gt=0)
    max_range_days: int = 31
    baseline_days: int = 7
    max_prompt_chars: int = 2000

    data_dir: pathlib.Path = ROOT / "data"
    knowledge_dir: pathlib.Path = ROOT / "knowledge"

    @model_validator(mode="after")
    def _check(self):
        if self.model_backend == "bedrock" and not self.bedrock_model_id:
            raise ValueError("BEDROCK_MODEL_ID é obrigatório com MODEL_BACKEND=bedrock")
        if self.knowledge_backend == "bedrock" and not self.kb_id:
            raise ValueError("KB_ID é obrigatório com KNOWLEDGE_BACKEND=bedrock")
        if self.knowledge_backend == "gateway" and not self.gateway_url:
            raise ValueError("GATEWAY_URL é obrigatório com KNOWLEDGE_BACKEND=gateway")
        if self.data_backend == "postgres" and not self.pg_dsn:
            raise ValueError("PG_DSN é obrigatório com DATA_BACKEND=postgres")
        return self

    @property
    def yesterday(self) -> dt.date:
        return self.reference_date - dt.timedelta(days=1)


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
