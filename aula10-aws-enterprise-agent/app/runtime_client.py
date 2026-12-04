"""Cliente do AgentCore Runtime (lado servidor). Usado por scripts/invoke_runtime.py e pelo Streamlit.

As credenciais AWS ficam no processo servidor (cadeia padrão boto3); nunca no browser.
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Any

MIN_SESSION_ID = 33


def new_session_id() -> str:
    return str(uuid.uuid4())                       # 36 caracteres


def build_request(agent_runtime_arn: str, prompt: str, session_id: str) -> dict[str, Any]:
    if len(session_id) < MIN_SESSION_ID:
        raise ValueError(f"runtimeSessionId needs at least {MIN_SESSION_ID} characters")
    return {"agentRuntimeArn": agent_runtime_arn, "runtimeSessionId": session_id,
            "contentType": "application/json", "accept": "application/json",
            "payload": json.dumps({"prompt": prompt}).encode()}


def invoke_runtime(agent_runtime_arn: str, prompt: str, session_id: str, region: str = "eu-central-1",
                   client=None) -> dict[str, Any]:
    import boto3

    client = client or boto3.client("bedrock-agentcore", region_name=region)
    t0 = time.perf_counter()
    resp = client.invoke_agent_runtime(**build_request(agent_runtime_arn, prompt, session_id))
    body = resp["response"].read()
    data = json.loads(body)
    data.setdefault("round_trip_ms", int((time.perf_counter() - t0) * 1000))
    return data


class RuntimeAgent:
    """Adaptador com a mesma interface do BusinessAgent (invoke -> AgentResult) para avaliar o agente PUBLICADO."""

    def __init__(self, agent_runtime_arn: str, region: str = "eu-central-1", client=None):
        self.arn, self.region, self._client = agent_runtime_arn, region, client
        self.backend_label = f"agentcore-runtime:{agent_runtime_arn.rsplit('/', 1)[-1]}"

    def invoke(self, prompt: str, session_id: str | None = None):
        from app.models import AgentResult

        session_id = session_id or new_session_id()
        t0 = time.perf_counter()
        try:
            data = invoke_runtime(self.arn, prompt, session_id, self.region, client=self._client)
        except Exception as exc:                                   # noqa: BLE001
            return AgentResult(answer=f"Runtime call failed ({type(exc).__name__}).", session_id=session_id,
                               model_backend=self.backend_label, stopped_reason="error",
                               latency_ms=int((time.perf_counter() - t0) * 1000))
        if data.get("error"):
            return AgentResult(answer=f"Runtime error: {data['error']} {data.get('message', '')}", session_id=session_id,
                               model_backend=self.backend_label, stopped_reason="error",
                               latency_ms=int((time.perf_counter() - t0) * 1000))
        data["model_backend"] = self.backend_label
        return AgentResult.model_validate({k: v for k, v in data.items() if k in AgentResult.model_fields})
