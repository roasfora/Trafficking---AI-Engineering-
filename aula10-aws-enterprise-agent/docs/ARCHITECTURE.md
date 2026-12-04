# Arquitetura

**Decisão:** AgentCore **Runtime** com um agente **LangChain** nosso. **Não** se usa o AgentCore Harness (o loop do agente é nosso, queremos o controlo das tools e reutilizar LangChain) nem Bedrock Agents Classic.

```mermaid
flowchart TD
    U["User / Streamlit (server-side)"] -->|InvokeAgentRuntime| RT["AgentCore Runtime<br/>BedrockAgentCoreApp · /invocations · /ping"]
    RT --> AG["LangChain agent<br/>create_agent + ChatBedrockConverse"]
    AG -->|tool calling| T1["search_internal_knowledge"]
    AG --> T2["get_campaign_metrics"]
    AG --> T3["get_data_quality_status"]
    T1 -->|"v1: Retrieve (managedSearchConfiguration)"| KB["Bedrock Managed Knowledge Base"]
    T1 -.->|"v2: MCP + SigV4"| GW["AgentCore Gateway"] -.-> KB
    KB --- S3["S3: Markdown docs"]
    T2 --> D["Synthetic CSV / PostgreSQL (read-only)"]
    T3 --> Q["Synthetic quality_results.json / data_quality.check_results"]
    RT -.-> OBS["AgentCore Observability / CloudWatch"]
```

## Quem faz o quê
| Camada | Responsabilidade | Onde |
|---|---|---|
| Runtime (AWS) | executa o nosso código numa microVM por sessão, expõe `/invocations` e `/ping`, logs e traces | `app/runtime.py` |
| Agente (nosso) | loop modelo → tools → resposta; limites; sessão; telemetria | `app/agent.py` |
| Modelo | gera texto e decide chamar tools | `ChatBedrockConverse` (ou o modelo offline de demonstração) |
| Tools (nossas) | validação Pydantic, allowlists, SQL fixo, read-only, timeout | `app/tools/` |
| Conhecimento | definições e runbooks (não factos atuais) | `knowledge/` → S3 → Managed KB |
| Factos | métricas e Data Quality | `data/` ou PostgreSQL read-only |
| Governação | IAM, avaliação, quality gate | `infrastructure/iam/`, `evaluation/` |

## Princípios
- O **modelo gera; a aplicação decide**: tools, schemas, limites e permissões são código/IAM, não prompt.
- **RAG para conhecimento, tools para factos**: a KB não guarda métricas atuais.
- **PASS/WARN/FAIL pertence ao código** (regras determinísticas); o modelo só lê.
- **Um contrato `search_internal_knowledge`** para os três backends (local, bedrock, gateway): mesma saída `[{text, source, score}]`.

## Três formas de executar (não confundir)
1. **Testes offline** (`pytest`): modelos de teste e o modelo OFFLINE; nada de AWS.
2. **Local com Bedrock** (`MODEL_BACKEND=bedrock`): o agente corre na vossa máquina; o modelo é real (custo de tokens).
3. **AgentCore Runtime**: o mesmo código empacotado e executado pela AWS.

O modelo offline (`app/offline_model.py`) é determinístico, **sem LLM**, e marca as respostas com `[OFFLINE DEMO MODEL …]`. Valida a canalização; não mede qualidade de LLM.

## Estado e sessões
`create_agent(..., checkpointer=InMemorySaver())` guarda o histórico por `session_id` (thread). No Runtime cada sessão corre numa microVM isolada, por isso a memória em processo vive durante a sessão; não persiste entre sessões nem entre reinícios. Memória persistente (AgentCore Memory) fica fora de âmbito.
