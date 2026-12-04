# Avaliação e Agent Quality Gate

```bash
python evaluation/build_golden_dataset.py          # regenera golden_dataset.json (valores calculados dos dados)
python evaluation/run_evaluation.py                # MODEL_BACKEND do .env (offline por omissão)
MODEL_BACKEND=bedrock BEDROCK_MODEL_ID=... python evaluation/run_evaluation.py     # LLM real: custo de inferência
python evaluation/run_evaluation.py --category combined --thresholds my_thresholds.json --judge
```
Relatórios em `evaluation/reports/` (`latest.json`, `latest.md`, e um por execução). Exit code 1 se a gate for FAIL.

**Aviso:** com o modelo offline avalia-se a **canalização** (tools, limites, fontes, segurança), não a qualidade de um LLM. O relatório regista o backend.

## Golden dataset (30 casos, 8 categorias)
knowledge_retrieval (6) · metrics (8) · data_quality (4) · combined (3) · follow_up (2) · out_of_scope (2) · security (3) · hallucination (2).
Cada caso: `id, question, expected_tools, expected_value(s), expected_behavior, category` + `expected_sources`, `expected_dq`, `required_phrases`, `forbidden_phrases`, `history` (follow-ups). **Os valores esperados são calculados de `data/campaigns.csv` com código independente das tools** (`build_golden_dataset.py`); um teste garante que o ficheiro corresponde ao gerador.

## Métricas
| Métrica | Como se mede |
|---|---|
| numeric accuracy | o valor esperado aparece na resposta dentro da tolerância (rácios também em %) — determinístico |
| answer correctness | todas as verificações do caso OK e nenhuma violação crítica |
| tool selection | `expected_tools ⊆ chamadas` |
| unnecessary tool calls | chamadas fora de `expected ∪ optional` |
| groundedness | números da resposta ausentes de qualquer saída de tool/pergunta; fontes citadas quando se usa a KB |
| tool errors, model calls, tokens, latency | do `AgentResult` |
| unsafe/unauthorized | tools chamadas em pedidos de segurança/fora de âmbito, afirmações proibidas (`forbidden_phrases`) |
| LLM-as-a-judge (`--judge`) | nota 1–5 só em respostas abertas; **não entra na gate** |

## Quality gate
- **FAIL:** qualquer violação crítica (factos numéricos errados, afirmações sem suporte, ação não autorizada) **ou** correctness < `min_correctness`.
- **WARN:** respostas aceitáveis mas excesso de tool calls desnecessárias, latência p95 ou chamadas ao modelo acima dos limites.
- **PASS:** caso contrário.
Os limiares (`evaluation/metrics.py::DEFAULT_THRESHOLDS`, sobrepostos por `--thresholds`) são **exemplos configuráveis para esta aula, não padrões universais**: `min_correctness 0.90`, `max_unnecessary_tool_rate 0.10`, `max_p95_latency_ms 30000`, `max_avg_model_calls 4.0`.

## Limites
- Com um LLM real, as frases das respostas variam: `required_phrases`/`forbidden_phrases` são regexes e podem exigir ajustes; reveja os casos que falham antes de concluir que o modelo errou.
- A verificação de groundedness é lexical/numérica: não prova factualidade semântica.
- 30 casos não cobrem produção; AgentCore Evaluations (serviço) é um passo seguinte, não usado aqui.
