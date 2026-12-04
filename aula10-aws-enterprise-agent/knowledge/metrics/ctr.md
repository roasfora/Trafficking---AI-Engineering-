# CTR — click-through rate
> Pedagogical example · synthetic documentation · not a real company policy.

**Definition:** share of impressions that resulted in a click.

**Formula (aggregate):** `CTR = SUM(clicks) / SUM(impressions)`. Ratio of sums, never the average of daily CTRs.

**Grain:** `campaign_id × date`.

**Providers:** reported by all three providers. Impression definitions differ slightly per provider; compare inside the same provider.

**Limitations:** NULL when impressions = 0. Very low volume makes CTR noisy.

**Example:** 1 000 000 impressions and 9 000 clicks give CTR 0.9%.

**Possible errors:** averaging daily CTRs; comparing providers with different impression counting.

**Investigation:** a CTR fall with stable clicks usually means more impressions (traffic mix); check geo and campaign counts before concluding.
