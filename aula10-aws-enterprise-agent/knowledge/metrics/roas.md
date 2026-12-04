# ROAS — return on ad spend
> Pedagogical example · synthetic documentation · not a real company policy.

**Definition:** revenue earned per unit of spend.

**Formula (aggregate):** `ROAS = SUM(revenue) / SUM(cost)`.

**Grain:** `campaign_id × date`.

**Providers:** **only Voluum reports revenue.** Erobella and TrafficJunky do not report revenue per campaign, so their ROAS is NULL — not 0, and it must never be estimated.

**Limitations:** the last 2 days can be under-reported (revenue arrives with the conversions). A day with ROAS < 1 loses money that day; pausing decisions use a 7-day window and belong to people.

**Example:** revenue 1 280 EUR and cost 1 000 EUR give ROAS 1.28 (1.28 EUR returned per 1 EUR spent).

**Possible errors:** computing ROAS for providers without revenue; averaging daily ROAS values.

**Investigation:** compare with the 7-day ROAS, then check the revenue_not_null and freshness checks.
