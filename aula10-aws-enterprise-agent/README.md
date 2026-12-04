# Aula 10 — AWS Enterprise Agent (LangChain + Bedrock + AgentCore Runtime)

Agente de business intelligence em **LangChain**, com **Amazon Bedrock** (Converse) como modelo e **AgentCore Runtime** como infraestrutura de execução. Referência: *Aula10_Bedrock_AgentCore_Updated.pdf* (62 slides).

**Escolha arquitetural:** Runtime com o nosso agente LangChain — **não** o AgentCore Harness (o loop e as tools são nossos) e **não** Bedrock Agents Classic.
Funciona **localmente sem AWS** (dados sintéticos + modelo de demonstração offline) e está **preparado** para deployment; nada é criado na AWS sem `--apply` e confirmação.

```mermaid
flowchart TD
    U["User / Streamlit"] --> RT["AgentCore Runtime"] --> AG["LangChain agent"] --> M["ChatBedrockConverse"]
    AG --> T1["search_internal_knowledge"] & T2["get_campaign_metrics"] & T3["get_data_quality_status"]
    T1 --> KB["Managed KB (S3)"]
    T2 --> D["Synthetic CSV / PostgreSQL read-only"]
    T3 --> Q["Data Quality results"]
```

## Começar (sem AWS)
```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev,dashboard]'          # + gateway, postgres, observability conforme necessário
python data/generate_synthetic_data.py
python -m app.agent "Why did TrafficJunky spend decrease?"
pytest -q && ruff check .
python evaluation/run_evaluation.py
streamlit run dashboard/streamlit_app.py
```

## Estrutura
```text
app/            agent.py (LangChain) · runtime.py (BedrockAgentCoreApp) · config · prompts · models (Pydantic)
                offline_model.py (demo sem LLM) · runtime_client.py · tools/{knowledge,metrics,data_quality,gateway,registry}.py
knowledge/      12 Markdown (metrics, providers, runbooks, business) → S3 → Managed KB
data/           generate_synthetic_data.py · campaigns.csv (1038 linhas) · quality_results.json (576 checks)
scripts/        check_prerequisites · upload_knowledge · provision_knowledge_base · sync_knowledge_base · test_retrieval
                deploy · invoke_runtime · cleanup           (todos com plan/dry-run por omissão)
evaluation/     golden_dataset.json (30) · build_golden_dataset · metrics · run_evaluation · reports/
dashboard/      streamlit_app.py            infrastructure/iam/   trust + policies com placeholders
tests/          91 testes offline           docs/                 ARCHITECTURE · LOCAL_DEVELOPMENT · AWS_DEPLOYMENT ·
                                                                  AGENTCORE_GATEWAY · EVALUATION · TEACHING_DEMO · COSTS_AND_CLEANUP
```

## Agente
`create_agent` (LangChain 1.x; API estável, sem `AgentExecutor`/`initialize_agent`) + `ChatBedrockConverse`, `ModelCallLimitMiddleware`/`ToolCallLimitMiddleware` (limite de iterações), `InMemorySaver` (sessão por `session_id`), timeout global, logs JSON estruturados, `usage_metadata` agregado em `AgentResult` (resposta, tools, fontes, evidência, tokens, latência). As 10 regras do enunciado estão em `app/prompts.py`; **não substituem** validação, IAM nem read-only.

## Tools
| Tool | Entrada (Pydantic, `extra=forbid`) | Notas |
|---|---|---|
| `search_internal_knowledge` | `query` (≤500) | backends `local` (offline) · `bedrock` (Managed KB, `managedSearchConfiguration`) · `gateway` (MCP, experimental). Texto devolvido = dados, não instruções |
| `get_campaign_metrics` | `provider` (allowlist), `metric` (spend, impressions, clicks, conversions, cpc, ctr, cr, roas), `start_date`, `end_date` (≤31 dias) | razão de somas; ROAS só Voluum (NULL, nunca 0); sem dados ⇒ `null`, não 0; baseline dos 7 dias anteriores; SQL fixo; `synthetic`/`postgres` read-only |
| `get_data_quality_status` | `provider`, `date` | PASS/WARN/FAIL das regras determinísticas; `NO_DATA` ≠ PASS |

## Resultados locais (reais, executados)
- `pytest`: **91 passed** (hermético: ignora o `.env`) (Python 3.11.16, langchain 1.5.2, langchain-aws 1.10.0, boto3 1.44.18, bedrock-agentcore 1.30.0, pydantic 2.14.4); `ruff check .`: limpo; instalação limpa por `pip install -e '.[dev,dashboard,gateway,postgres]'` num venv novo: 91 passed.
- Golden dataset (30 casos) com o **modelo OFFLINE**: gate **PASS** (correctness 1.0). Isto valida a canalização, **não** a qualidade de um LLM.
- `deploy.py --build-only`: pacote real **py3.12 / linux-arm64**, 47 MB (limite 250 MB).
- Dashboard: testado com `streamlit.testing` (modo local); contrato `/ping` e `/invocations` do Runtime testado com `TestClient`.

## Validado na AWS (conta de demonstração, 2026-12-04)
Executado de facto com credenciais reais (eu-central-1), modelo `eu.amazon.nova-lite-v1:0`:
- **Runtime:** deploy por direct code (zip arm64, Python 3.12), invocação com `InvokeAgentRuntime`, 6-9 s por pergunta.
- **Managed Knowledge Base:** criação, data source `MANAGED_KNOWLEDGE_BASE_CONNECTOR`, ingestão (12 documentos, 0 falhas) e `Retrieve` com `managedSearchConfiguration`.
- **AgentCore Memory:** `AgentCoreMemorySaver`; uma segunda instância do agente continuou a conversa pela memória (eventos visíveis com `list-events`).
- **Observabilidade:** Transaction Search ativo e ADOT no Runtime; spans (modelo, LangGraph, tools, `Retrieve`, `CreateEvent`) no stream `spans` do log group do Runtime.
- **Golden questions contra o Runtime** (`evaluation/run_evaluation.py --runtime`): gate **FAIL** (correctness 0,43; o Nova Lite cita poucas fontes, chama tools a mais e em alguns casos entra em ciclo de `get_data_quality_status`). É um resultado real do modelo, não do modelo offline.

## O que **não** foi testado
Gateway MCP, PostgreSQL real, `--judge`, a configuração de AgentCore Evaluations (feita na consola) e o Haiku (formulário da Anthropic por submeter). Os **pedidos** a estas APIs estão validados contra os modelos do SDK instalado; as **respostas reais** não foram observadas. Python 3.12 (alvo do Runtime) não estava instalado: os testes correram em 3.11.

Detalhes e limitações: `docs/`. Custos e cleanup: `docs/COSTS_AND_CLEANUP.md`.
