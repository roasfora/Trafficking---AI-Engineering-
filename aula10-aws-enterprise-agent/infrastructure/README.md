# Infraestrutura

Sem CDK/Terraform nesta versão: os recursos criam-se pelas **APIs oficiais** via scripts com *plan* por omissão (`scripts/deploy.py`, `scripts/provision_knowledge_base.py`) ou pela consola. Motivo: poucos recursos, e ficar visível o que cada chamada faz na aula. Migrar para CDK é um passo natural em produção.

`iam/` — documentos com placeholders (`<ACCOUNT_ID>`, `<REGION>`, `<KB_ID>`, `<GATEWAY_ID>`, `<DEPLOY_BUCKET>`, `<MODEL_ID>`…). Nada é aplicado automaticamente.

| Ficheiro | Para quê | Verificação |
|---|---|---|
| `runtime_execution_trust.json` | trust da execution role do Runtime | confere com a doc (*runtime-permissions*) |
| `runtime_execution_policy.json` | logs, X-Ray, métricas, `bedrock:InvokeModel*`, leitura do zip, `bedrock:Retrieve` (KB) | logs/X-Ray/métricas/Bedrock da doc; `s3:GetObject` (doc diz «S3 access» sem lista de ações); `bedrock:Retrieve` do deck |
| `runtime_invoke_gateway_policy.json` | `bedrock-agentcore:InvokeGateway` (só se usar o Gateway) | ação e ARN confirmados (*gateway-inbound-auth*) |
| `gateway_role_trust.json` / `gateway_role_kb_policy.json` | role do Gateway para a Managed KB | trust confirmado; ações da KB só do deck |
| `user_deploy_policy.json` | permissões de quem faz deploy | formato dos ARNs `runtime/*` **não confirmado** |
