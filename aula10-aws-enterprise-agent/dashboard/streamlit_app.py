"""Chat de demonstração. Modos: local (agente neste processo) e agentcore-runtime (InvokeAgentRuntime).

    streamlit run dashboard/streamlit_app.py

Segurança: o browser nunca vê credenciais AWS. No modo agentcore-runtime este processo SERVIDOR chama o Runtime com a cadeia
de credenciais boto3 do servidor; o frontend só envia texto. Em produção: colocar isto atrás de autenticação.
"""
import os
import pathlib
import sys
import time
import uuid

import streamlit as st

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402

st.set_page_config(page_title="Campaign Intelligence Agent", page_icon=":bar_chart:", layout="wide")
settings = get_settings()

with st.sidebar:
    st.header("Execution")
    mode = st.radio("Mode", ["local", "agentcore-runtime"], help="local = agente neste processo; agentcore-runtime = agente publicado")
    runtime_arn = ""
    if mode == "agentcore-runtime":
        runtime_arn = st.text_input("AGENT_RUNTIME_ARN", os.getenv("AGENT_RUNTIME_ARN") or settings.agent_runtime_arn)
        st.caption("Chamado a partir deste servidor; sem credenciais no browser.")
    st.markdown(f"**Region:** `{settings.aws_region}`  \n**Model backend:** `{settings.model_backend}`  \n"
                f"**Model:** `{settings.bedrock_model_id or 'offline demo (no LLM)'}`  \n**Knowledge:** `{settings.knowledge_backend}`  \n"
                f"**Data:** `{settings.data_backend}`")
    if settings.model_backend == "offline" and mode == "local":
        st.warning("Offline demo model: deterministic rules, no LLM, no AWS call.")
    if st.button("New conversation"):
        st.session_state.clear()
        st.rerun()

st.session_state.setdefault("session_id", str(uuid.uuid4()))
st.session_state.setdefault("messages", [])
st.title("Campaign Intelligence Agent")
st.caption(f"Session `{st.session_state.session_id}` · synthetic data · reference date {settings.reference_date}")

for m in st.session_state.messages:
    with st.chat_message(m["role"]):
        st.markdown(m["content"])
        if m.get("meta"):
            st.caption(m["meta"])
            if m.get("sources"):
                st.caption("Sources: " + ", ".join(m["sources"]))

prompt = st.chat_input("Ask about CPC, spend, Data Quality…")
if prompt:
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)
    with st.chat_message("assistant"), st.spinner("Thinking…"):
        try:
            t0 = time.perf_counter()
            if mode == "local":
                from app.agent import get_agent
                r = get_agent().invoke(prompt, st.session_state.session_id).model_dump()
                r.setdefault("round_trip_ms", int((time.perf_counter() - t0) * 1000))
            else:
                from app.runtime_client import invoke_runtime
                r = invoke_runtime(runtime_arn, prompt, st.session_state.session_id, settings.aws_region)
            if r.get("error"):
                answer, meta, sources = f"Error: {r['error']} — {r.get('message', '')}", "", []
            else:
                tools = ", ".join(t["name"] + ("" if t["status"] == "ok" else " (error)") for t in r["tool_calls"]) or "none"
                tokens = f"{r['input_tokens']}/{r['output_tokens']}" if r.get("input_tokens") is not None else "n/a"
                answer = r["answer"]
                meta = (f"tools: {tools} · model calls: {r['model_calls']} · tokens in/out: {tokens} · "
                        f"{r.get('round_trip_ms', r['latency_ms'])} ms · mode: {mode} · model: {r['model_backend']}")
                sources = r["sources"]
        except Exception as exc:                                   # noqa: BLE001
            code = getattr(exc, "response", {}).get("Error", {}).get("Code") or type(exc).__name__
            hint = " (check AGENT_RUNTIME_ARN and your AWS login)" if mode == "agentcore-runtime" else ""
            answer, meta, sources = f"Could not complete the request: {code}{hint}.", "", []
        st.markdown(answer)
        st.caption(meta)
        if sources:
            st.caption("Sources: " + ", ".join(sources))
    st.session_state.messages.append({"role": "assistant", "content": answer, "meta": meta, "sources": sources})
