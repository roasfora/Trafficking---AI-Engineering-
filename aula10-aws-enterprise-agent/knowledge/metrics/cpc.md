# CPC — cost per click
> Pedagogical example · synthetic documentation · not a real company policy.

**Definition:** average cost paid for each click.

**Formula (aggregate):** `CPC = SUM(cost) / SUM(clicks)` — a *ratio of sums*.
Never use `AVG(cpc)` of individual campaign CPCs as the aggregate CPC: it ignores volume and gives small campaigns the same weight as large ones.

**Grain:** one row per campaign per day (`campaign_id × date`). Aggregates (provider, geo, week) are recomputed from sums of cost and clicks.

**Providers:** reported by Erobella, TrafficJunky and Voluum. TrafficJunky reports cost in USD; analytics converts to EUR.

**Limitations:** CPC is undefined (NULL, not 0) when clicks = 0. Compare CPC only inside the same provider and geo.

**Example:** campaign A: cost 100 EUR, 400 clicks (CPC 0.25); campaign B: cost 50 EUR, 100 clicks (CPC 0.50). Aggregate CPC = 150 / 500 = 0.30 — not (0.25 + 0.50) / 2 = 0.375.

**Possible errors:** averaging CPCs; mixing currencies; missing campaigns (a missing page of the provider API changes both sums).

**Investigation:** if CPC changes abruptly, check clicks and cost separately, then the Data Quality checks `completeness_row_count` and `reconciliation_cost` (see runbooks/data_quality_incidents.md).
