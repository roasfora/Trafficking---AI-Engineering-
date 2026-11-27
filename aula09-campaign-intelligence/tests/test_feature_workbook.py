"""Workbook didatico (scripts/build_feature_workbook.py): protecoes anti-leakage e coerencia com o projeto.

Le o ficheiro gerado com openpyxl: as celulas com formula guardam tambem o valor calculado (cache), por isso data_only=True funciona.
"""

import importlib.util
import sys
import zipfile
from xml.dom import minidom

import numpy as np
import pandas as pd
import pytest
from openpyxl import load_workbook

from common import config
from features import build_features as bf

spec = importlib.util.spec_from_file_location("build_feature_workbook", config.ROOT / "scripts" / "build_feature_workbook.py")
bw = importlib.util.module_from_spec(spec)
sys.modules["build_feature_workbook"] = bw
spec.loader.exec_module(bw)

SHEETS = ["README", "RAW_CAMPAIGN_DAILY", "FEATURES_DAILY", "FEATURE_DICTIONARY", "TARGET_EXPLAINED", "TRAIN_VALIDATION_TEST",
          "MODEL_INPUT_SAMPLE", "LEAKAGE_EXAMPLES", "FORECAST_FEATURES", "ANOMALY_FEATURES"]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    path = tmp_path_factory.mktemp("wb") / "wb.xlsx"
    info = bw.build(path)
    return {"path": path, "info": info, "vals": load_workbook(path, data_only=True), "forms": load_workbook(path)}


def _table(ws, header_row, first_col=1):
    heads = [c.value for c in ws[header_row] if c.value is not None]
    rows = []
    for r in ws.iter_rows(min_row=header_row + 1, values_only=True):
        if r[0] is None:
            continue
        rows.append(dict(zip(heads, r[first_col - 1:first_col - 1 + len(heads)])))
    return pd.DataFrame(rows)


@pytest.fixture(scope="module")
def feats_sheet(built):
    return _table(built["vals"]["FEATURES_DAILY"], 6)


@pytest.fixture(scope="module")
def project_feats():
    _, perf = bw.load_data()
    f = bf.build_features(perf)
    f["date"] = pd.to_datetime(f["date"])
    return perf, f


def test_workbook_has_the_ten_sheets_in_order(built):
    assert built["vals"].sheetnames == SHEETS


def test_file_is_valid_xml_and_reopens(built):
    with zipfile.ZipFile(built["path"]) as z:
        for n in z.namelist():
            if n.endswith(".xml") or n.endswith(".rels"):
                minidom.parseString(z.read(n))                       # XML bem formado (incl. valores injetados)


def test_grain_has_no_duplicates(built, feats_sheet):
    raw = _table(built["vals"]["RAW_CAMPAIGN_DAILY"], 1)
    assert not raw.duplicated(["campaign_id", "date"]).any() and not feats_sheet.duplicated(["campaign_id", "date"]).any()
    assert raw.sort_values(["campaign_id", "date"]).index.equals(raw.index)           # ordenado por campaign_id, date
    assert raw["campaign_id"].nunique() == 8 and 30 <= raw.groupby("campaign_id").size().max() <= 60


def test_features_match_the_project_features(feats_sheet, project_feats):
    """Cada feature da folha (valor calculado) == feature do projeto (calculada sobre o historico completo), quando a janela cabe na amostra."""
    _, pf = project_feats
    s = feats_sheet.copy()
    s["date"] = pd.to_datetime(s["date"])
    m = s.merge(pf, on=["campaign_id", "date"], suffixes=("_x", ""))
    checked = 0
    for f in bf.NUMERIC_FEATURES:
        a = pd.to_numeric(m[f + "_x"], errors="coerce")
        ok = a.notna()
        assert ok.sum() > 150, f
        assert np.allclose(a[ok].to_numpy(float), m.loc[ok, f].to_numpy(float), rtol=1e-6, atol=1e-9), f
        checked += 1
    assert checked == len(bf.NUMERIC_FEATURES)


