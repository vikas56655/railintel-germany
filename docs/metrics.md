# KPI definitions

Grain: one scheduled station arrival or departure per service occurrence. Do not mix arrivals and departures without an explicit aggregation.

- Observed punctuality: observed events less than six minutes late divided by observed events. Early events count as punctual. This is a project metric, not a claim of equivalence to DB official reporting.
- Known cancellation share: confirmed cancellations divided by scheduled events; incomplete coverage can underestimate the actual rate.
- Mean, median and 90th percentile delay: observed minus scheduled timestamp in minutes, observed events only.
- Coverage: observed and cancelled events divided by scheduled events; unknown events reported separately.

Timetable change snapshots alone cannot establish completed operations or comprehensive scheduled denominators. A planned timetable feed and verified observation semantics are required before producing real KPIs. Source timestamps, availability times and timezone conversions must be audited.
