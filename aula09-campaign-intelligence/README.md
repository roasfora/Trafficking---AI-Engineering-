# Aula 09 — Campaign Intelligence (Machine Learning operacional)

PoC didática: **Data → Data Quality → Features → Machine Learning → Prediction → Evaluation → Decision → Action**,
sobre a stack que já conhecem (PostgreSQL, Airflow, Python, scikit-learn, Streamlit) e dados sintéticos com a estrutura das Aulas 07/08.
Sem MLflow, sem SageMaker, sem Deep Learning, sem LangChain.

> **Bad data should not produce a new model.**
> **A model must beat a simple baseline to be useful.**
> **Prediction is not the decision.**
> **ML predicts. Optimization decides. Humans define constraints.**

## Arranque rápido

```bash
cd aula09-campaign-intelligence
python3.11 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
docker compose up -d postgres                       # porta 5437 (06=5434, 07=5435, 08=5436)

python -m data.generate_dataset --init-schema       # dataset sintético determinístico
python -m workflows.train                           # treino semanal (sem Airflow)
python -m workflows.daily                           # inferência diária (sem Airflow)
python -m streamlit run dashboard/streamlit_app.py  # http://localhost:8501
pytest                                              # 85 testes (usa a base ci_test; não toca na demo)

docker compose --profile airflow up -d              # opcional: Airflow em http://localhost:8083 (sem login)
```

Para recomeçar do zero: `python -m data.generate_dataset --init-schema --reset-ml` (ou `docker compose down -v`).

## 1. Arquitetura

```text
                    PostgreSQL (analytics)
                        │
                Data Quality Gate (estilo Aula 08) ── FAIL → BLOCKED (sem treino, sem previsões novas)
                        │ PASS / WARN
                Feature Engineering ──► ml.campaign_features_daily  (campaign_id × date, só dados até D)
                        │
        ┌───────────────┴───────────────┐
   WEEKLY  weekly_model_training     DAILY  daily_campaign_intelligence
   baseline vs logistic vs boosting      load_active_model
   evaluate → select → MODEL GATE        predict risk │ forecast │ anomalies
      FAIL → keep old model              persist → monitoring
      PASS → register + activate                │
                        └──────────► PostgreSQL (ml) ──► Streamlit  (e, no futuro, explicação por LLM)
```

Diagramas Mermaid (para o Excalidraw): [docs/arquitetura_aula09.mmd](docs/arquitetura_aula09.mmd), [docs/dags_aula09.mmd](docs/dags_aula09.mmd).

Quatro modelos, uma pergunta cada:

| Modelo | Pergunta | Algoritmo | Baseline |
|---|---|---|---|
| **Campaign Risk** (principal) | P(ROAS de amanhã < 1)? | Logistic Regression / HistGradientBoosting | regra `cr_1d < 0.70 × cr_7d` |
| **Forecast** | Quanta receita amanhã / até ao fim do mês? | Ridge | seasonal naive (mesmo dia da semana passada) |
| **Anomalias** | Que campanhas fugiram ao seu normal? | IsolationForest | — (não supervisionado) |
| **Segmentos** | Que tipos de campanha temos? | KMeans (k=4) | — (snapshot semanal) |

## 2. Porquê Airflow

O Airflow **orquestra e reage**; não contém lógica de ML. As duas DAGs só decidem a **ordem** e o **ramo** (gate PASS/FAIL).
Toda a lógica está em `workflows/` → `features/`, `models/`, `evaluation/`, `quality/`, e **é a mesma** que corre sem Airflow
(`python -m workflows.train`, `python -m workflows.daily`). Um teste garante que as DAGs não importam sklearn/pandas/models.
O estado entre tasks vive em `artifacts/runs/<run_id>/` e na base de dados, nunca no XCom (cada task é um processo diferente).

**Cadência.** *Diário*: features → previsões → forecast → anomalias (não treina). *Semanal*: retreina, avalia e **talvez** ativa um modelo novo.
Não se retreina todos os dias: modelos novos a cada ruído tornam as previsões instáveis, e os labels (D+1) precisam de tempo para chegar.

## 3. Feature engineering — `features/build_features.py`

Grain `campaign_id × date`. Tudo calculado **por campanha**, ordenado por data, janelas só **para trás**. Ratio of sums (nunca média de rácios); NULL ≠ 0.

| Grupo | Features |
|---|---|
| Volume | `spend_1d`, `spend_3d_avg`, `spend_7d_avg`, `clicks_1d`, `clicks_3d_avg` |
| Eficiência | `ctr_1d`, `cpc_1d`, `cr_1d`, `roas_1d`, e `cpc/cr/roas` em janelas 3d e 7d |
| Tendência | `spend_change_3d`, `cpc_change_3d`, `cr_change_3d` (janela 3d vs a anterior), `cr_vs_7d` |
| Contexto | `campaign_age_days`, `provider`, `traffic_source`, `geo`, `day_of_week` |

