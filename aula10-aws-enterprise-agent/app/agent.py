"""Agente LangChain: create_agent (LangGraph por baixo) + ChatBedrockConverse + 3 tools.

    python -m app.agent "What is CPC?"            # uma pergunta
    python -m app.agent                           # conversa interativa (sessão única)
    python -m app.agent --json "Why did TrafficJunky spend decrease?"

MODEL_BACKEND=offline (omissão): modelo de demonstração sem LLM nem AWS (resposta marcada).
MODEL_BACKEND=bedrock: ChatBedrockConverse; exige credenciais AWS e BEDROCK_MODEL_ID.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import logging
import sys
import time
import uuid
from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware, ToolCallLimitMiddleware
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphRecursionError

from app.config import Settings, get_settings
from app.models import AgentResult, ToolCallRecord
from app.prompts import build_system_prompt
from app.tools.registry import build_tools

log = logging.getLogger("agent")


class JsonFormatter(logging.Formatter):
    """Logs estruturados (uma linha JSON): é o que o CloudWatch indexa melhor."""
    EXTRA = ("tool", "status", "ms", "session_id", "model_calls", "tools", "stopped_reason")

    def format(self, record):
        d = {"ts": self.formatTime(record), "level": record.levelname, "logger": record.name, "msg": record.getMessage()}
        d.update({k: getattr(record, k) for k in self.EXTRA if hasattr(record, k)})
        if record.exc_info:                       # tipo e mensagem da exceção (logs do servidor, não vão para o utilizador)
            d["error"] = f"{record.exc_info[0].__name__}: {str(record.exc_info[1])[:500]}"
        return json.dumps(d, ensure_ascii=False)


def configure_logging(level: int = logging.INFO) -> None:
    root = logging.getLogger("agent")
    if not root.handlers:
        h = logging.StreamHandler(sys.stderr)
        h.setFormatter(JsonFormatter())
        root.addHandler(h)
    root.setLevel(level)
    root.propagate = False


def build_checkpointer(settings: Settings):
    """Histórico da conversa: AgentCore Memory (gerida, persiste entre invocações/reinícios) ou RAM (por processo)."""
    if settings.memory_id:
        from langgraph_checkpoint_aws import AgentCoreMemorySaver
        return AgentCoreMemorySaver(settings.memory_id, region_name=settings.aws_region)
    return InMemorySaver()


def build_model(settings: Settings) -> BaseChatModel:
    if settings.model_backend == "bedrock":
        from langchain_aws import ChatBedrockConverse
        return ChatBedrockConverse(model=settings.bedrock_model_id, region_name=settings.aws_region, temperature=0.0,
                                   max_tokens=1500, timeout=settings.agent_timeout_seconds)
    from app.offline_model import OfflineDemoModel
    return OfflineDemoModel(reference_date=settings.reference_date)


def _parse_json(content: Any) -> dict[str, Any] | None:
    try:
        data = json.loads(content) if isinstance(content, str) else None
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _text(message: AIMessage) -> str:
    if isinstance(message.content, str):
        return message.content
    return "".join(b.get("text", "") for b in message.content if isinstance(b, dict) and b.get("type") == "text")


class BusinessAgent:
    def __init__(self, settings: Settings | None = None, model: BaseChatModel | None = None, tools: list | None = None,
                 checkpointer=None):
        self.settings = settings or get_settings()
        self.model = model or build_model(self.settings)
        self.tools = tools if tools is not None else build_tools(self.settings)
        n = self.settings.max_iterations
        self.graph = create_agent(
            self.model, self.tools, system_prompt=build_system_prompt(self.settings.reference_date),
            middleware=[ModelCallLimitMiddleware(run_limit=n, exit_behavior="end"),
                        ToolCallLimitMiddleware(run_limit=n * 2, exit_behavior="continue")],
            checkpointer=checkpointer or build_checkpointer(self.settings))   # histórico por session_id (thread_id)

    @property
    def backend_label(self) -> str:
        return f"{self.settings.model_backend}:{self.settings.bedrock_model_id or 'offline-demo'}"

    def _config(self, session_id: str, actor_id: str | None) -> dict:
        # thread_id -> sessionId e actor_id -> actorId da AgentCore Memory (ambos obrigatórios nesse saver)
        return {"configurable": {"thread_id": session_id, "actor_id": actor_id or self.settings.default_actor_id},
                "recursion_limit": self.settings.max_iterations * 4 + 10}

    def invoke(self, prompt: str, session_id: str | None = None, actor_id: str | None = None) -> AgentResult:
        if len(prompt) > self.settings.max_prompt_chars:
            raise ValueError(f"prompt exceeds {self.settings.max_prompt_chars} characters")
        session_id = session_id or str(uuid.uuid4())
        turn_id = f"turn-{uuid.uuid4().hex}"
        config = self._config(session_id, actor_id)
        t0 = time.perf_counter()
        ex = cf.ThreadPoolExecutor(max_workers=1)
        fut = ex.submit(self.graph.invoke, {"messages": [HumanMessage(content=prompt, id=turn_id)]}, config)
        ex.shutdown(wait=False)
        try:
            state = fut.result(timeout=self.settings.agent_timeout_seconds)
        except cf.TimeoutError:
            fut.cancel()
            return self._failure(session_id, t0, "timeout", "The request timed out; please retry with a narrower question.")
        except GraphRecursionError:                       # rede de segurança além do middleware
            return self._failure(session_id, t0, "iteration_limit", "I stopped: the iteration limit was reached. Please rephrase.")
        except Exception as exc:                          # sem stack trace para o utilizador
            log.exception("agent failed", extra={"session_id": session_id})
            return self._failure(session_id, t0, "error", f"The agent failed ({type(exc).__name__}).")
        result = self._summarize(state["messages"], turn_id, session_id, t0)
        log.info("agent_done", extra={"session_id": session_id, "model_calls": result.model_calls, "ms": result.latency_ms,
                                      "tools": [t.name for t in result.tool_calls], "stopped_reason": result.stopped_reason})
        return result

    def _failure(self, session_id: str, t0: float, reason: str, message: str) -> AgentResult:
        return AgentResult(answer=message, session_id=session_id, latency_ms=int((time.perf_counter() - t0) * 1000),
                           model_backend=self.backend_label, stopped_reason=reason)

    def _summarize(self, messages, turn_id: str, session_id: str, t0: float) -> AgentResult:
        idx = next(i for i, m in enumerate(messages) if getattr(m, "id", None) == turn_id)
        turn = messages[idx + 1:]
        calls: dict[str, ToolCallRecord] = {}
        sources: list[str] = []
        evidence: list[dict[str, Any]] = []
        in_tok = out_tok = 0
        have_usage = False
        model_calls = 0
        for m in turn:
            if isinstance(m, AIMessage):
                model_calls += 1
                if m.usage_metadata:
                    have_usage = True
                    in_tok += m.usage_metadata.get("input_tokens", 0)
                    out_tok += m.usage_metadata.get("output_tokens", 0)
                for tc in m.tool_calls:
                    calls[tc["id"]] = ToolCallRecord(name=tc["name"], args=tc["args"])
            elif isinstance(m, ToolMessage):
                data = _parse_json(m.content)
                evidence.append({"tool": m.name, "content": str(m.content)[:6000]})
                failed = m.status == "error" or data is None or "error" in data
                if m.tool_call_id in calls and failed:
                    calls[m.tool_call_id].status = "error"
                if data:
                    sources += [s for s in data.get("sources", []) if s not in sources]
        final = next((m for m in reversed(turn) if isinstance(m, AIMessage) and not m.tool_calls), None)
        answer = _text(final) if final else "No final answer was produced."
        limit_hit = "limit" in answer.lower() and "exceeded" in answer.lower()
        return AgentResult(
            answer=answer, session_id=session_id, tool_calls=list(calls.values()), sources=sources, evidence=evidence,
            model_calls=model_calls,
            input_tokens=in_tok if have_usage else None, output_tokens=out_tok if have_usage else None,
            latency_ms=int((time.perf_counter() - t0) * 1000), model_backend=self.backend_label,
            stopped_reason="iteration_limit" if limit_hit else "end")


_AGENT: BusinessAgent | None = None


def get_agent() -> BusinessAgent:
    global _AGENT
    if _AGENT is None:
        _AGENT = BusinessAgent()
    return _AGENT


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("question", nargs="?")
    ap.add_argument("--session", default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--verbose", action="store_true", help="logs estruturados no stderr")
    args = ap.parse_args(argv)
    configure_logging(logging.INFO if args.verbose else logging.WARNING)
    agent = get_agent()
    session = args.session or str(uuid.uuid4())

    def ask(q: str) -> None:
        r = agent.invoke(q, session)
        if args.json:
            print(r.model_dump_json(indent=2))
            return
        print(r.answer)
        print(f"\n[tools: {', '.join(t.name + ('' if t.status == 'ok' else '!') for t in r.tool_calls) or '-'} · "
              f"model calls: {r.model_calls} · {r.latency_ms} ms · {r.model_backend}]")

    if args.question:
        ask(args.question)
        return 0
    print(f"Interactive session {session} ({agent.backend_label}). Empty line to quit.")
    while (q := input("\n> ").strip()):
        ask(q)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
