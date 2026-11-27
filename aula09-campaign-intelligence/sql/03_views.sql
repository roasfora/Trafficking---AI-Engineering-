-- Aula 09 - views de leitura para o dashboard. O dashboard so LE; nunca treina nem calcula previsoes.

-- Modelos ativos (um por nome).
CREATE OR REPLACE VIEW ml.v_active_models AS
SELECT model_name, version, created_at, training_start, training_end, artifact_path, metrics
FROM ml.models WHERE is_active;

-- Ultimas previsoes de risco do modelo ativo, com contexto da campanha.
CREATE OR REPLACE VIEW ml.v_latest_risk AS
SELECT p.prediction_date, p.campaign_id, c.campaign_name, c.provider, c.traffic_source, c.geo,
       p.model_name, p.model_version, p.risk_probability, p.risk_band, p.top_drivers,
       f.spend_1d, f.roas_7d, f.cpc_1d, f.cr_1d, f.cr_7d
FROM ml.campaign_predictions p
JOIN ml.models m ON m.model_name = p.model_name AND m.version = p.model_version AND m.is_active
JOIN analytics.campaigns c USING (campaign_id)
LEFT JOIN ml.campaign_features_daily f ON f.campaign_id = p.campaign_id AND f.date = p.prediction_date
WHERE p.prediction_date = (SELECT max(prediction_date) FROM ml.campaign_predictions q
                           WHERE q.model_name = p.model_name AND q.model_version = p.model_version);

-- Previsoes de receita e anomalias do modelo ATIVO (versoes antigas nunca aparecem no dashboard).
CREATE OR REPLACE VIEW ml.v_forecasts_active AS
SELECT f.* FROM ml.forecasts f
JOIN ml.models m ON m.model_name = 'revenue_forecast' AND m.version = f.model_version AND m.is_active;

CREATE OR REPLACE VIEW ml.v_anomalies_active AS
SELECT a.date, a.campaign_id, c.campaign_name, c.provider, c.geo, a.score, a.is_anomaly, a.model_version, a.details
FROM ml.anomalies a
JOIN ml.models m ON m.model_name = 'anomaly_iforest' AND m.version = a.model_version AND m.is_active
JOIN analytics.campaigns c USING (campaign_id);

-- Receita diaria real (total).
CREATE OR REPLACE VIEW ml.v_daily_revenue AS
SELECT date, sum(revenue)::double precision AS revenue, sum(cost)::double precision AS spend
FROM analytics.campaign_performance_daily GROUP BY date;

-- Mes corrente: real ate agora + previsao dos dias restantes vs target de negocio.
-- Intervalo do mes: soma em quadratura das meias-larguras diarias (erros diarios tratados como independentes).
CREATE OR REPLACE VIEW ml.v_month_forecast AS
WITH last_fc AS (
    SELECT max(forecast_date) AS forecast_date FROM ml.v_forecasts_active WHERE metric = 'revenue'
), fut AS (
    SELECT date_trunc('month', f.target_date)::date AS month,
           sum(f.prediction) AS forecast_rest,
           sqrt(sum(power(f.prediction - f.lower_bound, 2))) AS lo_w,
           sqrt(sum(power(f.upper_bound - f.prediction, 2))) AS hi_w
    FROM ml.v_forecasts_active f JOIN last_fc l USING (forecast_date)
    WHERE f.metric = 'revenue' AND f.target_date > f.forecast_date
    GROUP BY 1
), act AS (
    SELECT date_trunc('month', date)::date AS month, sum(revenue) AS actual_mtd, max(date) AS last_actual
    FROM ml.v_daily_revenue GROUP BY 1
)
SELECT fut.month, act.actual_mtd, act.last_actual, fut.forecast_rest,
       act.actual_mtd + fut.forecast_rest                AS expected_month,
       act.actual_mtd + fut.forecast_rest - fut.lo_w     AS expected_month_lower,
       act.actual_mtd + fut.forecast_rest + fut.hi_w     AS expected_month_upper,
       t.target                                          AS month_target,
       act.actual_mtd + fut.forecast_rest - t.target     AS gap
FROM fut JOIN act USING (month)
LEFT JOIN ml.business_targets t ON t.month = fut.month AND t.metric = 'revenue';
