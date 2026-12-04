# AgentCore Gateway (opcional — segunda versão)

**Não bloqueia o deployment.** A primeira versão chama a Managed KB diretamente; a segunda passa pelo Gateway.

| | v1 — `KNOWLEDGE_BACKEND=bedrock` | v2 — `KNOWLEDGE_BACKEND=gateway` |
|---|---|---|
| Caminho | LangChain → tool Python → `bedrock-agent-runtime:retrieve` | LangChain → tool Python → MCP client → Gateway → conector da KB |
| Autenticação | IAM da execution role do Runtime (`bedrock:Retrieve`) | SigV4 para o Gateway (`bedrock-agentcore:InvokeGateway`); a role **do Gateway** lê a KB |
| KB escolhida | `KB_ID` no código/ambiente do agente | fixada no target pelo administrador |
| Complexidade | baixa | 3 recursos + 2 roles |
| Vantagem | simples, depurável, já testado (offline) | governança central, mais tools (Lambda, OpenAPI, MCP) |
| Estado aqui | implementado, pedido validado contra o botocore | **implementado mas não testado contra um Gateway real** |

O contrato `search_internal_knowledge` é o mesmo (`[{text, source, score}]`): a tool escolhe o backend por `get_backend()`; **não há duas lógicas de retrieval**.

## Montar o Gateway (consola — sem MCP server próprio)
1. Role do Gateway: trust `infrastructure/iam/gateway_role_trust.json`, policy `gateway_role_kb_policy.json`.
2. AgentCore › Gateways › Create gateway: **inbound auth = IAM** (nunca «No authorization»).
3. Add target › Connectors › **Knowledge Bases** (`bedrock-knowledge-bases`; só Managed KB) com a KB; nome do target `kb` ⇒ tool `kb___Retrieve`.
4. Esperar «Ready». Copiar o URL MCP do Gateway para `GATEWAY_URL` (não hardcoded).
5. Execution role do Runtime: acrescentar `runtime_invoke_gateway_policy.json` (`bedrock-agentcore:InvokeGateway` no ARN do Gateway).
6. `KNOWLEDGE_BACKEND=gateway`, `GATEWAY_KB_TOOL=kb___Retrieve` (o prefixo é o nome do target).

## O que a implementação faz (`app/tools/gateway.py`)
`mcp` `streamablehttp_client` com `httpx.Auth` que assina cada pedido com **SigV4** (serviço `bedrock-agentcore`, credenciais da cadeia boto3); `list_tools` para confirmar que a tool existe e mapear o argumento da query a partir do `inputSchema`; `call_tool`; conversão do conteúdo em `[{text, source, score}]`.

## O que **não** está verificado
- O nome do serviço de assinatura SigV4 e o formato exato do conteúdo devolvido por `kb___Retrieve` (assumido JSON com `retrievalResults`; há fallback para texto).
- As permissões da role do Gateway para a KB (`bedrock:GetKnowledgeBase`, `bedrock:Retrieve`) vêm do deck; as páginas da doc AWS lidas cobrem o trust, `lambda:InvokeFunction` e `InvokeGateway`, mas não o conector da KB.
- Testar primeiro com `python scripts/test_retrieval.py` e `KNOWLEDGE_BACKEND=gateway`.
Outras business tools (Lambda) podem entrar no Gateway mais tarde. Nesse caso, a Lambda recebe só os argumentos no `event` e o nome da tool em `context.client_context.custom["bedrockAgentCoreToolName"]` (`<target>___<tool>`), contrato diferente dos Action Groups Classic.
