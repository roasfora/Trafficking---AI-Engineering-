# Desenvolvimento local

Não exige recursos AWS (modo por omissão: `MODEL_BACKEND=offline`, `KNOWLEDGE_BACKEND=local`, `DATA_BACKEND=synthetic`).

```bash
cd aula10-aws-enterprise-agent
python3.11 -m venv .venv && source .venv/bin/activate        # alvo de deployment: 3.12; testado aqui em 3.11.16
pip install -e '.[dev,dashboard,gateway,postgres]'            # ou: pip install -e '.[dev,dashboard]'
cp .env.example .env
python data/generate_synthetic_data.py                        # determinístico: regenera data/*.csv|json
python scripts/check_prerequisites.py                         # versões, ficheiros, configuração
pytest -q && ruff check .
```

## Perguntas
```bash
python -m app.agent "What is CPC?"
python -m app.agent "What was TrafficJunky spend yesterday?"
python -m app.agent "Can we trust yesterday's Voluum data?"
python -m app.agent "Why did TrafficJunky spend decrease?"     # métricas + Data Quality + documentação
python -m app.agent                                            # modo interativo (mesma sessão)
python -m app.agent --json --verbose "What is ROAS?"           # JSON + logs estruturados no stderr
```
A última pergunta chama as 3 tools e termina com «root cause not confirmed». O número (−23,6 % face aos 7 dias anteriores) é **calculado** das linhas por campanha; 7 campanhas com dados ontem contra 9 na média.

## Com o Bedrock (execução local, modelo real)
```bash
export MODEL_BACKEND=bedrock BEDROCK_MODEL_ID=<model ou inference profile da vossa conta>   # ex.: prefixo eu.
python -m app.agent "What is CPC?"
```
Custo: tokens por chamada. Requer `bedrock:InvokeModel*` e acesso ao modelo na região. **O ID nunca está no código.**
`KNOWLEDGE_BACKEND=bedrock` + `KB_ID` usa a Managed KB (ver AWS_DEPLOYMENT.md).

## Runtime local (contrato /invocations)
```bash
python -m app.runtime &                       # servidor em :8080
curl -s localhost:8080/ping
curl -s localhost:8080/invocations -H 'content-type: application/json' \
  -H 'X-Amzn-Bedrock-AgentCore-Runtime-Session-Id: demo-session-0000000000000000000000000' \
  -d '{"prompt":"What is CPC?"}'
```

## Streamlit
```bash
streamlit run dashboard/streamlit_app.py       # modos: local | agentcore-runtime
```

## PostgreSQL (opcional)
`DATA_BACKEND=postgres` + `PG_DSN` (role `agent_ro`, só leitura). Espera `analytics.published_campaign_performance_daily` e `data_quality.check_results` (com `data_date`). A ligação força `default_transaction_read_only=on` e `statement_timeout`. A primeira demo **não** precisa disto.

## Resolução de problemas
| Sintoma | Causa |
|---|---|
| `ValidationError ... BEDROCK_MODEL_ID` | `MODEL_BACKEND=bedrock` sem `BEDROCK_MODEL_ID` |
| `AccessDenied`/`ValidationException` no modelo | sem acesso na região, ou o modelo exige inference profile |
| respostas sempre com `[OFFLINE DEMO MODEL]` | `MODEL_BACKEND=offline` (omissão) |
| resposta «timed out» | `AGENT_TIMEOUT_SECONDS` / modelo lento |
