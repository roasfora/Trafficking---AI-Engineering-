import csv
import datetime as dt

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.models import MetricsQuery
from app.tools.metrics import compute_metric, get_campaign_metrics_impl

Y = dt.date(2026, 12, 10)


def q(provider, metric, start=Y, end=Y):
    return MetricsQuery(provider=provider, metric=metric, start_date=start, end_date=end)


def rows_for(provider, start, end):
    with open(Settings(_env_file=None).data_dir / "campaigns.csv") as f:
        return [r for r in csv.DictReader(f) if r["provider"] == provider and start <= dt.date.fromisoformat(r["date"]) <= end]


def test_dataset_provider_availability_and_determinism():
    s = Settings(_env_file=None)
    all_rows = list(csv.DictReader(open(s.data_dir / "campaigns.csv")))
    assert {r["provider"] for r in all_rows} == {"erobella", "trafficjunky", "voluum"}
    assert all(r["revenue_eur"] == "" for r in all_rows if r["provider"] != "voluum")
    assert all(r["revenue_eur"] != "" for r in all_rows if r["provider"] == "voluum")
    from data import generate_synthetic_data as g
    assert g.build_rows() == g.build_rows()


def test_spend_matches_independent_sum():
    out = get_campaign_metrics_impl(q("trafficjunky", "spend"))
    expected = round(sum(float(r["cost_eur"]) for r in rows_for("trafficjunky", Y, Y)), 2)
    assert out["rows"][0]["value"] == expected


def test_tj_drop_is_calculated_and_has_fewer_campaigns():
    row = get_campaign_metrics_impl(q("trafficjunky", "spend"))["rows"][0]
    assert row["change_vs_baseline_pct"] < -15
    assert row["campaigns_with_data_on_end_date"] == 7 and row["baseline"]["avg_campaigns_per_day"] == 9.0


def test_cpc_is_ratio_of_sums_not_average_of_cpcs():
    start = Y - dt.timedelta(days=6)
    rs = rows_for("erobella", start, Y)
    ratio_of_sums = sum(float(r["cost_eur"]) for r in rs) / sum(int(r["clicks"]) for r in rs)
    avg_of_ratios = sum(float(r["cost_eur"]) / int(r["clicks"]) for r in rs) / len(rs)
    got = get_campaign_metrics_impl(q("erobella", "cpc", start, Y))["rows"][0]["value"]
    assert got == pytest.approx(ratio_of_sums, abs=1e-4) and abs(got - avg_of_ratios) > 1e-6


def test_compute_metric_formulas():
    rows = [dict(impressions=1000, clicks=100, conversions=10, cost_eur=50.0, revenue_eur=100.0),
            dict(impressions=500, clicks=300, conversions=30, cost_eur=150.0, revenue_eur=200.0)]
    assert compute_metric("cpc", rows, 1) == (0.5, "EUR")
    assert compute_metric("ctr", rows, 1)[0] == pytest.approx(400 / 1500)
    assert compute_metric("cr", rows, 1)[0] == 0.1
    assert compute_metric("roas", rows, 1)[0] == 1.5
    assert compute_metric("cpc", [dict(clicks=0, cost_eur=5.0, impressions=1, conversions=0, revenue_eur=None)], 1)[0] is None


def test_roas_only_for_voluum_and_null_not_zero():
    tj = get_campaign_metrics_impl(q("trafficjunky", "roas"))["rows"][0]
    assert tj["value"] is None and "does not report revenue" in tj["note"]
    assert get_campaign_metrics_impl(q("voluum", "roas"))["rows"][0]["value"] > 0
    both = get_campaign_metrics_impl(q("all", "roas"))["rows"]
    assert {r["provider"]: r["value"] is None for r in both} == {"erobella": True, "trafficjunky": True, "voluum": False}


def test_no_data_is_not_zero():
    old = dt.date(2026, 1, 15)
    row = get_campaign_metrics_impl(q("trafficjunky", "spend", old, old))["rows"][0]
    assert row["value"] is None and "no data" in row["note"]


@pytest.mark.parametrize("kw", [
    dict(provider="google", metric="spend"), dict(provider="voluum", metric="revenue_per_visit"),
    dict(provider="voluum", metric="spend", start_date="2026-12-10", end_date="2026-12-01"),
    dict(provider="voluum", metric="spend", start_date="2026-10-01", end_date="2026-12-10"),
    dict(provider="voluum", metric="spend", start_date="ontem", end_date="hoje"),
    dict(provider="voluum", metric="spend", sql="DROP TABLE x"),
])
def test_invalid_queries_rejected(kw):
    base = dict(start_date="2026-12-10", end_date="2026-12-10")
    with pytest.raises(ValidationError):
        MetricsQuery(**{**base, **kw})
