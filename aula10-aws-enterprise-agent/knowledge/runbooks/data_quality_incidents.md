# Runbook — Data Quality incidents
> Pedagogical example · synthetic documentation · not a real company policy.

Check results are PASS, WARN or FAIL, produced by deterministic rules (not by a model).

1. **FAIL** on a published dataset: do not use that provider/day for decisions; notify the pipeline owner.
2. **WARN:** numbers can be used **with an explicit caveat** naming the check and the observed value. WARN is not "all fine".
3. Investigation order: freshness → completeness (volume vs 7-day median) → pagination → validity → reconciliation → anomalies.
4. A completeness or pagination WARN on the same day as a spend drop is the first hypothesis to confirm, **before** concluding that campaigns changed.
5. An *anomaly* is a signal, not an error: confirm it against the other checks.
6. Never present a cause as confirmed without evidence in the data. Recommend what to verify; people decide on budgets and pauses.
