-- Aula 09 - schema `analytics`: a camada canonica (a mesma ideia das Aulas 07 e 08).
-- O ML LE daqui; nunca escreve aqui.
CREATE SCHEMA IF NOT EXISTS analytics;

CREATE TABLE IF NOT EXISTS analytics.providers (
    provider     text PRIMARY KEY,
    display_name text NOT NULL,
    short_code   text NOT NULL
);

CREATE TABLE IF NOT EXISTS analytics.campaigns (
    campaign_id    integer PRIMARY KEY,
    campaign_name  text NOT NULL UNIQUE,
    provider       text NOT NULL REFERENCES analytics.providers(provider),
    traffic_source text NOT NULL,
    geo            text NOT NULL,
    start_date     date NOT NULL
);

-- Grain: campaign_id x date. SEM primary key de proposito: o data quality gate tem de conseguir
-- detetar duplicados (se a BD os impedisse, o check "duplicate_grain" seria decorativo).
CREATE TABLE IF NOT EXISTS analytics.campaign_performance_daily (
    date           date    NOT NULL,
    campaign_id    integer NOT NULL,
    campaign_name  text    NOT NULL,
    provider       text    NOT NULL,
    traffic_source text    NOT NULL,
    geo            text    NOT NULL,
    impressions    bigint,
    clicks         bigint,
    conversions    bigint,
    cost           numeric(14,4),
    revenue        numeric(14,4),
    profit         numeric(14,4)
);
CREATE INDEX IF NOT EXISTS ix_cpd_campaign_date ON analytics.campaign_performance_daily (campaign_id, date);

-- Gasto diario por provider segundo uma fonte independente (reconciliacao, como na Aula 08).
CREATE TABLE IF NOT EXISTS analytics.daily_control (
    date           date NOT NULL,
    provider       text NOT NULL,
    spend_reported numeric(14,4) NOT NULL,
    PRIMARY KEY (date, provider)
);
