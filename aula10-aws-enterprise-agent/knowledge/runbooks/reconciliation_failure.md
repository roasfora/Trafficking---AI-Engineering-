# Runbook — reconciliation failure
> Pedagogical example · synthetic documentation · not a real company policy.

**Symptom:** `reconciliation_cost` is WARN (> 2% difference) or FAIL (> 10%) between our cost and the total reported by the provider.

**Steps:** 1) check currency conversion (TrafficJunky is USD → EUR) and the rate used; 2) check the day boundary (provider timezone vs Lisbon); 3) check for missing campaigns or pages (see pagination_failure.md); 4) compare totals per campaign to locate the difference; 5) re-run after fixing the cause.

**Note:** a small WARN is often a timing or FX difference. State the observed difference and the check, and do not claim a cause without evidence.