Uma janela de N dias exige N dias de histórico: nos primeiros 6 dias de cada campanha as features são NULL e essas linhas não treinam.

## 4. Target

Um único target principal: **`underperform_tomorrow = 1` se ROAS(D+1) < 1**, senão 0 (limiar em `config/targets.yaml`).
Outro target (ex.: queda de CR) seria **outro modelo**. `shift(-1)` aparece **só aqui**; o último dia fica sem target e nunca entra no treino.

## 5. Leakage

Leakage = a feature de D usa informação posterior a D. Defesas, todas testadas:
- janelas só para trás, nunca `center=True`;
- `check_no_leakage()` **reconstrói** as features de dias amostrados com a fonte **truncada** em D: se mudarem, há leakage (corre em cada `build_features`);
- o target é recomputado a partir da fonte; o último dia tem de ter target NULL;
- scaler/one-hot vivem **dentro do Pipeline** (ajustados só no train);
- `tests/test_features.py` injeta features com janela centrada e target errado e verifica que o detetor os apanha.

## 6. Split temporal (nunca aleatório)

```text
TRAIN  Jun–Set   (target até 30 Set)   3 795 linhas   past   → train
VALID  Out                              1 045 linhas   later  → validation (escolher o modelo)
TEST   Nov (até 20 Nov)                   712 linhas   latest → test       (a gate decide aqui)
```
O split é pela **data do target** (D+1). Um split aleatório deixaria o modelo "ver" o futuro de uma campanha e daria métricas otimistas.

## 7. Baseline

`if cr_1d < 0.70 × cr_7d → risco HIGH`. Mede-se primeiro: o modelo só justifica a complexidade se a bater.
No teste: **ROC-AUC 0.57, recall 0.09, F1 0.13**. É fraca porque "o CR caiu ontem" é um sinal ruidoso do ROAS de amanhã.

## 8. Treino — `models/train_risk.py`

`LogisticRegression` (numéricas → `StandardScaler`, categóricas → `OneHotEncoder`, tudo num `Pipeline/ColumnTransformer`) vs `HistGradientBoostingClassifier`.
Só dois candidatos, de propósito. A escolha usa o **ROC-AUC da validation** (desempate: recall); nunca accuracy, nunca o test.

## 9. Avaliação

Guardamos `accuracy, precision, recall, f1, roc_auc` e a **matriz de confusão**, mas a accuracy engana: com ~14–18 % de positivos, "ninguém está em risco" tem >80 % de accuracy e valor zero.
`precision/recall` medem-se ao limiar `decision_threshold` (0.35); o ROC-AUC não depende do limiar.

| TEST | ROC-AUC | Precision | Recall | F1 | Accuracy |
|---|---|---|---|---|---|
| baseline | 0.573 | 0.263 | 0.086 | 0.130 | 0.812 |
| logistic | 0.824 | 0.441 | 0.552 | 0.490 | 0.813 |
| boosting | 0.830 | 0.478 | 0.569 | 0.520 | 0.829 |

(Valores da última execução do dataset determinístico; reproduzem-se com `python -m workflows.train`.)
Neste dataset a logistic e o boosting empatam, e ganha a logistic por ROC-AUC na validation: o mais simples e explicável fica com o lugar.

### Model Quality Gate — `evaluation/model_gate.py`
```text
ROC-AUC ≥ 0.75  AND  Recall ≥ 0.35  AND  F1 > F1 do baseline        (thresholds em config/model_config.yaml)
FAIL → NÃO ativa; o modelo anterior continua      PASS → regista + ativa
```
Os thresholds são pedagógicos: são uma decisão de negócio, não uma verdade estatística. O forecast tem a sua gate (MAE < baseline).

## 10. Model registry — `models/registry.py`

Sem MLflow: ficheiros `artifacts/campaign_risk_v001.joblib` + uma linha por versão em `ml.models`
(`model_name, version, created_at, training_start/end, artifact_path, metrics jsonb, status, is_active`).

- `register()` cria a versão N+1 (`candidate`); `activate()` torna-a ativa e a anterior passa a `retired`;
- um **índice único parcial** garante no máximo **uma versão ativa por modelo**, na própria base de dados;
- candidato que falha a gate fica `rejected` (auditável) e o ativo não muda.

`ml.model_runs` guarda **cada** treino (PASS, FAIL ou BLOCKED) com as datas dos splits e as métricas: **Model Quality is data too.**

## 11. Batch prediction

