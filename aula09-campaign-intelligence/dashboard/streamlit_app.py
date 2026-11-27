"""Campaign Intelligence - Predict . Monitor . Prioritize.

O dashboard so LE da base de dados (ml.* e analytics.*). Nao treina, nao preve, nao importa scikit-learn:
"The dashboard visualizes predictions; it does not create them." Quem cria sao os workflows (treino semanal, inferencia diaria).

    python -m streamlit run dashboard/streamlit_app.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

from common import db

st.set_page_config(page_title="Campaign Intelligence", page_icon="📈", layout="wide")

FEATURE_LABELS = {
    "spend_1d": "Spend 1d", "spend_3d_avg": "Spend 3d avg", "spend_7d_avg": "Spend 7d avg", "clicks_1d": "Clicks 1d",
    "clicks_3d_avg": "Clicks 3d avg", "ctr_1d": "CTR 1d", "cpc_1d": "CPC 1d", "cr_1d": "CR 1d", "roas_1d": "ROAS 1d",
    "cpc_3d": "CPC 3d", "cr_3d": "CR 3d", "roas_3d": "ROAS 3d", "cpc_7d": "CPC 7d", "cr_7d": "CR 7d", "roas_7d": "ROAS 7d",
    "spend_change_3d": "Spend change 3d", "cpc_change_3d": "CPC change 3d", "cr_change_3d": "CR change 3d", "cr_vs_7d": "CR vs 7d",
    "campaign_age_days": "Campaign age", "provider": "Provider", "traffic_source": "Traffic source", "geo": "Geo", "day_of_week": "Day of week",
}
BAND_COLORS = {"HIGH": "#e5484d", "MEDIUM": "#f5a524", "LOW": "#30a46c"}
BAND_ORDER = ["HIGH", "MEDIUM", "LOW"]


@st.cache_data(ttl=20, show_spinner=False)
def q(sql: str, params: tuple = ()) -> pd.DataFrame:
    with db.connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    df = pd.DataFrame(rows)
    for c in df.columns:                                   # Decimal -> float (o Altair nao percebe Decimal)
        if df[c].dtype == object and len(df) and df[c].map(lambda x: x.__class__.__name__ == "Decimal").any():
            df[c] = df[c].astype(float)
    return df


def drivers_text(drivers) -> str:
    """'ROAS 7d (+0.31) . CPC 1d (+0.12)': positivo = empurra o risco para cima. Nao e causalidade."""
    return " | ".join(f"{FEATURE_LABELS.get(d['feature'], d['feature'])} ({d['contribution']:+.2f})" for d in (drivers or []))


def eur(x) -> str:
    return "-" if x is None or pd.isna(x) else f"{x:,.0f} €".replace(",", " ")


# --------------------------------------------------------------------------- dados
try:
    active = q("SELECT * FROM ml.v_active_models")
    daily_rev = q("SELECT * FROM ml.v_daily_revenue ORDER BY date")
except Exception as e:                                    # base sem schemas / sem ligacao
    st.title("Campaign Intelligence")
    st.error(f"Nao consegui ler a base de dados: {e}")
    st.stop()

st.title("Campaign Intelligence")
st.caption("Predict · Monitor · Prioritize")

if active.empty or daily_rev.empty:
    st.warning("Ainda nao ha modelos ativos. Corre `python -m data.generate_dataset --init-schema`, "
               "`python -m workflows.train` e `python -m workflows.daily`.")
    st.stop()

as_of = pd.to_datetime(daily_rev["date"]).max()
risk = q("SELECT * FROM ml.v_latest_risk")
month = q("SELECT * FROM ml.v_month_forecast ORDER BY month DESC LIMIT 1")
anoms_all = q("SELECT * FROM ml.v_anomalies_active")
risk_model = active[active["model_name"] == "campaign_risk"]
risk_meta = risk_model.iloc[0] if len(risk_model) else None
risk_metrics = (risk_meta["metrics"] if risk_meta is not None else {}) or {}

anoms_today = anoms_all[(pd.to_datetime(anoms_all["date"]) == as_of) & anoms_all["is_anomaly"]] if len(anoms_all) else anoms_all
high_n = int((risk["risk_band"] == "HIGH").sum()) if len(risk) else 0

# --------------------------------------------------------------------------- KPIs
k = st.columns(6)
if len(month):
    m = month.iloc[0]
    k[0].metric("Expected Month Revenue", eur(m["expected_month"]),
                help=f"Actual so far ({eur(m['actual_mtd'])}) + forecast for the remaining days. 90% interval: {eur(m['expected_month_lower'])} – {eur(m['expected_month_upper'])}")
    k[1].metric("Business Target", eur(m["month_target"]))
    gap = m["gap"]
    k[2].metric("Forecast Gap", eur(gap), delta=None if pd.isna(m["month_target"]) else f"{gap / m['month_target']:+.1%}")
else:
    for i, t in enumerate(("Expected Month Revenue", "Business Target", "Forecast Gap")):
        k[i].metric(t, "-")
k[3].metric("High Risk Campaigns", high_n)
k[4].metric("Anomalies Today", len(anoms_today))
k[5].metric("Active Model", f"campaign_risk v{int(risk_meta['version'])}" if risk_meta is not None else "-",
            help=f"Algorithm: {risk_metrics.get('algorithm', '-')}")
st.caption(f"Data as of {as_of.date()} · predictions are for the next day (D+1)")

tab_over, tab_risk, tab_fc, tab_anom, tab_health, tab_seg = st.tabs(
    ["Overview", "Campaign Risk", "Forecast", "Anomalies", "Model Health", "Segments"])

# --------------------------------------------------------------------------- forecast (dados partilhados Overview/Forecast)
fc = q("SELECT target_date, forecast_date, prediction, lower_bound, upper_bound, business_target FROM ml.v_forecasts_active "
       "WHERE metric = 'revenue' ORDER BY target_date, forecast_date")
if len(fc):
    fc["target_date"] = pd.to_datetime(fc["target_date"])
    fc["forecast_date"] = pd.to_datetime(fc["forecast_date"])
    last_fd = fc["forecast_date"].max()
    future = fc[(fc["forecast_date"] == last_fd) & (fc["target_date"] > as_of)].copy()
    back = fc[(fc["target_date"] <= as_of) & (fc["forecast_date"] == fc["target_date"] - pd.Timedelta(days=1))].copy()
else:
    future, back = fc.copy(), fc.copy()
daily_rev["date"] = pd.to_datetime(daily_rev["date"])

# --------------------------------------------------------------------------- 1. OVERVIEW
with tab_over:
    c1, c2 = st.columns([3, 2])
    with c1:
        st.subheader("Actual vs Forecast vs Target (cumulative, current month)")
        if len(month) and len(future):
            m0 = pd.Timestamp(month.iloc[0]["month"])
            act = daily_rev[(daily_rev["date"] >= m0) & (daily_rev["date"] <= as_of)].copy()
            act["cum"] = act["revenue"].cumsum()
            base = float(act["cum"].iloc[-1])
            f = future.sort_values("target_date").copy()
            f["cum"] = base + f["prediction"].cumsum()
            f["lo"] = f["cum"] - np.sqrt(((f["prediction"] - f["lower_bound"]) ** 2).cumsum())
            f["hi"] = f["cum"] + np.sqrt(((f["upper_bound"] - f["prediction"]) ** 2).cumsum())
            start = pd.DataFrame({"target_date": [as_of], "cum": [base], "lo": [base], "hi": [base]})
            f = pd.concat([start, f[["target_date", "cum", "lo", "hi"]]])
            target = float(month.iloc[0]["month_target"]) if pd.notna(month.iloc[0]["month_target"]) else None
            band = alt.Chart(f).mark_area(opacity=0.2, color="#4c9aff").encode(x="target_date:T", y="lo:Q", y2="hi:Q")
            fline = alt.Chart(f).mark_line(strokeDash=[6, 4], color="#4c9aff").encode(x=alt.X("target_date:T", title=None), y=alt.Y("cum:Q", title="Revenue (€)"))
            aline = alt.Chart(act).mark_line(color="#e6e6e6").encode(x="date:T", y="cum:Q")
            layers = [band, fline, aline]
            if target:
                layers.append(alt.Chart(pd.DataFrame({"y": [target]})).mark_rule(color="#e5484d", strokeDash=[2, 2]).encode(y="y:Q"))
            st.altair_chart(alt.layer(*layers).properties(height=300), width="stretch")
            st.caption("White = actual · dashed blue = forecast with 90% interval · red = monthly target")
        else:
            st.info("No forecast available yet.")
    with c2:
        st.subheader("High Risk Campaigns")
        hi = risk[risk["risk_band"] == "HIGH"].sort_values("risk_probability", ascending=False) if len(risk) else risk
        if len(hi):
            st.dataframe(hi[["campaign_name", "provider", "risk_probability"]].rename(columns={"campaign_name": "Campaign", "provider": "Provider", "risk_probability": "Risk"}),
                         hide_index=True, width="stretch", column_config={"Risk": st.column_config.ProgressColumn("Risk", format="%.0f%%", min_value=0, max_value=1)})
        else:
            st.success("No HIGH risk campaigns.")
        st.subheader("Anomalies today")
        if len(anoms_today):
            st.dataframe(anoms_today[["campaign_name", "score"]].rename(columns={"campaign_name": "Campaign", "score": "Score"}).sort_values("Score", ascending=False),
                         hide_index=True, width="stretch")
        else:
            st.success("No anomalies today.")
    st.subheader("Model status")
    ms = active[["model_name", "version", "created_at"]].rename(columns={"model_name": "Model", "version": "Version", "created_at": "Activated/created"})
    runs_last = q("SELECT run_id, model_name, status, finished_at FROM ml.model_runs ORDER BY started_at DESC LIMIT 1")
    dq_last = q("SELECT gate_status, checked_at FROM ml.dq_gate_results ORDER BY id DESC LIMIT 1")
    cc = st.columns([3, 2])
    cc[0].dataframe(ms, hide_index=True, width="stretch")
    cc[1].markdown(f"**Last data quality gate:** {dq_last.iloc[0]['gate_status'] if len(dq_last) else '-'}  \n"
                   f"**Last training run:** {runs_last.iloc[0]['status'] if len(runs_last) else '-'}")

# --------------------------------------------------------------------------- 2. CAMPAIGN RISK
with tab_risk:
    st.subheader("Campaign Risk — P(ROAS tomorrow < 1)")
    if risk.empty:
        st.info("No predictions yet.")
    else:
        f1, f2, f3 = st.columns(3)
        prov = f1.multiselect("Provider", sorted(risk["provider"].unique()))
        geo = f2.multiselect("Geo", sorted(risk["geo"].unique()))
        band = f3.multiselect("Risk band", BAND_ORDER)
        v = risk.copy()
        if prov: v = v[v["provider"].isin(prov)]
        if geo: v = v[v["geo"].isin(geo)]
        if band: v = v[v["risk_band"].isin(band)]
        v = v.sort_values("risk_probability", ascending=False)
        v["Top Drivers"] = v["top_drivers"].map(drivers_text)
        show = v[["campaign_name", "provider", "spend_1d", "roas_7d", "risk_probability", "risk_band", "Top Drivers"]].rename(columns={
            "campaign_name": "Campaign", "provider": "Provider", "spend_1d": "Spend", "roas_7d": "ROAS 7d",
            "risk_probability": "Risk Probability", "risk_band": "Risk Band"})
        st.dataframe(show, hide_index=True, width="stretch", column_config={
            "Risk Probability": st.column_config.ProgressColumn("Risk Probability", format="%.0f%%", min_value=0, max_value=1),
            "Spend": st.column_config.NumberColumn(format="%.0f €"), "ROAS 7d": st.column_config.NumberColumn(format="%.2f")})
        st.divider()
        st.subheader("Drill-down")
        if len(v):
            pick = st.selectbox("Campaign", v["campaign_name"].tolist(), key="risk_pick")
            row = v[v["campaign_name"] == pick].iloc[0]
            d1, d2 = st.columns([1, 2])
            d1.metric("Risk", f"{row['risk_probability']:.0%}", help="Probability that ROAS tomorrow is below 1")
            d1.markdown(f"**Band:** {row['risk_band']}  \n**Provider:** {row['provider']} · **Geo:** {row['geo']}")
            drv = pd.DataFrame(row["top_drivers"] or [])
            if len(drv):
                drv["label"] = drv["feature"].map(lambda x: FEATURE_LABELS.get(x, x))
                ch = alt.Chart(drv).mark_bar().encode(
                    x=alt.X("contribution:Q", title="Contribution to risk (log-odds)"), y=alt.Y("label:N", sort="-x", title=None),
                    color=alt.condition(alt.datum.contribution > 0, alt.value("#e5484d"), alt.value("#30a46c")),
                    tooltip=["label", "contribution", "value"]).properties(height=160)
                d2.altair_chart(ch, width="stretch")
            hist = q("SELECT date, cost::float AS spend, revenue::float / nullif(cost::float, 0) AS roas FROM analytics.campaign_performance_daily "
                     "WHERE campaign_id = %s ORDER BY date DESC LIMIT 30", (int(row["campaign_id"]),))
            if len(hist):
                hist["date"] = pd.to_datetime(hist["date"])
                rl = alt.Chart(hist).mark_line(point=True).encode(x=alt.X("date:T", title=None), y=alt.Y("roas:Q", title="ROAS (daily)")).properties(height=160)
                one = alt.Chart(pd.DataFrame({"y": [1.0]})).mark_rule(color="#e5484d", strokeDash=[4, 4]).encode(y="y:Q")
                st.altair_chart(rl + one, width="stretch")
        st.warning("⚠️ Important to model ≠ causal effect. Drivers show what the model uses to predict, not what causes the risk. "
                   "Prediction is not the decision: nothing here pauses or changes a campaign.")

# --------------------------------------------------------------------------- 3. FORECAST
with tab_fc:
    st.subheader("Revenue forecast")
    if future.empty:
        st.info("No forecast available yet.")
    else:
        hist_days = daily_rev[daily_rev["date"] > as_of - pd.Timedelta(days=30)]
        bk = back[back["target_date"] > as_of - pd.Timedelta(days=30)]
        fut_line = pd.concat([bk[["target_date", "prediction", "lower_bound", "upper_bound"]], future[["target_date", "prediction", "lower_bound", "upper_bound"]]])
        x = alt.X("target_date:T", title=None)
        band = alt.Chart(fut_line).mark_area(opacity=0.2, color="#4c9aff").encode(x=x, y=alt.Y("lower_bound:Q", title="Daily revenue (€)", scale=alt.Scale(zero=False)), y2="upper_bound:Q")
        fl = alt.Chart(fut_line).mark_line(color="#4c9aff", strokeDash=[6, 3]).encode(x=x, y="prediction:Q")
        al = alt.Chart(hist_days).mark_line(color="#e6e6e6").encode(x="date:T", y="revenue:Q")
        layers = [band, fl, al]
        pace = fc["business_target"].dropna()
        if len(pace):
            layers.append(alt.Chart(pd.DataFrame({"y": [float(pace.iloc[-1])]})).mark_rule(color="#e5484d", strokeDash=[2, 2]).encode(y="y:Q"))
        st.altair_chart(alt.layer(*layers).properties(height=340), width="stretch")
        st.caption("White = actual · blue = forecast (past days: one-step-ahead backtest; future days: recursive) with 90% interval · red = daily pace of the monthly target")
        if len(month):
            m = month.iloc[0]
            a, b, c = st.columns(3)
            a.metric("Forecast (month)", eur(m["expected_month"]))
            b.metric("Gap vs target", eur(m["gap"]))
            c.metric("Interval (month)", f"{eur(m['expected_month_lower'])} – {eur(m['expected_month_upper'])}")
        t = future.sort_values("target_date")[["target_date", "prediction", "lower_bound", "upper_bound", "business_target"]].copy()
        t["gap_vs_daily_pace"] = t["prediction"] - t["business_target"]
        t["target_date"] = t["target_date"].dt.date
        st.dataframe(t.rename(columns={"target_date": "Date", "prediction": "Forecast", "lower_bound": "Lower", "upper_bound": "Upper",
                                       "business_target": "Daily target pace", "gap_vs_daily_pace": "Gap"}).round(0),
                     hide_index=True, width="stretch")
        fm = (active[active["model_name"] == "revenue_forecast"].iloc[0]["metrics"] if (active["model_name"] == "revenue_forecast").any() else {}) or {}
        if fm.get("test"):
            st.caption(f"Held-out test (Nov): Ridge MAE {fm['test']['ridge']['mae']:.0f} € / MAPE {fm['test']['ridge']['mape']:.1f}% vs seasonal naive "
                       f"MAE {fm['test']['baseline']['mae']:.0f} € / MAPE {fm['test']['baseline']['mape']:.1f}%. A forecast is a range, not a number.")

# --------------------------------------------------------------------------- 4. ANOMALIES
with tab_anom:
    st.subheader("Anomalies")
    st.caption("Anomaly ≠ error: it can be a data problem, a tracking issue, or a campaign that really changed. A person has to look.")
    days = sorted(pd.to_datetime(anoms_all["date"]).dt.date.unique(), reverse=True) if len(anoms_all) else []
    if not days:
        st.info("No anomaly scores yet.")
    else:
        day = st.selectbox("Date", days, key="anom_day")
        a = anoms_all[(pd.to_datetime(anoms_all["date"]).dt.date == day) & anoms_all["is_anomaly"]].copy()
        if a.empty:
            st.success("No anomalies on this date.")
        else:
            def det(r, k, f="value"):
                return (r["details"] or {}).get(k, {}).get(f)
            a["Spend"], a["CPC"] = a.apply(det, axis=1, k="spend"), a.apply(det, axis=1, k="cpc")
            a["CR"], a["ROAS"] = a.apply(det, axis=1, k="cr"), a.apply(det, axis=1, k="roas")
            a = a.sort_values("score", ascending=False)
            st.dataframe(a[["campaign_name", "score", "Spend", "CPC", "CR", "ROAS"]].rename(columns={"campaign_name": "Campaign", "score": "Score"}),
                         hide_index=True, width="stretch", column_config={"Score": st.column_config.NumberColumn(format="%.2f"),
                         "Spend": st.column_config.NumberColumn(format="%.0f €"), "CPC": st.column_config.NumberColumn(format="%.3f"),
                         "CR": st.column_config.NumberColumn(format="%.2f%%"), "ROAS": st.column_config.NumberColumn(format="%.2f")})
            pick = st.selectbox("Drill-down: campaign", a["campaign_name"].tolist(), key="anom_pick")
            r = a[a["campaign_name"] == pick].iloc[0]
            vs = pd.DataFrame([{"metric": k.upper(), "x_normal": (r["details"] or {}).get(k, {}).get("vs_normal")} for k in ("spend", "clicks", "cpc", "ctr", "cr", "roas")])
            st.markdown(f"**{pick}** — each metric vs its own median of the previous 28 days (1.0 = normal)")
            st.altair_chart(alt.Chart(vs).mark_bar().encode(x=alt.X("x_normal:Q", title="× normal"), y=alt.Y("metric:N", sort=None, title=None),
                            color=alt.condition((alt.datum.x_normal > 1.5) | (alt.datum.x_normal < 0.67), alt.value("#f5a524"), alt.value("#6e7681"))).properties(height=200),
                            width="stretch")
            h = q("SELECT date, cost::float AS spend, revenue::float / nullif(cost::float,0) AS roas, cost::float / nullif(clicks,0) AS cpc, "
                  "conversions::float / nullif(clicks,0) AS cr FROM analytics.campaign_performance_daily WHERE campaign_id = %s ORDER BY date DESC LIMIT 45", (int(r["campaign_id"]),))
            h["date"] = pd.to_datetime(h["date"])
            cols = st.columns(4)
            for col, metric in zip(cols, ("spend", "cpc", "cr", "roas")):
                ch = alt.Chart(h).mark_line().encode(x=alt.X("date:T", title=None), y=alt.Y(f"{metric}:Q", title=metric.upper(), scale=alt.Scale(zero=False)))
                mark = alt.Chart(h[h["date"] == pd.Timestamp(day)]).mark_point(color="#e5484d", size=90, filled=True).encode(x="date:T", y=f"{metric}:Q")
                col.altair_chart((ch + mark).properties(height=150), width="stretch")

# --------------------------------------------------------------------------- 5. MODEL HEALTH
with tab_health:
    st.subheader("Active model")
    if risk_meta is None:
        st.info("No active risk model.")
    else:
        t = risk_metrics.get("test", {})
        a, b, c, d, e, f = st.columns(6)
        a.metric("Active Model", risk_meta["model_name"])
        b.metric("Version", f"v{int(risk_meta['version'])} ({risk_metrics.get('algorithm', '-')})")
        c.metric("Training Date", str(pd.Timestamp(risk_meta["created_at"]).date()))
        d.metric("ROC-AUC", f"{t.get('roc_auc', float('nan')):.3f}")
        e.metric("Precision", f"{t.get('precision', float('nan')):.3f}")
        f.metric("Recall", f"{t.get('recall', float('nan')):.3f}")
        st.caption(f"F1 {t.get('f1', float('nan')):.3f} · accuracy {t.get('accuracy', float('nan')):.3f} (accuracy alone is misleading: ~{(t.get('positive_rate') or 0):.0%} of cases are positive) · "
                   f"metrics on the held-out TEST period · trained until {risk_meta['training_end']}")
        base = risk_metrics.get("baseline", {}).get("test", {})
        if base:
            cmp_ = pd.DataFrame([{"Model": "Baseline (CR drop rule)", **{k: base.get(k) for k in ("roc_auc", "precision", "recall", "f1")}},
                                 {"Model": f"{risk_metrics.get('algorithm', 'model')}", **{k: t.get(k) for k in ("roc_auc", "precision", "recall", "f1")}}])
            st.dataframe(cmp_.rename(columns={"roc_auc": "ROC-AUC", "precision": "Precision", "recall": "Recall", "f1": "F1"}), hide_index=True, width="stretch")
        gate = risk_metrics.get("gate", {})
        if gate:
            st.markdown("**Model quality gate:** " + gate.get("status", "-") + " — " + " · ".join(f"{c['name']} {c['observed']} ({c['required']})" for c in gate.get("checks", [])))
        cm = t.get("confusion_matrix")
        imp = pd.DataFrame(risk_metrics.get("global_importance", []))
        l, r = st.columns(2)
        if cm:
            l.markdown("**Confusion matrix (test)**")
            l.dataframe(pd.DataFrame([[cm["tn"], cm["fp"]], [cm["fn"], cm["tp"]]], index=["actual OK", "actual underperform"], columns=["pred OK", "pred risk"]), width="stretch")
        if len(imp):
            imp["label"] = imp["feature"].map(lambda x: FEATURE_LABELS.get(x, x))
            r.markdown("**Permutation importance (global)**")
            r.altair_chart(alt.Chart(imp.head(8)).mark_bar().encode(x=alt.X("importance:Q", title="ROC-AUC drop when shuffled"), y=alt.Y("label:N", sort="-x", title=None)).properties(height=220), width="stretch")
            r.caption("Important to model ≠ causal effect.")
    st.subheader("Model runs history")
    runs = q("SELECT run_id, model_name, status, started_at, finished_at, train_start, train_end, validation_start, validation_end, test_start, test_end, "
             "metrics->'test'->>'roc_auc' AS roc_auc, details->>'action' AS action FROM ml.model_runs ORDER BY started_at DESC LIMIT 30")
    st.dataframe(runs, hide_index=True, width="stretch")
    st.caption("Model Quality is data too: every training run, passed or failed, is a row.")
    x, y = st.columns(2)
    x.subheader("Monitoring")
    mon = q("SELECT as_of_date, monitor_type, subject, metric, round(value::numeric, 3) AS value, threshold, status FROM ml.monitoring_results "
            "WHERE as_of_date = (SELECT max(as_of_date) FROM ml.monitoring_results) ORDER BY (status = 'OK'), monitor_type, value DESC NULLS LAST")
    x.dataframe(mon, hide_index=True, width="stretch")
    x.caption("Data Quality: is the data valid? · Data drift: does it still look like the training data? · Prediction drift: are predictions changing? · Performance drift: is the model getting worse?")
    y.subheader("Data quality gate")
    dqr = q("SELECT check_name, severity, status, observed, message FROM ml.dq_gate_results WHERE gate_run_id = (SELECT gate_run_id FROM ml.dq_gate_results ORDER BY id DESC LIMIT 1) ORDER BY id")
    y.dataframe(dqr, hide_index=True, width="stretch")

# --------------------------------------------------------------------------- 6. SEGMENTS
with tab_seg:
    st.subheader("Campaign segments (KMeans, k=4, last 30 days)")
    seg = q("SELECT c.campaign_name, c.provider, k.cluster_id, k.cluster_label, (k.details->>'cpc')::float AS cpc, (k.details->>'roas')::float AS roas, "
            "(k.details->>'spend_per_day')::float AS spend_per_day FROM ml.campaign_clusters k JOIN analytics.campaigns c USING (campaign_id) "
            "WHERE k.snapshot_date = (SELECT max(snapshot_date) FROM ml.campaign_clusters)")
    if seg.empty:
        st.info("No segments yet. Run the weekly training.")
    else:
        st.altair_chart(alt.Chart(seg).mark_circle(opacity=0.8).encode(
            x=alt.X("cpc:Q", title="CPC (€)", scale=alt.Scale(zero=False)), y=alt.Y("roas:Q", title="ROAS", scale=alt.Scale(zero=False)),
            size=alt.Size("spend_per_day:Q", title="Spend / day"), color=alt.Color("cluster_label:N", title="Segment"),
            tooltip=["campaign_name", "provider", "cluster_label", "cpc", "roas", "spend_per_day"]).properties(height=420), width="stretch")
        st.dataframe(seg.groupby("cluster_label").agg(campaigns=("campaign_name", "count"), avg_roas=("roas", "mean"), avg_cpc=("cpc", "mean"),
                                                      avg_spend_day=("spend_per_day", "mean")).round(2).reset_index(), hide_index=True, width="stretch")
        st.caption("Cluster names are our pedagogical labels on the centroids; the algorithm only produces numbers 0–3.")
