# Custos e cleanup

Sem preços aqui (variam por modelo, região e data). Fontes: aws.amazon.com/bedrock/pricing · /bedrock/agentcore/pricing · /cloudwatch/pricing · /s3/pricing. Criar um **AWS Budget** com alerta antes da aula.

## Recursos e fontes de custo
| Recurso | Criado por | Custo |
|---|---|---|
| Bedrock (modelo) | invocações (`MODEL_BACKEND=bedrock`, avaliação com `--judge`) | tokens de entrada/saída × chamadas por pergunta (um agente faz várias) |
| S3 (pacote + documentos) | `deploy.py --apply`, `upload_knowledge.py --apply` | armazenamento/pedidos (residual) |
| Managed Knowledge Base | consola ou `provision_knowledge_base.py --apply` | ingestão, armazenamento, queries |
| AgentCore Runtime | `deploy.py --apply` | CPU e memória ativas por sessão |
| AgentCore Memory | consola/CLI (`create-memory`, expiração 7 dias) | eventos de curto prazo; contém conversas (dados pessoais) |
| AgentCore Evaluations | consola | inferência do modelo avaliador por sessão amostrada |
| AgentCore Gateway (opcional) | consola | invocações de tools |
| CloudWatch (logs, spans) | Runtime / Transaction Search (**conta**) | ingestão e armazenamento |
| IAM roles | **manual** | gratuito |

Sem `--apply`, nenhum script cria recursos. O modo local/offline não tem custo AWS.

## Permissões
`infrastructure/iam/` (placeholders; sem wildcards de ações; `*` só onde a doc o exige: X-Ray e `PutMetricData` com condição de namespace). Utilizador: `user_deploy_policy.json`.

## Verificar o que existe
```bash
cat .deploy_state.json                                              # o que ESTE projeto registou
aws bedrock-agentcore-control list-agent-runtimes --region eu-central-1
aws bedrock-agent list-knowledge-bases --region eu-central-1
aws s3 ls s3://$DEPLOY_BUCKET/aula10-enterprise-agent/
aws logs describe-log-groups --log-group-name-prefix /aws/bedrock-agentcore/runtimes --region eu-central-1
```

## Cleanup
```bash
python scripts/cleanup.py            # lista (não apaga)
python scripts/cleanup.py --apply    # pede a palavra «delete»
```
Só apaga o que está em `.deploy_state.json` (runtime, memória, objeto zip, KB e data source criados pelo `provision_knowledge_base.py`). **Não apaga** nem toca em: IAM roles, buckets (e os documentos da KB), log groups, Transaction Search, recursos sem registo, outros projetos. KB criada pela consola não fica registada: apagar na consola.

## Confirmação manual (consola)
- [ ] roles IAM criadas para o projeto · [ ] bucket(s) de deploy e de documentos (esvaziar e apagar) · [ ] log groups `/aws/bedrock-agentcore/runtimes/*`
- [ ] Gateway e targets (se usados) · [ ] KB da consola · [ ] Transaction Search (definição de conta; manter se for usada por outros)
- [ ] confirmar em Cost Explorer no dia seguinte que não há consumo residual