`inference/predict_risk.py` → `ml.campaign_predictions` (`prediction_date, campaign_id, model_name, model_version, risk_probability, risk_band, top_drivers`).
`prediction_date` é o dia **D** em que se prevê; a previsão é sobre D+1. Bandas configuráveis: `HIGH ≥ 0.50`, `MEDIUM ≥ 0.25`, senão `LOW`
(≈ 3× a taxa base de positivos; os 0.60/0.30 da proposta davam quase zero HIGH com este modelo, que é cauteloso). O run diário prevê também os 14 dias anteriores
(retro-previsões com o modelo atual) para alimentar a monitorização de performance.

**Explicabilidade.** Global: *permutation importance* (guardada em `ml.models.metrics`). Local: contribuição por feature (coeficiente × valor padronizado — **exata** na logistic; teste: contribuições + intercepto = logit) ou, para árvores, oclusão.
Aparece na tabela como *"ROAS 7d (+0.31) | CPC 7d (+0.12)…"*.
> ⚠️ **Important to model ≠ causal effect.** Um driver mostra o que o modelo usa, não o que causa o risco.

## 12. Forecast — `models/train_forecast.py`

Receita diária total. Baseline *seasonal naive*; modelo *Ridge*. Features: `lag_1, lag_7, rolling_mean_7, rolling_mean_28, day_of_week`, gasto por provider e `campaign_count`.

**Lição (a primeira versão perdeu para o baseline).** Um Ridge sobre receita em € ficou com MAE 1 506 vs 762 do baseline em Nov: o nível da receita mudou (campanhas novas) e o modelo puxava para o nível do treino.
Solução: o Ridge prevê o **rácio** `receita(T) / média 7d` (scale-free) e multiplica-se de volta. Resultado no test: **MAE 578 vs 720 (seasonal naive)**.

Intervalo: previsão + quantis 5 %/95 % dos resíduos da validation, alargado por √horizonte — pedagógico, não inferência sofisticada. Cobertura medida no test.
Previsão multi-passo recursiva até ao fim do mês (cada dia previsto entra como lag do seguinte; gasto/campaign_count mantidos no último valor real).
`ml.forecasts`: `forecast_date, target_date, metric, model_version, prediction, lower_bound, upper_bound, business_target`. O **target de negócio vem de `config/targets.yaml` → `ml.business_targets`**, nunca hardcoded no dashboard.

## 13. Anomalias e segmentos

**IsolationForest** sobre `spend, clicks, cpc, ctr, cr, roas`, cada uma **relativa à mediana dos 28 dias anteriores da própria campanha** (só passado). Treina até 30 Set; `is_anomaly` = score acima do quantil 99 % do treino.
> **Anomaly ≠ error.** Pode ser um problema de tracking, mas também uma campanha que mudou de verdade — alguém tem de olhar.

Em 20 Nov apanha as 3 anomalias plantadas (ER-Popunder-ES gasto a fugir, VO-Native-IT conversões a desaparecer, TJ-Video-FR CPC ×4) **e** duas campanhas em deterioração real (VO-Banner-NL, VO-Video-UK): exemplo vivo de "anomalia ≠ erro".

**KMeans k=4** (CPC, CTR, CR, ROAS, log gasto/dia, log idade; últimos 30 dias) → `ml.campaign_clusters`. Os nomes (*High ROAS niche, Core / medium volume, High CPC / weak CR, New / low history*) são uma **heurística nossa** sobre os centroides: o algoritmo só produz números 0–3.
Nos nossos dados não aparece um cluster "High CPC" claro, por isso a heurística usa "Core / low volume" em vez de forçar o rótulo.

## 14. Monitorização e dashboard

Quatro perguntas diferentes (`monitoring/drift.py`, resultados em `ml.monitoring_results`):

| Tipo | Pergunta | Como |
|---|---|---|
| Data Quality | Os dados são válidos? | `quality/data_quality_gate.py`: freshness, row_count, nulls, duplicados, custo negativo, reconciliação (→ `ml.dq_gate_results`) |
| Data Drift | Ainda parecem os do treino? | desvio da média recente em desvios-padrão do treino, por feature |
| Prediction Drift | As previsões estão a mudar? | PSI das probabilidades vs validation |
| Model Performance Drift | O modelo piora, agora que há labels? | ROC-AUC das previsões dos últimos 14 dias vs labels já conhecidos |

**Streamlit — Campaign Intelligence · *Predict · Monitor · Prioritize*** (`dashboard/streamlit_app.py`, só **lê** da base de dados):
KPIs (Expected Month Revenue, Business Target, Forecast Gap, High Risk Campaigns, Anomalies Today, Active Model) e 6 tabs:
**Overview** (real vs forecast vs target acumulado, HIGH risk, anomalias, estado dos modelos) · **Campaign Risk** (filtros provider/geo/banda, top drivers, drill-down) · **Forecast** (intervalo e gap) · **Anomalies** (drill-down) · **Model Health** (métricas, gate, matriz de confusão, importâncias, histórico de runs, monitorização, DQ gate) · **Segments** (CPC vs ROAS, tamanho = gasto, cor = segmento).
Testes garantem que não importa sklearn, não escreve na base e não tem o target hardcoded.

