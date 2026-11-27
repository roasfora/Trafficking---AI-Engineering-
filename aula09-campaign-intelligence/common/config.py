"""Configuracao: ambiente (DATABASE_URL...) + YAML (config/*.yaml). Lida em tempo de chamada, nao de import."""

from __future__ import annotations

import os
from datetime import date
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def database_url() -> str:
    return os.environ.get("DATABASE_URL", "postgresql://ci:ci@localhost:5437/ci")


def as_of_date() -> date:
    """O 'hoje' da PoC: o ultimo dia com dados. Fixo para a demo ser reprodutivel."""
    return date.fromisoformat(os.environ.get("AS_OF_DATE", "2026-11-20"))


def artifact_dir() -> Path:
    p = Path(os.environ.get("ARTIFACT_DIR", str(ROOT / "artifacts")))
    if not p.is_absolute():
        p = ROOT / p
    p.mkdir(parents=True, exist_ok=True)
    return p


@lru_cache(maxsize=None)
def _load(name: str) -> dict:
    with open(ROOT / "config" / name, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def model_config() -> dict:
    return _load("model_config.yaml")


def targets_config() -> dict:
    return _load("targets.yaml")