def test_no_future_leakage_in_the_workbook(built):
    """A fonte da folha, truncada em D, da as mesmas features de D: nenhuma feature olha para D+1."""
    raw = _table(built["vals"]["RAW_CAMPAIGN_DAILY"], 1)
    raw["date"] = pd.to_datetime(raw["date"])
    for c in ("impressions", "clicks", "conversions", "cost", "revenue"):
        raw[c] = raw[c].astype(float)
    feats = bf.build_features(raw)
    assert bf.check_no_leakage(raw, feats)["status"] == "no leakage detected"


def test_rolling_features_stay_within_campaign(feats_sheet):
    s = feats_sheet.copy()
    s["date"] = pd.to_datetime(s["date"])
    s = s.sort_values(["campaign_id", "date"])
    first6 = s.groupby("campaign_id").head(6)
    for f in ("spend_7d_avg", "cpc_7d", "cr_7d", "roas_7d"):                 # nenhuma janela de 7d com menos de 7 dias da mesma campanha
        assert pd.to_numeric(first6[f], errors="coerce").isna().all(), f
    r7 = s.groupby("campaign_id").apply(lambda g: pd.to_numeric(g["roas_7d"], errors="coerce").first_valid_index() - g.index[0])
    assert (r7 == 6).all()                                                  # a 1.a janela completa e o 7.o dia de cada campanha
    # ratio of sums: cpc_7d != media dos cpc_1d
    g = s[s["campaign_name"] == "TJ-Banner-DE"].reset_index(drop=True)
    i = 20
    w = g.iloc[i - 6:i + 1]
    assert float(g.loc[i, "cpc_7d"]) == pytest.approx(w["cost"].sum() / w["clicks"].sum())
    assert float(g.loc[i, "cpc_7d"]) != pytest.approx(w["cpc_1d"].astype(float).mean(), rel=1e-9)


def test_formulas_visible_and_use_same_campaign_guard(built):
    ws = built["forms"]["FEATURES_DAILY"]
    hdr = {c.value: c.column_letter for c in ws[6] if c.value}
    assert ws[f"{hdr['cpc_1d']}30"].value.startswith("=IF(") and "/" in ws[f"{hdr['cpc_1d']}30"].value
    f7 = ws[f"{hdr['roas_7d']}30"].value
    assert f7.startswith("=IF($B24=$B30") and "SUM(" in f7                  # compara o campaign_id do inicio da janela com o da linha


def test_target_uses_next_day_only(feats_sheet, built):
    s = feats_sheet.copy()
    s["date"] = pd.to_datetime(s["date"])
    s = s.sort_values(["campaign_id", "date"]).reset_index(drop=True)
    roas = s["revenue"].astype(float) / s["cost"].astype(float)
    nxt = roas.groupby(s["campaign_id"]).shift(-1)
    expected = (nxt < 1).astype(float).where(nxt.notna())
    t = pd.to_numeric(s["target_roas_below_1_tomorrow"], errors="coerce")
    assert t.isna().equals(expected.isna()) and np.array_equal(t.dropna().to_numpy(), expected.dropna().to_numpy())
    # a coluna auxiliar (futuro) existe mas nao esta no dicionario como feature disponivel
    d = _table(built["vals"]["FEATURE_DICTIONARY"], 4)
    aux = d[d["feature_name"] == "roas_next_day_AUX"].iloc[0]
    assert aux["available_at_prediction_time"] == "NO" and aux["used_by_model"] == "NO"


def test_last_date_has_no_target(feats_sheet):
    s = feats_sheet.copy()
    s["date"] = pd.to_datetime(s["date"])
    last = s[s["date"] == s["date"].max()]
    assert len(last) >= 7 and pd.to_numeric(last["target_roas_below_1_tomorrow"], errors="coerce").isna().all()


