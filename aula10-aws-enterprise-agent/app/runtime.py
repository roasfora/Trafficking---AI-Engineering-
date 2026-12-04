"""Entrypoint do AgentCore Runtime (agente LangChain nosso, empacotado por nós).

O SDK `BedrockAgentCoreApp` já serve /invocations (POST) e /ping (GET) na porta 8080: sem Flask/FastAPI extra.
  local:   python -m app.runtime            (servidor em :8080)
           curl -s localhost:8080/invocations -H 'content-type: application/json' -d '{"prompt":"What is CPC?"}'
  AWS:     scripts/deploy.py (plan por omissão) -> scripts/invoke_runtime.py
O Runtime isola cada sessão numa microVM; a memória da conversa (InMemorySaver) vive nessa sessão.
"""
from __future__ import annotations

import logging
from typing import Any

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from pydantic import ValidationError

from app.agent import configure_logging, get_agent
from app.models import RuntimeRequest

configure_logging(logging.INFO)
log = logging.getLogger("agent.runtime")
app = BedrockAgentCoreApp()


def handle(payload: dict[str, Any], session_id: str | None) -> dict[str, Any]:
    """Lógica testável sem servidor. Valida o payload; nunca devolve stack traces."""
    try:
        req = RuntimeRequest.model_validate(payload or {})
    except ValidationError as exc:
        return {"error": "invalid_request",
                "message": "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())[:300]}
    try:
        result = get_agent().invoke(req.prompt, session_id or req.session_id, req.actor_id)
    except ValueError as exc:
        return {"error": "invalid_request", "message": str(exc)[:200]}
    except Exception:
        log.exception("runtime failure")
        return {"error": "internal_error", "message": "The agent could not process the request."}
    return result.model_dump()


@app.entrypoint
def invoke(payload: dict[str, Any], context=None) -> dict[str, Any]:
    # o session id vem do header X-Amzn-Bedrock-AgentCore-Runtime-Session-Id (>= 33 caracteres), exposto em context
    return handle(payload, getattr(context, "session_id", None))


if __name__ == "__main__":
    app.run()
