# Deployment na AWS (eu-central-1)

**Nada é criado automaticamente.** `deploy.py` e `provision_knowledge_base.py` mostram um *plan* por omissão; só criam com `--apply` + confirmação escrita. Os pedidos estão validados contra o SDK instalado (boto3 1.44), mas **a criação real não foi testada sem credenciais**.

## 0. Pré-requisitos (manuais)
- Acesso a um modelo Bedrock na região (e o seu ID/inference profile).
- **Execution role do Runtime** (não criada pelos scripts): trust `infrastructure/iam/runtime_execution_trust.json` + policy `runtime_execution_policy.json` (substituir `<...>`). Baseada em *runtime-permissions* da doc AWS.
- Bucket S3 para o pacote (`DEPLOY_BUCKET`) e, para a KB, bucket com os documentos (`KB_BUCKET`), na mesma região.
- Permissões do utilizador: `infrastructure/iam/user_deploy_policy.json` (**formato dos ARNs `runtime/*` não confirmado na doc**; validar).
- Transaction Search ativo se quiserem traces (ver abaixo).

## 1. Knowledge Base (Demo 2) — testar separadamente
```bash
python scripts/upload_knowledge.py                  # dry-run
python scripts/upload_knowledge.py --apply          # S3
# opção A (consola): AgentCore › Built-in tools › Knowledge Base › Managed; data source = o bucket
# opção B (API):     KB_ROLE_ARN=... python scripts/provision_knowledge_base.py [--apply]
python scripts/sync_knowledge_base.py --apply       # StartIngestionJob (a KB não observa o bucket)
KNOWLEDGE_BACKEND=bedrock KB_ID=<id> python scripts/test_retrieval.py
```
Managed KB: `Retrieve` usa `managedSearchConfiguration` (não `vectorSearchConfiguration`). `RetrieveAndGenerate` não funciona com Managed KB. Guardar `KB_ID`/`KB_DATA_SOURCE_ID` no `.env`.

## 2. Runtime (direct code deployment)
```bash
cp .env.example .env     # preencher: BEDROCK_MODEL_ID, RUNTIME_ROLE_ARN, DEPLOY_BUCKET (+ KB_ID se KNOWLEDGE_BACKEND=bedrock)
python scripts/deploy.py                      # PLAN
python scripts/deploy.py --build-only         # constrói build/deployment_package.zip (sem AWS)
python scripts/deploy.py --apply              # cria/atualiza (pede: deploy <nome>)
```
O que faz o `--apply`: instala as dependências para **linux/arm64** (`manylinux2014_aarch64`, arquitetura por omissão do Runtime), junta `main.py`, `app/`, `data/`, `knowledge/`, cria o zip (644/755, sem `__pycache__`), carrega para `s3://$DEPLOY_BUCKET/aula10-enterprise-agent/deployment_package.zip` e chama `create_agent_runtime` (ou `update_agent_runtime` se existir em `.deploy_state.json`) com `codeConfiguration` (`runtime=PYTHON_3_12`, `entryPoint=["main.py"]`), rede PUBLIC e protocolo HTTP. Variáveis de ambiente do Runtime: `MODEL_BACKEND=bedrock`, `BEDROCK_MODEL_ID`, `KNOWLEDGE_BACKEND`, etc. Imprime `AGENT_RUNTIME_ARN`.
Verificado localmente: o pacote real (py3.12, arm64) constrói-se com ~47 MB (limite 250 MB zip). **Não** foi executado na AWS.

Notas
- `RUNTIME_PYTHON` (omissão `PYTHON_3_12`). O código foi testado localmente em Python 3.11.
- O contrato do SDK: `@app.entrypoint def invoke(payload, context)` serve `/invocations` (POST) e `/ping` (GET) na 8080. O `context.session_id` vem do header `X-Amzn-Bedrock-AgentCore-Runtime-Session-Id` (**mínimo 33 caracteres**).
- Sem autenticação JWT configurada o Runtime usa IAM (SigV4): quem invoca precisa de `bedrock-agentcore:InvokeAgentRuntime`.

## 3. Invocar
```bash
python scripts/invoke_runtime.py "What is CPC?"
python scripts/invoke_runtime.py "Why did TrafficJunky spend decrease?" --session <mesma sessão para follow-up, ≥33 chars>
```

## 4. Observabilidade (opcional, ver abaixo)

## Observabilidade — requisitos (doc *observability-configure/get-started*)
1. **CloudWatch Transaction Search** ativo na conta e região (CloudWatch › Settings › Account › X-Ray traces › Transaction Search › Edit). Definição de conta; **não é ativada por estes scripts**.
2. Dependência `aws-opentelemetry-distro>=0.18.0` no pacote e `entryPoint=["opentelemetry-instrument","main.py"]`: `pip install` do extra `observability` e `ENABLE_OBSERVABILITY=true` no `deploy.py`.
3. Execution role com logs, X-Ray e `cloudwatch:PutMetricData` (já em `runtime_execution_policy.json`).
4. Enviar o session id no header para ligar os spans à sessão. Os spans podem demorar ~10 min a ficar pesquisáveis.
O agente escreve **logs estruturados** (uma linha JSON por evento: `tool_call`, `agent_done`, com `session_id`, ferramentas, ms) que o Runtime envia para `/aws/bedrock-agentcore/runtimes/*`. Isto funciona sem o ADOT. Traces automáticos para LangChain **não foram validados** aqui: confirmar na consola após o deploy. Um trace correto não garante uma resposta correta.

## Erros frequentes
| Erro | Causa provável |
|---|---|
| `AccessDeniedException` em `CreateAgentRuntime` | falta `iam:PassRole` na execution role |
| runtime em `CREATE_FAILED` | role/trust errada, zip inválido, entryPoint incorreto — ver logs do build |
| `ModuleNotFoundError` no Runtime | dependência sem wheel arm64 (`--only-binary`) ou versão de Python diferente de `RUNTIME_PYTHON` |
| `ValidationException` ao invocar | `runtimeSessionId` < 33 caracteres |
| modelo `AccessDenied` | falta `bedrock:InvokeModel*` na execution role ou acesso ao modelo |