def test_temporal_split_is_ordered_and_matches_config(built):
    ws = built["vals"]["TRAIN_VALIDATION_TEST"]
    d = _table(ws, 14)
    d["target_date (D+1)"] = pd.to_datetime(d["target_date (D+1)"])
    by = {k: g["target_date (D+1)"] for k, g in d.groupby("split")}
    assert by["TRAIN"].max() < by["VALIDATION"].min() and by["VALIDATION"].max() < by["TEST"].min()
    cfg = config.model_config()["splits"]
    assert by["TRAIN"].max() <= pd.Timestamp(cfg["train_end"]) and by["TEST"].min() > pd.Timestamp(cfg["validation_end"])
    assert by["TRAIN"].min() > d.loc[d["split"] == "WARM-UP", "target_date (D+1)"].max() - pd.Timedelta(days=1)
    assert d.iloc[-1]["split"] == "NO TARGET"                              # o ultimo dia nao tem target
    assert built["info"]["split_rows"] == {"train": 3795, "validation": 1045, "test": 712}


def test_model_input_has_no_leaky_or_identifier_features(built):
    ws = built["vals"]["MODEL_INPUT_SAMPLE"]
    cols = [c.value for c in ws[6] if c.value]
    forbidden = {"campaign_name", "revenue", "cost", "roas_next_day_AUX", "created_date", "clicks", "conversions", "impressions"}
    assert not forbidden & set(cols)
    assert set(bf.NUMERIC_FEATURES) | set(bf.CATEGORICAL_FEATURES) <= set(cols) and "target_roas_below_1_tomorrow" in cols


def test_leakage_sheet_has_six_cases_with_verdicts(built):
    ws = built["vals"]["LEAKAGE_EXAMPLES"]
    rows = [r for r in ws.iter_rows(min_row=5, max_row=10, values_only=True)]
    assert [r[0] for r in rows] == [1, 2, 3, 4, 5, 6]
    assert {r[3] for r in rows} == {"LEAKAGE"} and {r[6] for r in rows} == {"SAFE"}


def test_forecast_features_follow_the_dated_rules(built):
    d = _table(built["vals"]["FORECAST_FEATURES"], 5)
    d["date"] = pd.to_datetime(d["date"])
    d = d.reset_index(drop=True)
    rev = d["revenue"].astype(float)
    i = 60
    assert float(d.loc[i, "lag_1"]) == pytest.approx(rev[i - 1]) and float(d.loc[i, "lag_7"]) == pytest.approx(rev[i - 7])
    assert float(d.loc[i, "rolling_mean_7"]) == pytest.approx(rev[i - 6:i + 1].mean())
    assert float(d.loc[i, "target_next_day_revenue"]) == pytest.approx(rev[i + 1])
    assert pd.isna(pd.to_numeric(d["target_next_day_revenue"], errors="coerce")).iloc[-1]


def test_anomaly_sheet_flags_the_planted_anomalies(built):
    d = _table(built["vals"]["ANOMALY_FEATURES"], 5)
    d["date"] = pd.to_datetime(d["date"])
    flagged = d[d["is_anomaly"] == 1]
    last = flagged[flagged["date"] == d["date"].max()]["campaign_name"].tolist()
    assert {"ER-Popunder-ES", "VO-Native-IT", "TJ-Video-FR"} <= set(last)


def test_charts_were_created(built):
    f = built["forms"]
    assert len(f["FEATURES_DAILY"]._charts) == 3 and len(f["TRAIN_VALIDATION_TEST"]._charts) == 1
    assert len(f["FORECAST_FEATURES"]._charts) == 1 and len(f["ANOMALY_FEATURES"]._charts) == 1


def test_freeze_panes_and_filters(built):
    f = built["forms"]
    assert f["RAW_CAMPAIGN_DAILY"].freeze_panes == "D2" and f["RAW_CAMPAIGN_DAILY"].auto_filter.ref
    assert f["FEATURES_DAILY"].freeze_panes == "D7" and f["FEATURES_DAILY"].auto_filter.ref
