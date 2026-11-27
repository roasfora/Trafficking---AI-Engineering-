-- Aula 09 - schema `ml`: tudo o que o Machine Learning produz ou regista.
-- "Model Quality is data too": modelos, runs, metricas, monitorizacao e qualidade vivem em tabelas.
CREATE SCHEMA IF NOT EXISTS ml;

-- Grain: campaign_id x date. Todas as features usam dados ate D (inclusive). O target olha para D+1.
CREATE TABLE IF NOT EXISTS ml.campaign_features_daily (
    campaign_id         integer NOT NULL,
    date                date    NOT NULL,
    provider            text    NOT NULL,
    traffic_source      text    NOT NULL,
    geo                 text    NOT NULL,
    spend_1d            double precision,
    spend_3d_avg        double precision,
    spend_7d_avg        double precision,
    clicks_1d           double precision,
    clicks_3d_avg       double precision,
    ctr_1d              double precision,
    cpc_1d              double precision,
    cr_1d               double precision,
    roas_1d             double precision,
    cpc_3d              double precision,
    cr_3d               double precision,
    roas_3d             double precision,
    cpc_7d              double precision,
    cr_7d               double precision,
    roas_7d             double precision,
    spend_change_3d     double precision,
    cpc_change_3d       double precision,
    cr_change_3d        double precision,
    cr_vs_7d            double precision,
    campaign_age_days   integer,
    day_of_week         integer,
    -- label: ROAS(D+1) < 1. NULL no ultimo dia (D+1 ainda nao aconteceu): essas linhas nunca entram no treino.
    underperform_tomorrow smallint,
    built_at            timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (campaign_id, date)
);

-- Registo simples de modelos (sem MLflow). Uma linha = uma versao.
CREATE TABLE IF NOT EXISTS ml.models (
    model_name     text        NOT NULL,
    version        integer     NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now(),
    training_start date,
    training_end   date,
    artifact_path  text        NOT NULL,
    metrics        jsonb       NOT NULL DEFAULT '{}'::jsonb,
    status         text        NOT NULL CHECK (status IN ('candidate','active','retired','rejected')),
    is_active      boolean     NOT NULL DEFAULT false,
    PRIMARY KEY (model_name, version)
);
-- No maximo UMA versao ativa por modelo, garantido pela base de dados.
CREATE UNIQUE INDEX IF NOT EXISTS ux_models_one_active ON ml.models (model_name) WHERE is_active;

-- Cada treino deixa um registo, passe ou falhe a gate.
CREATE TABLE IF NOT EXISTS ml.model_runs (
    run_id           text PRIMARY KEY,
    model_name       text        NOT NULL,
    started_at       timestamptz NOT NULL DEFAULT now(),
    finished_at      timestamptz,
    train_start      date,
    train_end        date,
    validation_start date,
    validation_end   date,
    test_start       date,
    test_end         date,
    metrics          jsonb       NOT NULL DEFAULT '{}'::jsonb,
    status           text        NOT NULL,     -- RUNNING | PASS | FAIL | BLOCKED
    artifact_path    text,
    details          jsonb       NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS ml.campaign_predictions (
    prediction_date  date        NOT NULL,     -- dia D em que a previsao foi feita; prevê o ROAS de D+1
    campaign_id      integer     NOT NULL,
    model_name       text        NOT NULL,
    model_version    integer     NOT NULL,
    risk_probability double precision NOT NULL,
    risk_band        text        NOT NULL CHECK (risk_band IN ('HIGH','MEDIUM','LOW')),
    top_drivers      jsonb       NOT NULL DEFAULT '[]'::jsonb,
    created_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (prediction_date, campaign_id, model_name, model_version)
);

CREATE TABLE IF NOT EXISTS ml.forecasts (
    forecast_date   date        NOT NULL,      -- dia em que a previsao foi feita
    target_date     date        NOT NULL,      -- dia previsto
    metric          text        NOT NULL,
    model_version   integer     NOT NULL,
    prediction      double precision NOT NULL,
    lower_bound     double precision NOT NULL,
    upper_bound     double precision NOT NULL,
    business_target double precision,          -- ritmo diario do target mensal (target / dias do mes)
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (forecast_date, target_date, metric, model_version)
);

CREATE TABLE IF NOT EXISTS ml.anomalies (
    date          date    NOT NULL,
    campaign_id   integer NOT NULL,
    score         double precision NOT NULL,
    is_anomaly    boolean NOT NULL,
    model_version integer NOT NULL,
    details       jsonb   NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (date, campaign_id, model_version)
);

CREATE TABLE IF NOT EXISTS ml.campaign_clusters (
    snapshot_date date    NOT NULL,
    campaign_id   integer NOT NULL,
    cluster_id    integer NOT NULL,
    cluster_label text    NOT NULL,
    details       jsonb   NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (snapshot_date, campaign_id)
);

-- Data drift, prediction drift e model performance drift. (Data Quality vive em dq_gate_results.)
CREATE TABLE IF NOT EXISTS ml.monitoring_results (
    id            bigserial PRIMARY KEY,
    checked_at    timestamptz NOT NULL DEFAULT now(),
    as_of_date    date        NOT NULL,
    monitor_type  text        NOT NULL CHECK (monitor_type IN ('data_drift','prediction_drift','model_performance')),
    model_name    text        NOT NULL,
    model_version integer,
    subject       text        NOT NULL,        -- feature, 'risk_probability', 'roc_auc'...
    metric        text        NOT NULL,
    value         double precision,
    threshold     double precision,
    status        text        NOT NULL CHECK (status IN ('OK','WARN','ALERT')),
    details       jsonb       NOT NULL DEFAULT '{}'::jsonb
);

-- Gate de qualidade de dados (versao simplificada da Aula 08).
CREATE TABLE IF NOT EXISTS ml.dq_gate_results (
    id          bigserial PRIMARY KEY,
    checked_at  timestamptz NOT NULL DEFAULT now(),
    gate_run_id text        NOT NULL,
    as_of_date  date        NOT NULL,
    check_name  text        NOT NULL,
    severity    text        NOT NULL CHECK (severity IN ('critical','warning')),
    status      text        NOT NULL CHECK (status IN ('PASS','WARN','FAIL')),
    observed    double precision,
    expected    text,
    message     text,
    gate_status text        NOT NULL           -- PASS | WARN | FAIL: resultado agregado da gate
);

CREATE TABLE IF NOT EXISTS ml.business_targets (
    month   date NOT NULL,                     -- primeiro dia do mes
    metric  text NOT NULL,
    target  double precision NOT NULL,
    PRIMARY KEY (month, metric)
);
