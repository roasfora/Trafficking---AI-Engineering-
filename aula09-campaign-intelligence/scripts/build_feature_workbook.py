"""Gera o workbook didatico da Aula 09: dados brutos -> features -> target -> splits -> input do modelo.

    python scripts/build_feature_workbook.py            # -> artifacts/Aula09_Feature_Engineering_Workbook.xlsx

Usa o MESMO dataset sintetico e a MESMA logica do projeto (data/generate_dataset.py, features/build_features.py,
models/anomaly.py): nada e reimplementado a parte. Nao precisa de base de dados nem de LibreOffice.

As colunas derivadas sao FORMULAS Excel visiveis (para a aula). O openpyxl nao calcula formulas, por isso, depois de gravar,
o script injeta no XML o valor calculado em Python (cache): o ficheiro mostra numeros em qualquer visualizador e o Excel
recalcula tudo ao abrir. Os testes (tests/test_feature_workbook.py) verificam que os valores batem certo com o projeto.
"""

from __future__ import annotations

import re
import sys
import zipfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.chart import BarChart, BubbleChart, LineChart, Reference, Series
from openpyxl.comments import Comment
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter as L
from openpyxl.worksheet.table import Table  # noqa: F401  (reservado)

from common import config
from data import generate_dataset as gd
from features import build_features as bf
from models import anomaly as am
from models import train_forecast as tf

OUT = ROOT / "artifacts" / "Aula09_Feature_Engineering_Workbook.xlsx"
SAMPLE_CAMPAIGNS = ["ER-Video-DE", "ER-Popunder-ES", "ER-Banner-US", "TJ-Banner-DE", "TJ-Video-FR", "VO-Native-IT", "VO-Push-DE", "VO-Banner-NL"]
SAMPLE_DAYS = 45
SHOWCASE = "TJ-Banner-DE"

# ------------------------------------------------------------------ estilo
COL = {  # categoria -> (header, tint, texto do header)
    "raw": ("6B7280", "F1F2F4", "FFFFFF"), "volume": ("2F6FDD", "E6EEFB", "FFFFFF"), "efficiency": ("2B9A66", "E3F4EC", "FFFFFF"),
    "trend": ("D9A400", "FFF6D6", "1F2430"), "context": ("7A4FC4", "EEE8FA", "FFFFFF"), "target": ("C0545A", "FBE7E8", "FFFFFF"),
}
NAVY, GREY_TXT, RED, GREEN = "14213D", "5B6472", "C0392B", "1E8E5A"
THIN = Side(style="thin", color="D5DAE3")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
F_EUR, F_INT, F_DATE, F_R4, F_R2, F_PCT = '#,##0.00 "€"', "#,##0", "yyyy-mm-dd", "0.0000", "0.00", "0.0%"


def fill(hex_):
    return PatternFill("solid", start_color=hex_, end_color=hex_)


def title(ws, text, sub=None, width_cols=12):
    ws["A1"] = text
    ws["A1"].font = Font(name="Calibri", size=16, bold=True, color=NAVY)
    if sub:
        ws["A2"] = sub
        ws["A2"].font = Font(size=10, italic=True, color=GREY_TXT)
    ws.sheet_view.showGridLines = False


def note(cell, text, w=340, h=110):
    cell.comment = Comment(text, "Aula 09")
    cell.comment.width, cell.comment.height = w, h


def hdr(cell, cat, wrap=True):
    h, _, t = COL[cat]
    cell.fill, cell.font = fill(h), Font(bold=True, color=t, size=10)
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=wrap)
    cell.border = BORDER


class Cache:
    """Valores calculados em Python para as celulas com formula (injetados no XML depois de gravar)."""
    def __init__(self):
        self.v: dict[tuple[str, str], object] = {}

    def formula(self, ws, coord: str, f: str, value, fmt: str | None = None):
        ws[coord] = f
        if fmt:
            ws[coord].number_format = fmt
        if value is None or (isinstance(value, float) and np.isnan(value)):
            value = ""
        self.v[(ws.title, coord)] = value


def inject_cached_values(path: Path, wb_sheetnames: list[str], cache: Cache) -> None:
    by_sheet: dict[str, dict[str, object]] = {}
    for (sheet, coord), val in cache.v.items():
        by_sheet.setdefault(sheet, {})[coord] = val
    tmp = path.with_suffix(".tmp")
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            m = re.fullmatch(r"xl/worksheets/sheet(\d+)\.xml", item.filename)
            if m:
                name = wb_sheetnames[int(m.group(1)) - 1]
                vals = by_sheet.get(name, {})
                x = data.decode("utf-8")

                def sub(mo):
                    coord, attrs, f = mo.group(1), mo.group(2), mo.group(3)
                    if coord not in vals:
                        return mo.group(0)
                    v = vals[coord]
                    if isinstance(v, str):
                        v = v.replace("&", "&amp;").replace("<", "&lt;")
                        return f'<c r="{coord}"{attrs} t="str"><f>{f}</f><v>{v}</v></c>'
                    if isinstance(v, (bool, np.bool_)):
                        return f'<c r="{coord}"{attrs} t="b"><f>{f}</f><v>{int(v)}</v></c>'
                    return f'<c r="{coord}"{attrs}><f>{f}</f><v>{repr(float(v))}</v></c>'
                x = re.sub(r'<c r="([A-Z]+\d+)"((?: s="\d+")?)><f>(.*?)</f><v ?/></c>', sub, x, flags=re.S)
                data = x.encode("utf-8")
            zout.writestr(item, data)
    tmp.replace(path)


# ------------------------------------------------------------------ dados
def load_data():
    campaigns, perf, control = gd.generate_dataset()
    perf = perf.copy()
    for c in ("cost", "revenue", "profit"):
        perf[c] = perf[c].astype(float)
    perf["date"] = pd.to_datetime(perf["date"])
    return campaigns, perf


def validate_inputs(df: pd.DataFrame) -> None:
    """Antes de gerar: grain unico, sem negativos, sem divisoes por zero nas colunas usadas como denominador."""
    assert not df.duplicated(["campaign_id", "date"]).any(), "duplicados no grain campaign_id x date"
    assert (df["cost"] > 0).all() and (df["clicks"] > 0).all() and (df["impressions"] > 0).all(), "denominadores a zero"
    assert (df[["impressions", "clicks", "conversions", "cost", "revenue"]] >= 0).all().all(), "valores negativos"
    d = df.sort_values(["campaign_id", "date"])
    gaps = d.groupby("campaign_id")["date"].apply(lambda s: (s.diff().dropna() != pd.Timedelta(days=1)).any())
    assert not gaps.any(), "campanhas com dias em falta"


def sample_frames(perf: pd.DataFrame, campaigns: pd.DataFrame):
    end = perf["date"].max()
    start = end - pd.Timedelta(days=SAMPLE_DAYS - 1)
    raw = perf[perf["campaign_name"].isin(SAMPLE_CAMPAIGNS) & (perf["date"] >= start)].sort_values(["campaign_id", "date"]).reset_index(drop=True)
    created = campaigns.set_index("campaign_id")["start_date"]
    raw["created_date"] = pd.to_datetime(raw["campaign_id"].map(created))
    # features calculadas SO sobre a amostra (as janelas nao vao buscar dias fora da folha); a idade usa a data de criacao real
    feats = bf.build_features(raw.drop(columns=["created_date"]))
    feats["date"] = pd.to_datetime(feats["date"])
    feats = feats.merge(raw[["campaign_id", "date", "campaign_name", "impressions", "clicks", "conversions", "cost", "revenue", "created_date"]],
                        on=["campaign_id", "date"])
    feats["campaign_age_days"] = (feats["date"] - feats["created_date"]).dt.days
    feats = feats.sort_values(["campaign_id", "date"]).reset_index(drop=True)
    return raw, feats


def nz(x):
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else x


