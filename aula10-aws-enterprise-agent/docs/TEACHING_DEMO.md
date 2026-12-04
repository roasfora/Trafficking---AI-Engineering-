# Demo da aula (10 passos)

Funciona **só com dados sintéticos**; os passos 1–6 e 10 não precisam de AWS (modelo offline). Os passos 3, 7–9 precisam da vossa conta e **criam recursos faturáveis** — só com autorização. Prefixo dos comandos: `cd aula10-aws-enterprise-agent && source .venv/bin/activate`.

| # | Passo | Comando / ação | Resultado esperado |
|---|---|---|---|
| 1 | Projeto LangChain | abrir `app/agent.py` e `app/tools/registry.py` | `create_agent` + 3 tools; limites; o loop é nosso (≠ Harness) |
| 2 | Agente local | `python -m app.agent "What is CPC?"` | resposta com `[OFFLINE DEMO MODEL …]`, tool `search_internal_knowledge`, fonte `metrics/cpc.md` |
| 3 | Bedrock como Foundation Model | `MODEL_BACKEND=bedrock BEDROCK_MODEL_ID=<id> python -m app.agent "What is CPC?"` | mesma pergunta com LLM real; tokens e latência no rodapé (custo!) |
| 4 | Knowledge Base | `python scripts/test_retrieval.py` (local) · com `KNOWLEDGE_BACKEND=bedrock KB_ID=…` (Managed KB) | 6 casos OK; «refund policy» sem documentação |
| 5 | Business tools | `python -m app.agent "What was TrafficJunky spend yesterday?"` e `"Can we trust yesterday's Voluum data?"` | 454,24 EUR (−23,6 % vs 7 dias; 7 campanhas vs 9); Voluum PASS |
| 6 | Pergunta combinada | `python -m app.agent "Why did TrafficJunky spend decrease?"` | 3 tools; WARN `completeness_row_count`, `pagination`, `reconciliation_cost`, `anomaly_daily_cost`; «root cause not confirmed»; runbook de paginação |
| 7 | Deploy no Runtime | `python scripts/deploy.py` (plan) → `--apply` | plan com recursos/permissões/custos; `AGENT_RUNTIME_ARN` |
| 8 | Invocar o publicado | `python scripts/invoke_runtime.py "Why did TrafficJunky spend decrease?"` | mesma estrutura de resposta; `tools`, tokens, `round_trip_ms` |
| 9 | Observabilidade | CloudWatch › GenAI Observability / AgentCore › Observability; logs `/aws/bedrock-agentcore/runtimes/*` | spans e logs estruturados (`tool_call`, `agent_done`); requer Transaction Search |
| 10 | Avaliação + gate | `python evaluation/run_evaluation.py` | relatório `evaluation/reports/latest.md`; PASS/WARN/FAIL |

## Guião curto
1. «Já temos um agente LangChain (aulas 06–07). O Runtime executa **este** agente, não substitui o loop.» (passos 1–2)
2. «O modelo gera; a aplicação decide.» Mostrar `MetricsQuery` (allowlist, ≤31 dias) e que não há SQL do modelo. (5)
3. «RAG para conhecimento, tools para factos.» Pergunta `What is CPC?` vs `spend yesterday?`. (2, 5)
4. Pergunta combinada: **número + confiança + incerteza + próximo passo + fontes**; mostrar que o agente **não** inventa a causa e **não** pausa campanhas. (6)
5. Deploy: mostrar o *plan* antes do `--apply`; explicar o zip arm64 e a execution role. (7)
6. Avaliação: provocar um FAIL (ex.: editar um valor esperado no dataset) para mostrar a gate. (10)

## Troubleshooting
| Problema | Solução |
|---|---|
| passo 3: `ValidationException` | usar inference profile (`eu.`…) / pedir acesso ao modelo |
| passo 4 bedrock: sem resultados | ingestão não concluída: `scripts/sync_knowledge_base.py --apply` |
| passo 7: `iam:PassRole` | pedir ao formador a role pré-criada (`infrastructure/iam/`) |
| passo 8: `runtimeSessionId` inválido | usar ≥ 33 caracteres (o script gera um UUID) |
| passo 9: sem traces | ativar Transaction Search e esperar ~10 min; `ENABLE_OBSERVABILITY=true` + redeploy |

Limpeza no fim: `docs/COSTS_AND_CLEANUP.md`.
