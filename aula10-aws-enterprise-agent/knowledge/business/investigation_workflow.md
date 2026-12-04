# Investigation workflow — a spend drop
> Pedagogical example · synthetic documentation · not a real company policy.

1. **Quantify:** get the spend for the day and compare with the average of the previous 7 days (fact, from the metrics tool).
2. **Trust:** read the Data Quality status for the same provider and day. Name each WARN/FAIL with its observed and expected value.
3. **Look up procedures:** read the relevant runbooks (pagination, freshness, reconciliation) and the provider notes.
4. **Separate facts from hypotheses:** facts come from tools and documents; a cause stays a hypothesis until evidence confirms it.
5. **Recommend verification, not action:** e.g. check API ingestion and campaign-level spend. Do not pause campaigns or change budgets; people decide.
6. **State limits:** if evidence is insufficient, say so.
