"""Persistir os segmentos (clustering) em ml.campaign_clusters."""

from __future__ import annotations

import pandas as pd
from psycopg.types.json import Jsonb


def persist_segments(conn, seg: pd.DataFrame, snapshot) -> int:
    for r in seg.itertuples(index=False):
        d = {k: float(getattr(r, k)) for k in ("cpc", "ctr", "cr", "roas", "spend_per_day", "age_days")}
        conn.execute(
            "INSERT INTO ml.campaign_clusters (snapshot_date, campaign_id, cluster_id, cluster_label, details) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (snapshot_date, campaign_id) DO UPDATE SET cluster_id = EXCLUDED.cluster_id, cluster_label = EXCLUDED.cluster_label, details = EXCLUDED.details",
            (snapshot, int(r.campaign_id), int(r.cluster_id), r.cluster_label, Jsonb(d)))
    conn.commit()
    return len(seg)
