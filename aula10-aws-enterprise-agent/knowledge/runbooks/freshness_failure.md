# Runbook — freshness failure
> Pedagogical example · synthetic documentation · not a real company policy.

**Symptom:** check `freshness` is WARN (> 6 h) or FAIL (> 30 h since the last load).

**Meaning:** the numbers may be stale. A FAIL means the provider/day must not be used for decisions.

**Steps:** 1) confirm the last successful load time; 2) check whether the scheduler run failed or is still running; 3) re-run the load for the missing day (loads are idempotent); 4) re-run the checks.

**Do not** conclude that a metric fell until freshness is PASS.
