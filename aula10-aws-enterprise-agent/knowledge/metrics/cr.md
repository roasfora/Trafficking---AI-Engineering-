# CR — conversion rate
> Pedagogical example · synthetic documentation · not a real company policy.

**Definition:** share of clicks that became an approved conversion.

**Formula (aggregate):** `CR = SUM(conversions) / SUM(clicks)`. Ratio of sums. "Conversions" means *approved* conversions, not raw postbacks.

**Grain:** `campaign_id × date`.

**Providers:** all three report conversions. Conversions can arrive late (postback delay), so the last 2 days may be under-reported.

**Limitations:** NULL when clicks = 0. Do not compare CR across providers without checking the conversion definition.

**Example:** 10 000 clicks and 300 approved conversions give CR 3.0%.

**Possible errors:** counting pending conversions; using today's partial data.

**Investigation:** if CR drops only for yesterday, wait for late postbacks before acting.
