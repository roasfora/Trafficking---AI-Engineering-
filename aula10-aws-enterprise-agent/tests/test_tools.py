import datetime as dt
import json
import time

from app.config import Settings
from app.models import QualityQuery
from app.tools import registry
from app.tools.data_quality import get_data_quality_status_impl
from app.tools.registry import TOOL_NAMES, build_tools, run_guarded

Y = dt.date(2026, 12, 10)


def tools_by_name(settings=None, **kw):
    return {t.name: t for t in build_tools(settings or Settings(_env_file=None), **kw)}


def dq(provider, date=Y):
    return get_data_quality_status_impl(QualityQuery(provider=provider, date=date))


def test_exactly_three_read_only_tools():
    assert set(tools_by_name()) == set(TOOL_NAMES) == {"search_internal_knowledge", "get_campaign_metrics", "get_data_quality_status"}


def test_dq_trafficjunky_warn_with_named_checks():
    out = dq("trafficjunky")
    assert out["overall_status"] == "WARN"
    assert {"completeness_row_count", "pagination", "reconciliation_cost"} <= {w["check_name"] for w in out["warnings"]}
    assert out["failures"] == [] and out["source"].startswith("synthetic")


def test_dq_voluum_pass_and_erobella_fail_incident():
    assert dq("voluum")["overall_status"] == "PASS"
    out = dq("erobella", dt.date(2026, 12, 5))
    assert out["overall_status"] == "FAIL" and out["failures"][0]["check_name"] == "freshness"


def test_dq_covers_required_check_families_and_statuses():
    import json as j
    data = j.loads((Settings(_env_file=None).data_dir / "quality_results.json").read_text())
    names = {c["check_name"] for c in data}
    assert {"freshness", "completeness_row_count", "pagination", "reconciliation_cost", "anomaly_daily_cost"} <= names
    assert any(n.startswith("validity") for n in names)
    assert {c["status"] for c in data} == {"PASS", "WARN", "FAIL"}
    assert set(data[0]) >= {"run_id", "provider", "dataset", "layer", "check_name", "status", "observed_value",
                            "expected_value", "details", "checked_at"}


def test_dq_no_data_is_not_pass():
    out = dq("voluum", dt.date(2026, 10, 1))
    assert out["overall_status"] == "NO_DATA" and "cannot be assessed" in out["note"]


def test_model_cannot_change_dq_status():
    # a tool só lê; o estado vem dos dados. Sem parâmetros de escrita no schema:
    schema = tools_by_name()["get_data_quality_status"].args_schema.model_json_schema()
    assert set(schema["properties"]) == {"provider", "date"} and schema.get("additionalProperties") is False


def test_tools_return_error_dicts_not_exceptions():
    t = tools_by_name()
    out = t["get_campaign_metrics"].invoke({"provider": "voluum", "metric": "spend", "start_date": "2026-12-10",
                                            "end_date": "2026-12-10"})
    assert "rows" in out
    bad = t["get_campaign_metrics"].invoke({"provider": "google", "metric": "spend", "start_date": "2026-12-10",
                                            "end_date": "2026-12-10"})
    assert isinstance(bad, str) and bad.startswith("Invalid input")


def test_tool_timeout_and_sanitized_errors():
    out = run_guarded("slow", lambda: time.sleep(0.5), timeout=0.05)
    assert out["error"] == "timeout"

    def boom():
        raise ConnectionError("password=hunter2 host=10.0.0.5")
    out = run_guarded("boom", boom, timeout=2)
    assert out == {"error": "tool_failed", "message": "ConnectionError"}
    assert "hunter2" not in json.dumps(out)


def test_registry_module_has_no_write_helpers():
    src = open(registry.__file__).read().lower()
    assert "insert " not in src and "update " not in src and "delete " not in src