# ------------------------------------------------------------------ folhas
def sheet_readme(wb, sheets_info, n_rows, n_camp, n_days, full_range):
    ws = wb.active
    ws.title = "README"
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 3
    for c, w in zip("BCDEFGH", (26, 20, 20, 20, 20, 20, 20)):
        ws.column_dimensions[c].width = w
    ws["B2"] = "Aula 09 - Feature Engineering Workbook"
    ws["B2"].font = Font(size=22, bold=True, color=NAVY)
    ws["B3"] = "Como os dados brutos de campanhas se transformam em features, target e datasets de treino"
    ws["B3"].font = Font(size=11, italic=True, color=GREY_TXT)
    ws.merge_cells("B5:H5")
    ws["B5"] = "Uma feature só pode usar informação disponível no momento em que a previsão é feita."
    ws["B5"].font = Font(size=14, bold=True, color="FFFFFF")
    ws["B5"].fill = fill(NAVY)
    ws["B5"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[5].height = 34

    ws["B7"], ws["B7"].font = "A regra temporal", Font(size=12, bold=True, color=NAVY)
    for i, (txt, cat) in enumerate([("... D-3", "raw"), ("D-2", "raw"), ("D-1", "raw"), ("D  (hoje)", "volume"), ("D+1  (amanhã)", "target")]):
        c = ws.cell(row=8, column=2 + i, value=txt)
        hdr(c, cat)
        c.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[8].height = 26
    ws.merge_cells("B9:E9")
    ws["B9"], ws["F9"] = "FEATURES  (informação até D)", "TARGET (D+1)"
    ws["B9"].font = Font(bold=True, color="2F6FDD")
    ws["F9"].font = Font(bold=True, color="C0545A")
    ws["B9"].alignment = ws["F9"].alignment = Alignment(horizontal="center")
    ws["B10"] = "D  ->  features        D+1  ->  target.   O target só é conhecido depois: nunca pode entrar nas features."
    ws["B10"].font = Font(size=10, color=GREY_TXT)

    rows = [
        ("Objetivo", "Mostrar, linha a linha, como os dados brutos viram features, target e datasets de treino, e porque é que o futuro não pode entrar nas features."),
        ("Dataset sintético", f"O mesmo do projeto aula09-campaign-intelligence (seed fixo, sem dados pessoais). Amostra: {n_camp} campanhas x {n_days} dias = {n_rows} linhas "
                              f"({SAMPLE_DAYS} dias finais). Dataset completo: 36 campanhas, {full_range}."),
        ("Grain principal", "campaign_id x date: uma linha por campanha e por dia. Nenhuma linha duplicada."),
        ("Feature", "Um número (ou categoria) calculado só com informação disponível no fim do dia D, por campanha: valores de D e janelas para trás (3d, 7d). Nunca janelas centradas, nunca D+1."),
        ("Target", "underperform_tomorrow (coluna target_roas_below_1_tomorrow): 1 se ROAS(D+1) < 1, senão 0. O último dia de cada campanha fica sem target."),
        ("Split temporal", "Treino = o passado (Jun-Set), validação = Out, teste = o mais recente (Nov). Nunca aleatório."),
        ("Rácios", "Sempre ratio of sums: cpc_7d = SUM(cost)/SUM(clicks) dos 7 dias, NUNCA a média dos 7 cpc diários. Sem volume = célula vazia, não 0."),
    ]
    r = 12
    for k, v in rows:
        ws.cell(row=r, column=2, value=k).font = Font(bold=True, color=NAVY)
        ws.merge_cells(start_row=r, start_column=3, end_row=r, end_column=8)
        c = ws.cell(row=r, column=3, value=v)
        c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.cell(row=r, column=2).alignment = Alignment(vertical="top")
        ws.row_dimensions[r].height = 46 if len(v) > 150 else 32
        r += 1
    r += 1
    ws.cell(row=r, column=2, value="Cores por tipo de coluna").font = Font(bold=True, size=12, color=NAVY)
    r += 1
    for i, (cat, txt) in enumerate([("raw", "raw (valor observado)"), ("volume", "volume"), ("efficiency", "eficiência"), ("trend", "tendência"), ("context", "contexto"), ("target", "target / futuro")]):
        c = ws.cell(row=r, column=2 + i, value=txt)
        hdr(c, cat)
    r += 2
    ws.cell(row=r, column=2, value="Abas").font = Font(bold=True, size=12, color=NAVY)
    r += 1
    for name, desc in sheets_info:
        c = ws.cell(row=r, column=2, value=name)
        c.hyperlink = f"#'{name}'!A1"
        c.font = Font(color="2F6FDD", underline="single")
        ws.merge_cells(start_row=r, start_column=3, end_row=r, end_column=8)
        ws.cell(row=r, column=3, value=desc).alignment = Alignment(wrap_text=True)
        r += 1
    r += 1
    ws.cell(row=r, column=2, value="Caso visual").font = Font(bold=True, size=12, color=NAVY)
    ws.merge_cells(start_row=r, start_column=3, end_row=r, end_column=8)
    ws.cell(row=r, column=3, value=f"{SHOWCASE}: raw rows (RAW_CAMPAIGN_DAILY) -> features (FEATURES_DAILY, gráficos à direita) -> target (TARGET_EXPLAINED) -> input do modelo (MODEL_INPUT_SAMPLE).").alignment = Alignment(wrap_text=True)
    ws.row_dimensions[r].height = 30
    return ws


def sheet_raw(wb, raw):
    ws = wb.create_sheet("RAW_CAMPAIGN_DAILY")
    cols = ["date", "campaign_id", "campaign_name", "provider", "traffic_source", "geo", "impressions", "clicks", "conversions", "cost", "revenue", "profit"]
    for j, c in enumerate(cols, 1):
        hdr(ws.cell(row=1, column=j, value=c), "raw")
    fmts = {"date": F_DATE, "impressions": F_INT, "clicks": F_INT, "conversions": F_INT, "cost": F_EUR, "revenue": F_EUR, "profit": F_EUR}
    for i, row in enumerate(raw[cols].itertuples(index=False), 2):
        for j, (c, v) in enumerate(zip(cols, row), 1):
            if c == "date":
                v = v.date()
            elif isinstance(v, (np.integer,)):
                v = int(v)
            elif isinstance(v, (np.floating,)):
                v = float(v)
            cell = ws.cell(row=i, column=j, value=v)
            if c in fmts:
                cell.number_format = fmts[c]
    for j, w in enumerate([12, 12, 18, 14, 14, 7, 13, 10, 12, 14, 14, 14], 1):
        ws.column_dimensions[L(j)].width = w
    ws.auto_filter.ref = f"A1:{L(len(cols))}{len(raw) + 1}"
    ws.freeze_panes = "D2"
    note(ws["A1"], "Valores observados (raw). Sem rácios: CPC, CR, ROAS calculam-se na aba FEATURES_DAILY.\nOrdenado por campaign_id, date.")
    ws.conditional_formatting.add(f"N2:N{len(raw) + 1}", CellIsRule(operator="lessThan", formula=["0"], fill=fill("FFC7CE")))
    ws.conditional_formatting.add(f"M2:M{len(raw) + 1}", CellIsRule(operator="lessThan", formula=["0"], fill=fill("FFC7CE")))
    ws.conditional_formatting.add(f"L2:L{len(raw) + 1}", CellIsRule(operator="lessThan", formula=["0"], font=Font(color=RED)))
    return ws


FEATURE_SPEC = [  # (coluna, categoria, formato, largura)
    ("date", "raw", F_DATE, 11), ("campaign_id", "raw", "0", 9), ("campaign_name", "raw", None, 15),
    ("impressions", "raw", F_INT, 11), ("clicks", "raw", F_INT, 8), ("conversions", "raw", F_INT, 11), ("cost", "raw", F_EUR, 11),
    ("revenue", "raw", F_EUR, 11), ("created_date", "raw", F_DATE, 11),
    ("spend_1d", "volume", F_R2, 9), ("spend_3d_avg", "volume", F_R2, 10), ("spend_7d_avg", "volume", F_R2, 10),
    ("clicks_1d", "volume", F_INT, 9), ("clicks_3d_avg", "volume", F_R2, 10),
    ("ctr_1d", "efficiency", F_R4, 8), ("cpc_1d", "efficiency", F_R4, 8), ("cpc_3d", "efficiency", F_R4, 8), ("cpc_7d", "efficiency", F_R4, 8),
    ("cr_1d", "efficiency", F_R4, 8), ("cr_3d", "efficiency", F_R4, 8), ("cr_7d", "efficiency", F_R4, 8),
    ("roas_1d", "efficiency", F_R2, 8), ("roas_3d", "efficiency", F_R2, 8), ("roas_7d", "efficiency", F_R2, 8),
    ("spend_change_3d", "trend", F_PCT, 10), ("cpc_change_3d", "trend", F_PCT, 10), ("cr_change_3d", "trend", F_PCT, 10), ("cr_vs_7d", "trend", F_R2, 8),
    ("campaign_age_days", "context", "0", 9), ("day_of_week", "context", "0", 8),
    ("provider", "context", None, 12), ("traffic_source", "context", None, 11), ("geo", "context", None, 6),
    ("roas_next_day_AUX", "target", F_R2, 11), ("target_roas_below_1_tomorrow", "target", "0", 14),
]
FCOL = {name: L(i) for i, (name, *_rest) in enumerate(FEATURE_SPEC, 1)}
HELP = {
    "spend_3d_avg": "Média do custo dos ÚLTIMOS 3 DIAS da MESMA campanha (D-2, D-1, D). O IF compara o campaign_id da primeira linha da janela com o da linha atual: nunca mistura campanhas.",
    "spend_7d_avg": "Média do custo dos últimos 7 dias da mesma campanha (D-6 ... D).",
    "clicks_3d_avg": "Média de cliques dos últimos 3 dias da mesma campanha.",
    "cpc_1d": "cost / clicks de D.", "cpc_3d": "RATIO OF SUMS: SUM(cost 3d) / SUM(clicks 3d). Nao e a media dos 3 CPC diarios.",
    "cpc_7d": "SUM(cost 7d) / SUM(clicks 7d).", "ctr_1d": "clicks / impressions de D.", "cr_1d": "conversions / clicks de D.",
    "cr_3d": "SUM(conversions 3d) / SUM(clicks 3d).", "cr_7d": "SUM(conversions 7d) / SUM(clicks 7d).", "roas_1d": "revenue / cost de D.",
    "roas_3d": "SUM(revenue 3d) / SUM(cost 3d).", "roas_7d": "SUM(revenue 7d) / SUM(cost 7d).",
    "spend_change_3d": "Variação do gasto médio 3d face ao gasto médio 3d de há 3 dias: spend_3d_avg(D) / spend_3d_avg(D-3) - 1. Só passado.",
    "cpc_change_3d": "cpc_3d(D) / cpc_3d(D-3) - 1.", "cr_change_3d": "cr_3d(D) / cr_3d(D-3) - 1.",
    "cr_vs_7d": "cr_1d / cr_7d. Abaixo de 0.70 = o CR de D caiu mais de 30% face à semana (é a regra do baseline).",
    "campaign_age_days": "D - created_date (dias desde a criação da campanha).", "day_of_week": "WEEKDAY(date, 3): 0 = segunda ... 6 = domingo.",
    "roas_next_day_AUX": "FUTURO (D+1): revenue/cost do dia seguinte da mesma campanha. Coluna AUXILIAR para ver o target nascer. NAO é feature: nunca entra no modelo.",
    "target_roas_below_1_tomorrow": "TARGET: 1 se ROAS(D+1) < 1, senão 0. Vazio no último dia (D+1 ainda não existe).",
}


def sheet_features(wb, feats, cache: Cache):
    ws = wb.create_sheet("FEATURES_DAILY")
    title(ws, "FEATURES_DAILY - grain: campaign_id x date", "Cada linha: o que se sabe no fim do dia D (features) e o que só se saberá em D+1 (target). Células a branco = não há histórico suficiente.")
    FIRST = 7
    # legenda de categorias (linha 3) e faixas (linha 5)
    for i, (cat, txt) in enumerate([("raw", "raw"), ("volume", "volume"), ("efficiency", "eficiência"), ("trend", "tendência"), ("context", "contexto"), ("target", "target / futuro")]):
        c = ws.cell(row=3, column=4 + i, value=txt)
        hdr(c, cat)
    ws["A3"] = "Legenda:"
    ws["A3"].font = Font(bold=True)
    ws["P3"] = "Gráficos de TJ-Banner-DE à direita (coluna AK)."
    ws["P3"].font = Font(italic=True, color=GREY_TXT)
    prev, start = None, 1
    for j, (name, cat, _f, w) in enumerate(FEATURE_SPEC, 1):
        c = ws.cell(row=6, column=j, value=name)
        hdr(c, cat)
        ws.column_dimensions[L(j)].width = max(w, 9)
        if name in HELP:
            note(c, HELP[name])
        band = ws.cell(row=5, column=j)
        band.fill = fill(COL[cat][0])
        if cat != prev:
            band.value = {"raw": "RAW", "volume": "VOLUME", "efficiency": "EFFICIENCY", "trend": "TREND", "context": "CONTEXT", "target": "FUTURE / TARGET"}[cat]
            band.font = Font(bold=True, size=9, color=COL[cat][2])
            prev = cat
    ws.row_dimensions[6].height = 42
    c = FCOL
    n = len(feats)
    last = FIRST + n - 1
    for k, row in feats.iterrows():
        r = FIRST + k
        vals = {"date": row["date"].date(), "campaign_id": int(row["campaign_id"]), "campaign_name": row["campaign_name"],
                "impressions": int(row["impressions"]), "clicks": int(row["clicks"]), "conversions": int(row["conversions"]),
                "cost": float(row["cost"]), "revenue": float(row["revenue"]), "created_date": row["created_date"].date(),
                "provider": row["provider"], "traffic_source": row["traffic_source"], "geo": row["geo"]}
        for name, v in vals.items():
            ws[f"{c[name]}{r}"] = v
        B, G, E, I, F_, H, A = (lambda col, rr=r: f"${c[col]}{rr}")("campaign_id"), None, None, None, None, None, None
        cid = f"${c['campaign_id']}"
        cost, clk, conv, rev, imp = (f"{c[x]}" for x in ("cost", "clicks", "conversions", "revenue", "impressions"))

        def rng(col, w):  # janela dos ultimos w dias, linha r incluida
            return f"{col}{r - w + 1}:{col}{r}"

        def same(w):
            return f"{cid}{r - w + 1}={cid}{r}"

        f = lambda name, formula, fmt=None: cache.formula(ws, f"{c[name]}{r}", formula, nz(row.get(name)) if name in row.index else None, fmt)
        f("spend_1d", f"={cost}{r}", F_R2)
        cache.v[(ws.title, f"{c['spend_1d']}{r}")] = float(row["spend_1d"])
        f("spend_3d_avg", f'=IF({same(3)},AVERAGE({rng(cost, 3)}),"")')
        f("spend_7d_avg", f'=IF({same(7)},AVERAGE({rng(cost, 7)}),"")')
        f("clicks_1d", f"={clk}{r}")
        f("clicks_3d_avg", f'=IF({same(3)},AVERAGE({rng(clk, 3)}),"")')
        f("ctr_1d", f'=IF({imp}{r}=0,"",{clk}{r}/{imp}{r})')
        f("cpc_1d", f'=IF({clk}{r}=0,"",{cost}{r}/{clk}{r})')
        f("cr_1d", f'=IF({clk}{r}=0,"",{conv}{r}/{clk}{r})')
        f("roas_1d", f'=IF({cost}{r}=0,"",{rev}{r}/{cost}{r})')
        for w in (3, 7):
            f(f"cpc_{w}d", f'=IF({same(w)},IF(SUM({rng(clk, w)})=0,"",SUM({rng(cost, w)})/SUM({rng(clk, w)})),"")')
            f(f"cr_{w}d", f'=IF({same(w)},IF(SUM({rng(clk, w)})=0,"",SUM({rng(conv, w)})/SUM({rng(clk, w)})),"")')
            f(f"roas_{w}d", f'=IF({same(w)},IF(SUM({rng(cost, w)})=0,"",SUM({rng(rev, w)})/SUM({rng(cost, w)})),"")')
        for name, base in (("spend_change_3d", "spend_3d_avg"), ("cpc_change_3d", "cpc_3d"), ("cr_change_3d", "cr_3d")):
            b = c[base]
            f(name, f'=IF(AND({cid}{r - 3}={cid}{r},{b}{r}<>"",{b}{r - 3}<>"",{b}{r - 3}<>0),{b}{r}/{b}{r - 3}-1,"")')
        f("cr_vs_7d", f'=IF(OR({c["cr_1d"]}{r}="",{c["cr_7d"]}{r}=""),"",IF({c["cr_7d"]}{r}=0,"",{c["cr_1d"]}{r}/{c["cr_7d"]}{r}))')
        f("campaign_age_days", f"={c['date']}{r}-{c['created_date']}{r}")
        f("day_of_week", f"=WEEKDAY({c['date']}{r},3)")
        # futuro: D+1 da mesma campanha
        nxt = feats["roas_1d"].shift(-1)
        same_next = feats["campaign_id"].shift(-1) == feats["campaign_id"]
        aux = float(nxt[k]) if same_next[k] and not np.isnan(nxt[k]) else None
        cache.formula(ws, f"{c['roas_next_day_AUX']}{r}",
                      f'=IF({cid}{r + 1}={cid}{r},IF({cost}{r + 1}=0,"",{rev}{r + 1}/{cost}{r + 1}),"")', aux, F_R2)
        tgt = nz(row[bf.TARGET])
        cache.formula(ws, f"{c['target_roas_below_1_tomorrow']}{r}",
                      f'=IF({c["roas_next_day_AUX"]}{r}="","",IF({c["roas_next_day_AUX"]}{r}<1,1,0))', None if tgt is None else int(tgt), "0")
        for j, (name, cat, fmt, _w) in enumerate(FEATURE_SPEC, 1):
            cell = ws.cell(row=r, column=j)
            if fmt and name not in ("spend_1d",):
                cell.number_format = fmt
            cell.fill = fill(COL[cat][1])
            cell.border = BORDER
    # cache dos valores de features (so os que nao foram tratados acima ja tem valor via f())
    ws.freeze_panes = f"D{FIRST}"
    ws.auto_filter.ref = f"A6:{L(len(FEATURE_SPEC))}{last}"
    t, ra = c["target_roas_below_1_tomorrow"], c["roas_1d"]
    ws.conditional_formatting.add(f"{t}{FIRST}:{t}{last}", CellIsRule(operator="equal", formula=["1"], fill=fill("F4A6AB"), font=Font(bold=True, color="7A1F25")))
    for k in ("roas_1d", "roas_3d", "roas_7d"):
        col = c[k]
        ws.conditional_formatting.add(f"{col}{FIRST}:{col}{last}", FormulaRule(formula=[f'AND(ISNUMBER({col}{FIRST}),{col}{FIRST}<1)'], font=Font(color=RED, bold=True)))
    col = c["cr_vs_7d"]
    ws.conditional_formatting.add(f"{col}{FIRST}:{col}{last}", FormulaRule(formula=[f'AND(ISNUMBER({col}{FIRST}),{col}{FIRST}<0.7)'], fill=fill("FFE08A")))
    # graficos de TJ-Banner-DE
    sub = feats[feats["campaign_name"] == SHOWCASE]
    r0, r1 = FIRST + int(sub.index.min()), FIRST + int(sub.index.max())
    cats = Reference(ws, min_col=1, min_row=r0, max_row=r1)
    anchor_col = len(FEATURE_SPEC) + 3
    for i, (ttl, cols, fmt) in enumerate([(f"{SHOWCASE}: ROAS (1d vs 7d)", ("roas_1d", "roas_7d"), "0.00"), (f"{SHOWCASE}: CPC (1d vs 7d)", ("cpc_1d", "cpc_7d"), "0.000"),
                                          (f"{SHOWCASE}: CR (1d vs 7d)", ("cr_1d", "cr_7d"), "0.0%")]):
        ch = LineChart()
        ch.title, ch.height, ch.width = ttl, 7.2, 17
        for k in cols:
            ref = Reference(ws, min_col=list(FCOL).index(k) + 1, min_row=r0, max_row=r1)
            s = Series(ref, title=k)
            s.smooth = False
            ch.series.append(s)
        ch.set_categories(cats)
        ch.x_axis.number_format, ch.y_axis.number_format = "dd-mmm", fmt
        ch.x_axis.delete = ch.y_axis.delete = False
        ws.add_chart(ch, f"{L(anchor_col)}{6 + i * 16}")
    return ws, FIRST


def sheet_dictionary(wb):
    ws = wb.create_sheet("FEATURE_DICTIONARY")
    title(ws, "FEATURE_DICTIONARY", "O que cada coluna é, como se calcula e se estava disponível no momento da previsão.")
    heads = ["feature_name", "category", "description", "formula", "lookback", "available_at_prediction_time", "used_by_model", "notes"]
    for j, h in enumerate(heads, 1):
        hdr(ws.cell(row=4, column=j, value=h), "raw")
    D = [
        ("spend_1d", "volume", "Custo de D", "cost", "1d", "YES", "YES", "Nivel de gasto do dia."),
        ("spend_3d_avg", "volume", "Custo médio dos últimos 3 dias", "AVG(cost) D-2..D", "3d", "YES", "YES", "Janela só para trás, dentro da campanha."),
        ("spend_7d_avg", "volume", "Custo médio dos últimos 7 dias", "AVG(cost) D-6..D", "7d", "YES", "YES", ""),
        ("clicks_1d", "volume", "Cliques de D", "clicks", "1d", "YES", "YES", ""),
        ("clicks_3d_avg", "volume", "Cliques médios dos últimos 3 dias", "AVG(clicks) D-2..D", "3d", "YES", "YES", ""),
        ("ctr_1d", "efficiency", "Click-through rate de D", "clicks / impressions", "1d", "YES", "YES", "Vazio se impressions = 0."),
        ("cpc_1d", "efficiency", "Custo por clique de D", "cost / clicks", "1d", "YES", "YES", "Vazio se clicks = 0 (NULL, não 0)."),
        ("cpc_3d", "efficiency", "CPC agregado dos últimos 3 dias", "SUM(cost)/SUM(clicks)", "3d", "YES", "YES", "Ratio of sums."),
        ("cpc_7d", "efficiency", "CPC agregado dos últimos 7 dias", "SUM(cost)/SUM(clicks)", "7d", "YES", "YES", "Ratio of sums."),
        ("cr_1d", "efficiency", "Conversion rate de D", "conversions / clicks", "1d", "YES", "YES", ""),
        ("cr_3d", "efficiency", "CR agregado dos últimos 3 dias", "SUM(conv)/SUM(clicks)", "3d", "YES", "YES", ""),
        ("cr_7d", "efficiency", "CR agregado dos últimos 7 dias", "SUM(conv)/SUM(clicks)", "7d", "YES", "YES", ""),
        ("roas_1d", "efficiency", "ROAS de D", "revenue / cost", "1d", "YES", "YES", "O ROAS de D é feature; o ROAS de D+1 é o target."),
        ("roas_3d", "efficiency", "ROAS dos últimos 3 dias", "SUM(revenue)/SUM(cost)", "3d", "YES", "YES", ""),
        ("roas_7d", "efficiency", "ROAS dos últimos 7 dias", "SUM(revenue)/SUM(cost)", "7d", "YES", "YES", "Em geral a feature mais informativa."),
        ("spend_change_3d", "trend", "Variação do gasto 3d vs 3d anteriores", "spend_3d_avg(D)/spend_3d_avg(D-3) - 1", "6d", "YES", "YES", "Só passado."),
        ("cpc_change_3d", "trend", "Variação do CPC 3d vs 3d anteriores", "cpc_3d(D)/cpc_3d(D-3) - 1", "6d", "YES", "YES", ""),
        ("cr_change_3d", "trend", "Variação do CR 3d vs 3d anteriores", "cr_3d(D)/cr_3d(D-3) - 1", "6d", "YES", "YES", ""),
        ("cr_vs_7d", "trend", "CR de D face ao CR dos últimos 7 dias", "cr_1d / cr_7d", "7d", "YES", "YES", "A regra do baseline: cr_vs_7d < 0.70."),
        ("campaign_age_days", "context", "Idade da campanha", "D - created_date", "full", "YES", "YES", "Cresce 1 por dia: não é drift, é calendário."),
        ("day_of_week", "context", "Dia da semana de D (0 = segunda)", "WEEKDAY(date, 3)", "static", "YES", "YES", "Categórica (one-hot)."),
        ("provider", "context", "Provider da campanha", "categorical", "static", "YES", "YES", "erobella / trafficjunky / voluum."),
        ("traffic_source", "context", "Formato de tráfego", "categorical", "static", "YES", "YES", "banner, popunder, native, video, push."),
        ("geo", "context", "País", "categorical", "static", "YES", "YES", ""),
        ("roas_next_day_AUX", "target", "ROAS de D+1 (auxiliar)", "revenue(D+1) / cost(D+1)", "futuro", "NO", "NO", "Só existe para mostrar como o target nasce. NUNCA é feature."),
        ("target_roas_below_1_tomorrow", "target", "Target: ROAS(D+1) < 1 ?", "IF(ROAS(D+1) < 1, 1, 0)", "futuro", "NO", "TARGET", "No código: underperform_tomorrow. Vazio no último dia."),
    ]
    for i, row in enumerate(D, 5):
        for j, v in enumerate(row, 1):
            c = ws.cell(row=i, column=j, value=v)
            c.border = BORDER
            c.fill = fill(COL[row[1]][1])
            c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.cell(row=i, column=2).font = Font(bold=True, color=COL[row[1]][0])
        v = ws.cell(row=i, column=6)
        v.font = Font(bold=True, color=GREEN if row[5] == "YES" else RED)
    for j, w in enumerate([28, 12, 36, 34, 10, 16, 13, 46], 1):
        ws.column_dimensions[L(j)].width = w
    ws.freeze_panes = "B5"
    ws.auto_filter.ref = f"A4:H{4 + len(D)}"
    return ws


def sheet_target(wb, feats, raw):
    ws = wb.create_sheet("TARGET_EXPLAINED")
    title(ws, "TARGET_EXPLAINED - underperform_tomorrow", "target = 1 se ROAS(D+1) < 1, senão 0.  O target só é conhecido DEPOIS.")
    ws.column_dimensions["A"].width = 16
    for j in range(2, 10):
        ws.column_dimensions[L(j)].width = 15
    sub = feats[feats["campaign_name"] == SHOWCASE].reset_index(drop=True)
    cand = sub[(sub[bf.TARGET] == 1) & (sub["date"] <= sub["date"].max() - pd.Timedelta(days=1))]
    D1 = cand["date"].iloc[-1]
    cand0 = sub[(sub[bf.TARGET] == 0) & (sub["date"] >= sub["date"].min() + pd.Timedelta(days=8))]
    D0 = cand0["date"].iloc[len(cand0) // 2]

    def block(top, D, label):
        ws.cell(row=top, column=1, value=label).font = Font(bold=True, size=12, color=NAVY)
        days = [D - pd.Timedelta(days=k) for k in (3, 2, 1, 0)] + [D + pd.Timedelta(days=1)]
        tags = ["D-3", "D-2", "D-1", "D", "D+1"]
        ws.cell(row=top + 1, column=1, value="Linha do tempo").font = Font(bold=True)
        for j, (t, d) in enumerate(zip(tags, days)):
            c = ws.cell(row=top + 1, column=2 + j, value=f"{t}\n{d.strftime('%d %b')}")
            hdr(c, "volume" if j < 4 else "target")
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.row_dimensions[top + 1].height = 32
        ws.cell(row=top + 2, column=2, value="features calculadas com dados até D (inclusive)").font = Font(size=9, italic=True, color="2F6FDD")
        ws.merge_cells(start_row=top + 2, start_column=2, end_row=top + 2, end_column=5)
        ws.cell(row=top + 2, column=6, value="target (futuro)").font = Font(size=9, italic=True, color="C0545A")
        heads = ["impressions", "clicks", "conversions", "cost", "revenue", "ROAS = revenue/cost"]
        for i, h in enumerate(heads):
            ws.cell(row=top + 3 + i, column=1, value=h).font = Font(bold=True)
        for j, d in enumerate(days):
            row = raw[(raw["campaign_name"] == SHOWCASE) & (raw["date"] == d)].iloc[0]
            col = L(2 + j)
            for i, k in enumerate(["impressions", "clicks", "conversions", "cost", "revenue"]):
                c = ws[f"{col}{top + 3 + i}"]
                c.value = float(row[k]) if k in ("cost", "revenue") else int(row[k])
                c.number_format = F_EUR if k in ("cost", "revenue") else F_INT
            roas = float(row["revenue"] / row["cost"])
            cache.formula(ws, f"{col}{top + 8}", f"={col}{top + 7}/{col}{top + 6}", roas, "0.00")
            for i in range(6):
                cell = ws[f"{col}{top + 3 + i}"]
                cell.fill = fill(COL["volume"][1] if j < 4 else COL["target"][1])
                cell.border = BORDER
        roas_next = float(raw[(raw["campaign_name"] == SHOWCASE) & (raw["date"] == days[4])].eval("revenue/cost").iloc[0])
        tgt = 1 if roas_next < 1 else 0
        ws.cell(row=top + 9, column=1, value="target (dia D)").font = Font(bold=True, color="C0545A")
        cache.formula(ws, f"F{top + 9}", f"=IF(F{top + 8}<1,1,0)", tgt, "0")
        ws[f"F{top + 9}"].font = Font(bold=True, size=14, color="7A1F25")
        ws[f"F{top + 9}"].fill = fill("F4A6AB")
        ws[f"F{top + 9}"].alignment = Alignment(horizontal="center")
        ws.cell(row=top + 10, column=1, value="Leitura").font = Font(bold=True)
        ws.merge_cells(start_row=top + 10, start_column=2, end_row=top + 10, end_column=9)
        txt = (f"No fim de {D.strftime('%d %b')} só conhecemos os dias até D. O ROAS de {days[4].strftime('%d %b')} é {roas_next:.2f}"
               f" ({'abaixo' if tgt else 'acima'} de 1), logo o target da linha de {D.strftime('%d %b')} é {tgt}. A linha FEATURES_DAILY de {D.strftime('%d %b')} "
               f"nunca pode usar os valores da coluna D+1.")
        ws.cell(row=top + 10, column=2, value=txt).alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[top + 10].height = 48
        return tgt

    ws["A4"] = "Exemplo real da campanha " + SHOWCASE
    ws["A4"].font = Font(bold=True, size=13, color=NAVY)
    t1 = block(6, D1, f"Exemplo 1: dia D = {D1.strftime('%d %b')}  ->  target = 1")
    t0 = block(19, D0, f"Exemplo 2: dia D = {D0.strftime('%d %b')}  ->  target = 0")
    assert t1 == 1 and t0 == 0
    r = 32
    ws.cell(row=r, column=1, value="Regras").font = Font(bold=True, size=12, color=NAVY)
    for i, t in enumerate(["O target é o único sítio onde se olha para D+1 (no código: shift(-1)).",
                           "O último dia de cada campanha fica SEM target: D+1 ainda não aconteceu. Essas linhas nunca entram no treino.",
                           "Um único target principal. Se quisermos prever outra coisa (ex.: queda de CR) criamos outro modelo.",
                           "O ROAS de D é uma feature (roas_1d). O ROAS de D+1 é o target. Confundir os dois é o erro de leakage mais comum."]):
        ws.merge_cells(start_row=r + 1 + i, start_column=1, end_row=r + 1 + i, end_column=9)
        ws.cell(row=r + 1 + i, column=1, value="- " + t).alignment = Alignment(wrap_text=True)
    return ws


cache = Cache()


def sheet_split(wb, full_feats):
    ws = wb.create_sheet("TRAIN_VALIDATION_TEST")
    title(ws, "TRAIN_VALIDATION_TEST - split temporal", "past -> train      later -> validation      latest -> test.   Não usar random split em dados temporais.")
    cfg = config.model_config()["splits"]
    sp = bf.temporal_split(full_feats)
    train_end, val_end = pd.Timestamp(cfg["train_end"]), pd.Timestamp(cfg["validation_end"])
    feats = full_feats.copy()
    feats["date"] = pd.to_datetime(feats["date"])
    ok = feats.dropna(subset=bf.NUMERIC_FEATURES + [bf.TARGET])
    by_day = ok.groupby("date").agg(n=("campaign_id", "size"), pos=(bf.TARGET, "sum"))
    days = pd.date_range(feats["date"].min(), feats["date"].max())
    # resumo
    for j, h in enumerate(["split", "periodo (data do target)", "rows", "positive rate", "papel"], 1):
        hdr(ws.cell(row=4, column=j, value=h), "raw")
    info = {"train": ("TRAIN", "o passado: o modelo aprende aqui"), "validation": ("VALIDATION", "escolher entre modelos"), "test": ("TEST", "o mais recente: a gate decide aqui")}
    colr = {"TRAIN": "volume", "VALIDATION": "trend", "TEST": "target"}
    for i, k in enumerate(["train", "validation", "test"]):
        d = sp[k]
        nm, role = info[k]
        vals = [nm, f"{d['target_date'].min().date()} -> {d['target_date'].max().date()}", len(d), float(d[bf.TARGET].mean()), role]
        for j, v in enumerate(vals, 1):
            c = ws.cell(row=5 + i, column=j, value=v)
            c.border, c.fill = BORDER, fill(COL[colr[nm]][1])
        ws.cell(row=5 + i, column=4).number_format = F_PCT
        ws.cell(row=5 + i, column=3).number_format = F_INT
        ws.cell(row=5 + i, column=1).font = Font(bold=True, color=COL[colr[nm]][0])
    # barra de timeline
    ws["A10"] = "Timeline (cada bloco = um mês)"
    ws["A10"].font = Font(bold=True, color=NAVY)
    blocks = [("WARM-UP", "raw", 1), ("TRAIN  Jun-Set", "volume", 4), ("VALIDATION  Out", "trend", 1), ("TEST  Nov", "target", 1)]
    col = 1
    for txt, cat, span in blocks:
        ws.merge_cells(start_row=11, start_column=col, end_row=11, end_column=col + span - 1) if span > 1 else None
        c = ws.cell(row=11, column=col, value=txt)
        hdr(c, cat)
        for k in range(span):
            hdr(ws.cell(row=11, column=col + k), cat)
        col += span
    ws.row_dimensions[11].height = 26
    ws["A12"] = ("Split por data do TARGET (D+1). Os primeiros 6 dias não têm janela de 7d completa (WARM-UP) e o último dia não tem target: ficam de fora. "
                 "Um split aleatório misturaria Nov no treino: o modelo 'veria' o futuro de cada campanha e as métricas ficariam otimistas.")
    ws.merge_cells("A12:E12")
    ws["A12"].alignment = Alignment(wrap_text=True, vertical="top")
    ws["A12"].font = Font(size=9, color=GREY_TXT)
    ws.row_dimensions[12].height = 54
    # tabela diaria
    T0 = 15
    for j, h in enumerate(["date (D)", "target_date (D+1)", "split", "rows_with_target", "positives", "train_rows", "validation_rows", "test_rows"], 1):
        hdr(ws.cell(row=T0 - 1, column=j, value=h), "raw")
    first_ok = by_day.index.min()
    last_day = feats["date"].max()
    rows = []
    for i, d in enumerate(days):
        td = d + pd.Timedelta(days=1)
        if d < first_ok:
            s = "WARM-UP"
        elif d == last_day:
            s = "NO TARGET"
        elif td <= train_end:
            s = "TRAIN"
        elif td <= val_end:
            s = "VALIDATION"
        else:
            s = "TEST"
        n = int(by_day["n"].get(d, 0)) if s in ("TRAIN", "VALIDATION", "TEST") else 0
        pos = int(by_day["pos"].get(d, 0)) if n else 0
        rows.append((d, td, s, n, pos))
        r = T0 + i
        ws.cell(row=r, column=1, value=d.date()).number_format = F_DATE
        ws.cell(row=r, column=2, value=td.date()).number_format = F_DATE
        ws.cell(row=r, column=3, value=s)
        ws.cell(row=r, column=4, value=n)
        ws.cell(row=r, column=5, value=pos)
        for j, nm in zip((6, 7, 8), ("TRAIN", "VALIDATION", "TEST")):
            cache.formula(ws, f"{L(j)}{r}", f'=IF($C{r}="{nm}",$D{r},0)', n if s == nm else 0)
    last_r = T0 + len(days) - 1
    for nm, color in (("TRAIN", COL["volume"][1]), ("VALIDATION", COL["trend"][1]), ("TEST", COL["target"][1]), ("WARM-UP", COL["raw"][1]), ("NO TARGET", COL["raw"][1])):
        ws.conditional_formatting.add(f"A{T0}:E{last_r}", FormulaRule(formula=[f'$C{T0}="{nm}"'], fill=fill(color)))
    ws.freeze_panes = f"A{T0}"
    for j, w in enumerate([22, 24, 14, 16, 14, 11, 15, 11], 1):
        ws.column_dimensions[L(j)].width = w
    ch = BarChart()
    ch.type, ch.grouping, ch.overlap = "col", "stacked", 100
    ch.title, ch.height, ch.width, ch.gapWidth = "Linhas com target por dia: TRAIN / VALIDATION / TEST", 8, 22, 0
    for j, color in zip((6, 7, 8), ("2F6FDD", "D9A400", "C0545A")):
        s = Series(Reference(ws, min_col=j, min_row=T0 - 1, max_row=last_r), title_from_data=True)
        s.graphicalProperties.solidFill = color
        s.graphicalProperties.line.solidFill = color
        ch.series.append(s)
    ch.set_categories(Reference(ws, min_col=1, min_row=T0, max_row=last_r))
    ch.x_axis.number_format, ch.x_axis.delete, ch.y_axis.delete = "mmm", False, False
    ws.add_chart(ch, "J4")
    return sp


def sheet_model_input(wb, feats):
    ws = wb.create_sheet("MODEL_INPUT_SAMPLE")
    title(ws, "MODEL_INPUT_SAMPLE - o que entra no modelo", "Só features + target. Sem campaign_name, sem raw do futuro, sem colunas auxiliares.")
    names = ["TJ-Banner-DE", "VO-Banner-NL", "ER-Video-DE"]
    d = feats[feats["campaign_name"].isin(names)].dropna(subset=bf.NUMERIC_FEATURES + [bf.TARGET]).sort_values(["campaign_id", "date"]).reset_index(drop=True)
    ws["A3"] = "Preprocessing no pipeline:  numéricas -> StandardScaler   |   categóricas -> OneHotEncoder   (ajustados só no TRAIN)"
    ws["A3"].font = Font(size=10, italic=True, color=GREY_TXT)
    ids = ["campaign_id", "date"]
    num, cat = bf.NUMERIC_FEATURES, bf.CATEGORICAL_FEATURES
    cols = ids + num + cat + [bf.TARGET]
    band = [("ID (só para rastrear; NÃO entra no modelo)", "raw", 2), ("NUMERIC FEATURES -> StandardScaler", "volume", len(num)),
            ("CATEGORICAL -> OneHotEncoder", "context", len(cat)), ("TARGET", "target", 1)]
    j = 1
    for txt, cat_, span in band:
        ws.merge_cells(start_row=5, start_column=j, end_row=5, end_column=j + span - 1) if span > 1 else None
        for k in range(span):
            hdr(ws.cell(row=5, column=j + k), cat_)
        ws.cell(row=5, column=j, value=txt)
        j += span
    catof = {n: "raw" for n in ids} | {n: "target" for n in [bf.TARGET]}
    spec_cat = {n: c for n, c, *_ in FEATURE_SPEC}
    for j, name in enumerate(cols, 1):
        cc = catof.get(name) or spec_cat.get(name, "context")
        if name in ("provider", "traffic_source", "geo", "day_of_week"):
            cc = "context"
        c = ws.cell(row=6, column=j, value="target_roas_below_1_tomorrow" if name == bf.TARGET else name)
        hdr(c, cc)
        ws.column_dimensions[L(j)].width = 11 if name not in ("traffic_source", "provider") else 13
    ws.row_dimensions[6].height = 34
    for i, row in d.iterrows():
        r = 7 + i
        for j, name in enumerate(cols, 1):
            v = row[name]
            if name == "date":
                v = v.date()
            elif name in ("campaign_id", "day_of_week", "campaign_age_days", bf.TARGET):
                v = int(v)
            elif isinstance(v, (np.floating, float)):
                v = float(v)
            c = ws.cell(row=r, column=j, value=v)
            cc = catof.get(name) or ("context" if name in cat else spec_cat.get(name, "context"))
            c.fill, c.border = fill(COL[cc][1]), BORDER
            if name == "date":
                c.number_format = F_DATE
            elif name in num and name.split("_")[0] in ("ctr", "cpc", "cr"):
                c.number_format = F_R4
            elif name in num and isinstance(v, float):
                c.number_format = F_R2
    last = 6 + len(d)
    tcol = L(len(cols))
    ws.conditional_formatting.add(f"{tcol}7:{tcol}{last}", CellIsRule(operator="equal", formula=["1"], fill=fill("F4A6AB"), font=Font(bold=True, color="7A1F25")))
    ws.freeze_panes = "C7"
    ws.auto_filter.ref = f"A6:{tcol}{last}"
    # exemplo one-hot
    c0 = len(cols) + 2
    ws.cell(row=5, column=c0, value="Como o modelo vê 'provider' (one-hot)").font = Font(bold=True, color=NAVY)
    for j, h in enumerate(["provider", "erobella", "trafficjunky", "voluum"], 0):
        hdr(ws.cell(row=6, column=c0 + j, value=h), "context")
        ws.column_dimensions[L(c0 + j)].width = 13
    for i, p_ in enumerate(["erobella", "trafficjunky", "voluum"]):
        ws.cell(row=7 + i, column=c0, value=p_)
        for j in range(3):
            ws.cell(row=7 + i, column=c0 + 1 + j, value=1 if i == j else 0).alignment = Alignment(horizontal="center")
    ws.cell(row=11, column=c0, value="O texto vira colunas 0/1. As numéricas são padronizadas: (x - média do TRAIN) / desvio do TRAIN.").font = Font(size=9, italic=True, color=GREY_TXT)
    return d


def sheet_leakage(wb, raw, feats, full_feats, sp):
    ws = wb.create_sheet("LEAKAGE_EXAMPLES")
    title(ws, "LEAKAGE_EXAMPLES - usar o futuro sem querer", "Leakage = a feature de D contém informação posterior a D. O modelo parece ótimo no treino e falha em produção.")
    for j, h in enumerate(["#", "Example", "Wrong", "Veredito", "Why", "Correct", "Veredito"], 1):
        hdr(ws.cell(row=4, column=j, value=h), "raw")
    rows = [
        ("conversions_tomorrow como feature", "feature = conversions de D+1", "É a resposta (ou quase): o modelo 'prevê' o ROAS de amanhã olhando para as conversões de amanhã. Em produção esse valor ainda não existe.",
         "Só colunas de D e anteriores: conversions de D, cr_1d, cr_3d..."),
        ("Janela centrada", "rolling(7, center=True)", "A janela inclui D+1, D+2, D+3. A média 'de 7 dias' já viu o futuro.",
         "rolling(7) só para trás (D-6..D), por campanha. Ver demonstração numérica abaixo."),
        ("Scaler ajustado em todo o dataset", "StandardScaler().fit(X_all)", "A média e o desvio usam também validation e test: informação do futuro entra nas features de treino.",
         "Pipeline(StandardScaler, ...).fit(X_train): média/desvio só do TRAIN, aplicados ao resto."),
        ("Random train/test split", "train_test_split(shuffle=True)", "Linhas de Nov ficam no treino e linhas de Jun no teste. O modelo vê o futuro de cada campanha.",
         "Split temporal: past -> train, later -> validation, latest -> test."),
        ("Dados corrigidos / backfilled depois", "usar o valor final de revenue (atribuição fechada dias depois)", "Em D, o valor que existia era provisório. O modelo treina com números que não estavam disponíveis na altura.",
         "Guardar snapshots point-in-time: o valor tal como estava em D."),
        ("Métrica derivada do target como feature", "feature = (roas_next_day < 1) ou ROAS de D+1", "É o target com outro nome.",
         "O ROAS de D (roas_1d) é feature; o ROAS de D+1 é o target e fica fora do input do modelo."),
    ]
    for i, (ex, wrong, why, right) in enumerate(rows):
        r = 5 + i
        vals = [i + 1, ex, wrong, "LEAKAGE", why, right, "SAFE"]
        for j, v in enumerate(vals, 1):
            c = ws.cell(row=r, column=j, value=v)
            c.alignment = Alignment(wrap_text=True, vertical="top")
            c.border = BORDER
        ws.cell(row=r, column=4).fill, ws.cell(row=r, column=4).font = fill("D9363E"), Font(bold=True, color="FFFFFF")
        ws.cell(row=r, column=7).fill, ws.cell(row=r, column=7).font = fill("2B9A66"), Font(bold=True, color="FFFFFF")
        ws.cell(row=r, column=3).fill = fill("FBE7E8")
        ws.cell(row=r, column=6).fill = fill("E3F4EC")
        for j in (4, 7):
            ws.cell(row=r, column=j).alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[r].height = 76
    for j, w in enumerate([4, 26, 30, 11, 46, 42, 10], 1):
        ws.column_dimensions[L(j)].width = w
    # demonstracao 1: janela centrada vs janela para tras
    r0 = 13
    ws.cell(row=r0, column=2, value=f"Demonstração 1: roas_7d de {SHOWCASE} - correto (para trás) vs centrado (usa o futuro)").font = Font(bold=True, size=12, color=NAVY)
    heads = ["date (D)", "roas_7d correto (D-6..D)", "roas_7d centrado (D-3..D+3)", "diferença", "dias futuros usados"]
    for j, h in enumerate(heads, 2):
        hdr(ws.cell(row=r0 + 1, column=j, value=h), "raw")
    s = raw[raw["campaign_name"] == SHOWCASE].reset_index(drop=True)
    for i in range(len(s) - 12, len(s) - 3):
        trail = s.iloc[i - 6:i + 1]
        cent = s.iloc[i - 3:i + 4]
        a, b = trail["revenue"].sum() / trail["cost"].sum(), cent["revenue"].sum() / cent["cost"].sum()
        r = r0 + 2 + (i - (len(s) - 12))
        ws.cell(row=r, column=2, value=s.loc[i, "date"].date()).number_format = F_DATE
        ws.cell(row=r, column=3, value=float(a)).number_format = "0.000"
        ws.cell(row=r, column=4, value=float(b)).number_format = "0.000"
        cache.formula(ws, f"E{r}", f"=D{r}-C{r}", float(b - a), "+0.000;-0.000")
        ws.cell(row=r, column=6, value="D+1, D+2, D+3")
        ws.cell(row=r, column=3).fill, ws.cell(row=r, column=4).fill = fill("E3F4EC"), fill("FBE7E8")
    # demonstracao 2: scaler
    r1 = r0 + 14
    ws.cell(row=r1, column=2, value="Demonstração 2: média usada pelo scaler (dataset completo do projeto)").font = Font(bold=True, size=12, color=NAVY)
    for j, h in enumerate(["feature", "média só no TRAIN (correto)", "média em TODO o dataset (leakage)", "diferença"], 2):
        hdr(ws.cell(row=r1 + 1, column=j, value=h), "raw")
    ff = full_feats.dropna(subset=bf.NUMERIC_FEATURES + [bf.TARGET])
    for i, f in enumerate(["roas_7d", "cpc_7d", "cr_7d"]):
        r = r1 + 2 + i
        a, b = float(sp["train"][f].mean()), float(ff[f].mean())
        ws.cell(row=r, column=2, value=f)
        ws.cell(row=r, column=3, value=a).number_format = "0.0000"
        ws.cell(row=r, column=4, value=b).number_format = "0.0000"
        cache.formula(ws, f"E{r}", f"=D{r}-C{r}", b - a, "+0.0000;-0.0000")
    ws.cell(row=r1 + 6, column=2, value="Pequenas diferenças, mas sistemáticas: o scaler 'conhece' o período de teste. Dentro de um Pipeline isto não acontece.").font = Font(size=9, italic=True, color=GREY_TXT)
    ws.freeze_panes = "A5"


def sheet_forecast(wb, perf):
    ws = wb.create_sheet("FORECAST_FEATURES")
    title(ws, "FORECAST_FEATURES - grain: date", "Dia D = último dia conhecido. Features só com receita até D; target = receita de D+1 (o que queremos prever).")
    d = tf.daily_frame(perf).copy()
    d["total_spend"] = d[tf.PROVIDER_COLS].sum(axis=1)
    rev = d["revenue"]
    d["lag_1"], d["lag_7"] = rev.shift(1), rev.shift(7)
    d["rolling_mean_7"], d["rolling_mean_28"] = rev.rolling(7).mean(), rev.rolling(28).mean()
    d["day_of_week"] = (d.index + pd.Timedelta(days=1)).dayofweek
    d["target"] = rev.shift(-1)
    d["seasonal_naive"] = rev.shift(6)
    heads = [("date", "raw"), ("revenue", "raw"), ("lag_1", "efficiency"), ("lag_7", "efficiency"), ("rolling_mean_7", "efficiency"),
             ("rolling_mean_28", "efficiency"), ("day_of_week", "context"), ("campaign_count", "volume"), ("total_spend", "volume"),
             ("seasonal_naive_baseline", "trend"), ("target_next_day_revenue", "target")]
    HR = 5
    for j, (h, cat) in enumerate(heads, 1):
        hdr(ws.cell(row=HR, column=j, value=h), cat)
        ws.column_dimensions[L(j)].width = 15
    ws.row_dimensions[HR].height = 34
    notes = {"lag_1": "Receita de ONTEM (D-1).", "lag_7": "Receita do MESMO DIA DA SEMANA da semana passada, relativo a D (D-7).",
             "rolling_mean_7": "Média da receita D-6..D (para trás).", "rolling_mean_28": "Média da receita D-27..D.",
             "day_of_week": "Dia da semana do dia A PREVER (D+1). 0 = segunda.",
             "seasonal_naive_baseline": "Baseline: previsão para D+1 = receita do mesmo dia da semana na semana anterior = receita de D-6.",
             "target_next_day_revenue": "TARGET: receita de D+1. Vazio no último dia.",
             "campaign_count": "Campanhas ativas em D.", "total_spend": "Gasto total (EUR) em D."}
    for j, (h, _) in enumerate(heads, 1):
        if h in notes:
            note(ws.cell(row=HR, column=j), notes[h] + ("\nNo código (models/train_forecast.py) a mesma informação indexa-se pelo dia previsto T=D+1: lag_1(T)=revenue(D), lag_7(T)=revenue(D-6)." if h == "lag_1" else ""))
    FR = HR + 1
    for i, (day, row) in enumerate(d.iterrows()):
        r = FR + i
        ws.cell(row=r, column=1, value=day.date()).number_format = F_DATE
        ws.cell(row=r, column=2, value=float(row["revenue"])).number_format = F_EUR
        ws.cell(row=r, column=8, value=int(row["campaign_count"]))
        ws.cell(row=r, column=9, value=float(row["total_spend"])).number_format = F_EUR
        if i >= 1:
            cache.formula(ws, f"C{r}", f"=B{r - 1}", row["lag_1"], F_EUR)
        if i >= 7:
            cache.formula(ws, f"D{r}", f"=B{r - 7}", row["lag_7"], F_EUR)
        if i >= 6:
            cache.formula(ws, f"E{r}", f"=AVERAGE(B{r - 6}:B{r})", row["rolling_mean_7"], F_EUR)
            cache.formula(ws, f"J{r}", f"=B{r - 6}", row["seasonal_naive"], F_EUR)
        if i >= 27:
            cache.formula(ws, f"F{r}", f"=AVERAGE(B{r - 27}:B{r})", row["rolling_mean_28"], F_EUR)
        cache.formula(ws, f"G{r}", f"=WEEKDAY(A{r}+1,3)", int(row["day_of_week"]), "0")
        cache.formula(ws, f"K{r}", f'=IF(B{r + 1}="","",B{r + 1})', row["target"], F_EUR)
        for j, (_h, cat) in enumerate(heads, 1):
            ws.cell(row=r, column=j).fill = fill(COL[cat][1])
            ws.cell(row=r, column=j).border = BORDER
    last = FR + len(d) - 1
    ws.freeze_panes = f"B{FR}"
    ws.auto_filter.ref = f"A{HR}:K{last}"
    ws["M5"] = "lag_1  -> ontem (D-1)\nlag_7  -> mesmo dia da semana passada\nactual -> receita real\nforecast target -> receita de D+1"
    ws["M5"].alignment = Alignment(wrap_text=True, vertical="top")
    ws["M5"].font = Font(size=10, color=GREY_TXT)
    ws.merge_cells("M5:Q8")
    ch = LineChart()
    ch.title, ch.height, ch.width = "Receita diária real (actual) e média móvel 7d", 8.5, 22
    for col, ttl in ((2, "revenue (actual)"), (5, "rolling_mean_7")):
        s = Series(Reference(ws, min_col=col, min_row=FR, max_row=last), title=ttl)
        s.smooth = False
        s.graphicalProperties.line.width = 14000 if col == 2 else 22000
        ch.series.append(s)
    ch.set_categories(Reference(ws, min_col=1, min_row=FR, max_row=last))
    ch.x_axis.number_format, ch.y_axis.number_format = "dd-mmm", '#,##0'
    ch.x_axis.delete = ch.y_axis.delete = False
    ws.add_chart(ch, "M10")
    return d


def sheet_anomaly(wb, perf, raw):
    ws = wb.create_sheet("ANOMALY_FEATURES")
    title(ws, "ANOMALY_FEATURES - grain: campaign x date", "IsolationForest do projeto. Linhas a vermelho = anomalia. Anomalia != erro: alguém tem de olhar.")
    full = am.anomaly_frame(perf)
    bundle = am.train_anomaly(full)
    sc = am.score(bundle, full)
    p = perf.sort_values(["campaign_id", "date"]).copy()
    g = p.groupby("campaign_id", sort=False)
    p["cpc"], p["cr"] = p["cost"] / p["clicks"], p["conversions"] / p["clicks"]
    p["ctr"], p["roas"] = p["clicks"] / p["impressions"], p["revenue"] / p["cost"]
    for f, src in (("z_spend", "cost"), ("z_cpc", "cpc"), ("z_cr", "cr")):   # z-score vs os 28 dias ANTERIORES da propria campanha
        mu = p.groupby("campaign_id")[src].transform(lambda s: s.shift(1).rolling(28, min_periods=14).mean())
        sd = p.groupby("campaign_id")[src].transform(lambda s: s.shift(1).rolling(28, min_periods=14).std())
        p[f] = (p[src] - mu) / sd
    start = raw["date"].min()
    d = sc[["campaign_id", "date", "anomaly_score", "is_anomaly"]].merge(p[["campaign_id", "date", "campaign_name", "cost", "clicks", "cpc", "ctr", "cr", "roas", "z_spend", "z_cpc", "z_cr"]], on=["campaign_id", "date"])
    d = d[d["campaign_name"].isin(SAMPLE_CAMPAIGNS) & (d["date"] >= start)].sort_values(["campaign_id", "date"]).reset_index(drop=True)
    heads = [("date", "raw"), ("campaign_id", "raw"), ("campaign_name", "raw"), ("spend", "volume"), ("clicks", "volume"), ("cpc", "efficiency"), ("ctr", "efficiency"),
             ("cr", "efficiency"), ("roas", "efficiency"), ("z_spend", "trend"), ("z_cpc", "trend"), ("z_cr", "trend"), ("anomaly_score", "target"), ("is_anomaly", "target")]
    HR = 5
    for j, (h, cat) in enumerate(heads, 1):
        hdr(ws.cell(row=HR, column=j, value=h), cat)
        ws.column_dimensions[L(j)].width = 12
    ws.column_dimensions["C"].width = 16
    note(ws.cell(row=HR, column=10), "z-score face à média e desvio dos 28 dias ANTERIORES da mesma campanha (hoje não entra). Intuição para a aula: |z| > 3 é raro.\nO modelo do projeto usa log(valor / mediana dos 28 dias anteriores).")
    note(ws.cell(row=HR, column=13), "Score do IsolationForest (maior = mais estranho). is_anomaly = score acima do quantil 99% do período de treino (até 30 Set).")
    fm = [None, "0", None, F_R2, F_INT, "0.000", "0.0000", "0.0000", "0.00", "0.0", "0.0", "0.0", "0.000", "0"]
    FR = HR + 1
    for i, row in d.iterrows():
        r = FR + i
        vals = [row["date"].date(), int(row["campaign_id"]), row["campaign_name"], float(row["cost"]), int(row["clicks"]), float(row["cpc"]), float(row["ctr"]), float(row["cr"]),
                float(row["roas"]), nz(float(row["z_spend"])), nz(float(row["z_cpc"])), nz(float(row["z_cr"])), float(row["anomaly_score"]), int(row["is_anomaly"])]
        for j, v in enumerate(vals, 1):
            c = ws.cell(row=r, column=j, value=v)
            c.number_format = F_DATE if j == 1 else (fm[j - 1] or "General")
    last = FR + len(d) - 1
    ws.conditional_formatting.add(f"A{FR}:N{last}", FormulaRule(formula=[f"$N{FR}=1"], fill=fill("F4A6AB"), font=Font(bold=True, color="7A1F25")))
    ws.conditional_formatting.add(f"J{FR}:L{last}", FormulaRule(formula=[f"AND(ISNUMBER(J{FR}),ABS(J{FR})>3)"], font=Font(bold=True, color=RED)))
    ws.freeze_panes = f"D{FR}"
    ws.auto_filter.ref = f"A{HR}:N{last}"
    # dados auxiliares do grafico (colunas Q..V): normais vs anomalas
    ws["Q4"] = "Dados do gráfico (auxiliar)"
    ws["Q4"].font = Font(size=9, italic=True, color=GREY_TXT)
    for k, (flag, cols0) in enumerate(((0, 17), (1, 21))):
        for j, h in enumerate(["cpc", "cr", "spend"]):
            hdr(ws.cell(row=HR, column=cols0 + j, value=h + (" (normal)" if flag == 0 else " (anomalia)")), "raw" if flag == 0 else "target")
            ws.column_dimensions[L(cols0 + j)].width = 12
        sub = d[d["is_anomaly"] == flag]
        for i, row in enumerate(sub.itertuples(index=False)):
            ws.cell(row=FR + i, column=cols0, value=float(row.cpc))
            ws.cell(row=FR + i, column=cols0 + 1, value=float(row.cr))
            ws.cell(row=FR + i, column=cols0 + 2, value=float(row.cost))
    n0, n1 = int((d["is_anomaly"] == 0).sum()), int((d["is_anomaly"] == 1).sum())
    ch = BubbleChart()
    ch.style, ch.title, ch.height, ch.width = 18, "CPC vs CR (tamanho = gasto): anomalias a vermelho", 11, 20
    ch.bubbleScale = 35
    for cols0, n, color, ttl in ((17, n0, "9AA5B8", "normal"), (21, n1, "D9363E", "anomalia")):
        xs, ys, zs = (Reference(ws, min_col=cols0 + k, min_row=FR, max_row=FR + n - 1) for k in range(3))
        s = Series(values=ys, xvalues=xs, zvalues=zs, title=ttl)
        s.graphicalProperties.solidFill = color
        ch.series.append(s)
    ch.x_axis.title, ch.y_axis.title = "CPC (EUR)", "CR"
    ch.x_axis.delete = ch.y_axis.delete = False
    ws.add_chart(ch, "Q" + str(HR + max(n0, n1) // 2 + 3 if False else HR + 8 + 0) if False else "Y5")
    return d, bundle


def build(path: Path = OUT) -> dict:
    global cache
    cache = Cache()
    campaigns, perf = load_data()
    validate_inputs(perf)
    raw, feats = sample_frames(perf, campaigns)
    validate_inputs(raw)
    full_feats = bf.build_features(perf)
    bf.check_no_leakage(perf, full_feats)                     # a mesma verificacao anti-leakage do projeto
    full_feats["date"] = pd.to_datetime(full_feats["date"])
    wb = Workbook()
    info = [("README", "este guia"), ("RAW_CAMPAIGN_DAILY", "dados brutos: uma linha por campanha e dia"), ("FEATURES_DAILY", "a aba principal: features (fórmulas), target e gráficos"),
            ("FEATURE_DICTIONARY", "o que cada feature é, fórmula e janela"), ("TARGET_EXPLAINED", "como o target nasce de D+1 (exemplos reais)"),
            ("TRAIN_VALIDATION_TEST", "split temporal com os intervalos reais"), ("MODEL_INPUT_SAMPLE", "o dataset exato que entra no modelo"),
            ("LEAKAGE_EXAMPLES", "6 erros de leakage e a versão segura"), ("FORECAST_FEATURES", "features do forecast de receita (grain: dia)"),
            ("ANOMALY_FEATURES", "features, z-scores e score do IsolationForest")]
    sheet_readme(wb, info, len(raw), raw["campaign_id"].nunique(), SAMPLE_DAYS, f"{perf['date'].min().date()} a {perf['date'].max().date()}")
    sheet_raw(wb, raw)
    sheet_features(wb, feats, cache)
    sheet_dictionary(wb)
    sheet_target(wb, feats, raw)
    sp = sheet_split(wb, full_feats)
    d_in = sheet_model_input(wb, feats)
    sheet_leakage(wb, raw, feats, full_feats, sp)
    fc = sheet_forecast(wb, perf)
    an, _ = sheet_anomaly(wb, perf, raw)
    wb.calculation.fullCalcOnLoad = True
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    inject_cached_values(path, wb.sheetnames, cache)
    return {"path": path, "raw_rows": len(raw), "campaigns": raw["campaign_id"].nunique(), "days": SAMPLE_DAYS, "sheets": wb.sheetnames,
            "model_input_rows": len(d_in), "anomalies": int(an["is_anomaly"].sum()), "split_rows": {k: len(v) for k, v in sp.items()}}


if __name__ == "__main__":
    out = build()
    print(out)
