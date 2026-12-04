# TrafficJunky
> Pedagogical example · synthetic documentation · not a real company policy.

- Reports cost (USD) and conversions per campaign; **no revenue per campaign** → no ROAS.
- Account timezone is America/New_York: the provider "day" does not match the Lisbon day. Cost is converted to EUR in the analytics layer.
- 9 active campaigns in the synthetic setup. The stats API is **paginated (4 pages per daily pull)**. A missing page under-reports spend **without any error**: fewer campaigns appear and the total falls.
- Single-day spend drops: confirm ingestion first (pagination, completeness) and only afterwards consider bid or budget changes.
