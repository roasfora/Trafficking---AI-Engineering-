"""Invoca o agente publicado no AgentCore Runtime (InvokeAgentRuntime).

    python scripts/invoke_runtime.py "What is CPC?" [--session <id com >= 33 caracteres>]
Usa AGENT_RUNTIME_ARN do .env ou do .deploy_state.json. Cada invocação consome inferência (custo).
"""
import argparse
import os

from _common import load_state, need

from app.config import get_settings
from app.runtime_client import invoke_runtime, new_session_id

ap = argparse.ArgumentParser()
ap.add_argument("prompt")
ap.add_argument("--session")
args = ap.parse_args()
arn = os.getenv("AGENT_RUNTIME_ARN") or load_state().get("agent_runtime_arn", "")
need(AGENT_RUNTIME_ARN=arn)
session = args.session or new_session_id()
out = invoke_runtime(arn, args.prompt, session, get_settings().aws_region)
print(out.get("answer") or out)
print(f"\n[tools: {[t['name'] for t in out.get('tool_calls', [])]} · model calls: {out.get('model_calls')} · "
      f"tokens in/out: {out.get('input_tokens')}/{out.get('output_tokens')} · {out.get('round_trip_ms')} ms · session {session}]")
