# Runbook — pagination failure
> Pedagogical example · synthetic documentation · not a real company policy.

**Symptom:** the daily total of a provider falls sharply and the number of campaigns with rows also falls. The check `pagination` shows fewer pages than expected (for example 3 of 4) and `completeness_row_count` is WARN.

**Why it is dangerous:** the provider API returns no error when a page is missing; spend is silently under-reported.

**Steps:** 1) compare the number of campaigns with spend yesterday against the average of the 7 previous days; 2) check the ingestion logs: was every page requested (`page` up to `total_pages`)?; 3) check `completeness_row_count` in the Data Quality results; 4) if pages are missing, re-run the ingestion for that day and re-run the checks.

**Do not** report the drop as a business change before these steps.