### Otimização (exemplo, não automático)
`inference/budget_allocation.py::propose_budget_allocation()` mostra como uma decisão se constrói a partir da previsão + restrições humanas (mínimo/máximo por campanha, exposição por provider),
com "ROAS esperado" = `roas_7d × (1 − risco)` (heurística). Marcado **PEDAGOGICAL EXAMPLE — NOT AUTOMATIC ACTION**: nada pausa campanhas nem mexe em orçamentos.

## 15. Como isto mapeia para o SageMaker

| A nossa PoC | SageMaker |
|---|---|
| Airflow training DAG | SageMaker Pipelines |
| artefactos `.joblib` | Model Registry |
| scripts Python de treino | Training Jobs |
| PostgreSQL `model_runs` | Experiments / lineage |
| checks de drift manuais | Model Monitor |
| script de batch prediction | Batch Transform / Processing |

> **SageMaker changes the infrastructure, not the ML concepts.** Features sem leakage, split temporal, baseline, gate e monitorização são as mesmas.

## Demo (aula)

| # | Passo | Comando / onde |
|---|---|---|
| 1 | Dados confiáveis | `python -m data.generate_dataset --init-schema --reset-ml` e ver o gate: tab *Model Health → Data quality gate* |
| 1b | Dados maus bloqueiam | `python -m data.generate_dataset --fault stale && python -m workflows.train` → `BLOCKED`; `--fault reconciliation` → só WARN |
| 2 | Treino semanal | `python -m workflows.train` → tabela baseline vs logistic vs boosting |
| 3 | Model gate | linha `model_quality_gate=PASS [roc_auc, recall, f1_vs_baseline]` |
| 4 | Modelo ativado | `SELECT model_name, version, status, is_active FROM ml.models;` |
| 5 | Inferência diária | `python -m workflows.daily` |
| 6 | Dashboard | KPIs: 6 HIGH risk, forecast abaixo do target, anomalias hoje |
| 7 | Uma campanha | tab *Campaign Risk* → drill-down → top drivers (+ aviso de causalidade) |
| 8 | Forecast | tab *Forecast*: ≈520 k vs target 545 k, gap ≈ −25 k, intervalo |
| 9 | Anomalias | tab *Anomalies*: score, métricas vs normal |
| 10 | Model health | tab *Model Health*: versão, métricas, histórico de runs, monitorização |
| 11 | (opcional) Airflow | `docker compose --profile airflow up -d` → http://localhost:8083, DAGs `weekly_model_training` e `daily_campaign_intelligence` |
| 12 | (opcional) Gate a falhar | correr `workflows.train` com `risk.gate.min_roc_auc: 0.99` → `KEPT_PREVIOUS`, candidato `rejected` |

## 16. Limitações (honestas)

- **Tudo é sintético.** As campanhas "a deteriorar" seguem uma regra que eu escrevi; o modelo descobre-a porque é aprendível. Em dados reais o sinal é mais fraco. Erobella tem conversões aqui (na Aula 07 não tinha).
- **Test pequeno** (712 linhas, 20 dias, 14 % positivos): as métricas têm incerteza; diferenças de 0.01 de ROC-AUC entre logistic e boosting não são significativas.
- A gate decide no test e o candidato escolhe-se na validation; **não refazemos o fit em train+validation** (simplificação).
- O forecast recursivo mantém gasto/campaign_count no último valor real e o intervalo alarga por √h: é uma heurística, não um intervalo estatisticamente calibrado. O MAPE de ~3–4 % diz pouco sobre semanas de mudança de regime.
- As anomalias foram **plantadas por mim**, por isso o recall em 20 Nov é "por construção"; o threshold (quantil 99 %) é uma decisão.
- Os clusters são instáveis com 36 campanhas; os nomes são heurísticos.
- Sem modelo de regressão do ROAS: o "ROAS esperado" do exemplo de otimização é uma heurística.
- Os labels chegam a D+1 e o ROAS diário de campanhas pequenas é muito ruidoso: há um teto de performance que nenhum modelo ultrapassa.
- `as_of` é fixo (`AS_OF_DATE=2026-11-20`) para a demo ser reproduzível.
- Os testes partilham o container Postgres (base `ci_test`) e apagam apenas os seus próprios modelos de teste.
- Não há SHAP, MLflow, CI/CD de modelos, nem *champion/challenger* online: seriam o passo seguinte.
