"""DAG `weekly_model_training`: retreino SEMANAL com duas gates (dados e modelo).

    check_data_quality
      -> build_training_dataset
           -> train_baseline | train_logistic | train_boosting
                -> evaluate_models -> select_candidate -> model_quality_gate
                                                              |-- PASS -> register_and_activate
                                                              '-- FAIL -> keep_old_model
           -> train_forecast_model | train_anomaly_model | build_segments     (modelos auxiliares, em paralelo)

"Airflow orchestrates; it does not contain ML logic."  Este ficheiro so decide a ORDEM e o ramo. Toda a logica de ML esta em
workflows/train.py -> features/, models/, evaluation/. As mesmas funcoes correm sem Airflow: `python -m workflows.train`.

  * data quality FAIL        -> o treino NAO arranca (check_data_quality falha; tudo o resto fica upstream_failed);
  * model quality gate FAIL  -> o modelo novo NAO e ativado; o modelo ativo anterior continua.
Treinar semanalmente (e nao todos os dias) evita modelos novos a cada ruido e da tempo a que os labels cheguem.
"""

from __future__ import annotations

import re
from datetime import datetime

from airflow.providers.standard.operators.python import BranchPythonOperator, PythonOperator
from airflow.sdk import DAG

# Os modulos do projeto importam-se DENTRO das funcoes: o Airflow re-le este ficheiro com frequencia.


def _run_id(ctx) -> str:
    return "af-" + re.sub(r"[^A-Za-z0-9_-]", "-", ctx["run_id"])


def _step(name: str):
    def call(**ctx):
        from workflows import train

        return getattr(train, name)(_run_id(ctx))
    return call


def _gate_branch(**ctx):
    from workflows import train

    return "register_and_activate" if train.model_quality_gate(_run_id(ctx)) == "PASS" else "keep_old_model"


def _segments(**ctx):
    from workflows import train

    return train.build_segments_snapshot()


with DAG(
    dag_id="weekly_model_training",
    description="Retreino semanal: data quality gate -> baseline vs logistic vs boosting -> model quality gate -> registo",
    schedule="0 3 * * 1",              # segundas, 03:00
    start_date=datetime(2026, 11, 1),
    catchup=False,
    max_active_runs=1,
    tags=["aula09", "ml"],
) as dag:
    def op(name, fn=None, **kw):
        return PythonOperator(task_id=name, python_callable=fn or _step(name), **kw)

    check_dq = op("check_data_quality")
    dataset = op("build_training_dataset")
    baseline, logistic, boosting = op("train_baseline"), op("train_logistic"), op("train_boosting")
    evaluate, select = op("evaluate_models"), op("select_candidate")
    gate = BranchPythonOperator(task_id="model_quality_gate", python_callable=_gate_branch)
    register = op("register_and_activate")
    keep_old = op("keep_old_model")
    aux = [op("train_forecast_model"), op("train_anomaly_model"), op("build_segments", _segments)]
    done = PythonOperator(task_id="done", python_callable=lambda: "ok", trigger_rule="none_failed_min_one_success")

    check_dq >> dataset >> [baseline, logistic, boosting] >> evaluate >> select >> gate >> [register, keep_old]
    dataset >> aux
    [register, keep_old] >> done
    aux >> done
