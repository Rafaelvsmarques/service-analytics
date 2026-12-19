# Technical interview / Guia de defesa técnica

## Demonstration
Run the fixed snapshot in the README. Explain why 10 imported rows yield 9 opened tickets and 5 resolved tickets. Identify one closed breach, one overdue open ticket, and one pending open ticket. Export the trends, then change the snapshot and observe the formerly future resolution move to resolved.

## Questions
- **What is ETL?** Read the CSV, validate its shape/unique IDs/timestamps/domain values, normalize to UTC, derive an as-of snapshot, then calculate and export aggregates. Invalid imports fail rather than silently distort totals.
- **What is the SLA denominator?** Breaches among all assessed records (closed plus overdue open). Pending open are excluded. The separate resolved-met ratio is closed-met divided by closed. Explain why conflating the denominators misleads.
- **What is MTTR here?** Mean elapsed opening-to-resolution duration, includ­ing nonworking time and pauses; not necessarily mean repair time. Closed only; the median reflects an alternative view of duration distribution.
- **How is backlog reconstructed?** Opening and resolution events at or before the snapshot; daily series starts with backlog before its first date and increments arrivals minus resolutions.
- **How are offsets handled?** Reject naive dates, convert offset-aware datetimes to UTC, apply UTC-day boundaries. A business calendar would need a separate model and tests.
- **Which features are missing?** Reopenings, pauses, business-hours calendars, transfers, multiple teams, priority-history, real SLA policies, authorization and security controls.
- **What is validated?** 19 real automated tests with known sample metrics and CLI export. Not externally validated corporate performance.

## Practice
1. Add a synthetic ticket resolving exactly at SLA and one resolving one second after; verify tests.
2. Translate an offset-aware opening near midnight to the UTC report date.
3. Design a schema for status changes, pauses and priority reassignment; explain why a single ticket snapshot is insufficient.
4. Add a measured percentile with a documented definition and test it on an outlier.
5. Consider how privacy risks change when analyzing real ticket content.

Honest CV bullet: "AI-assisted Python service desk analytics prototype with validated CSV ETL, UTC-normalized as-of snapshots, SLA/backlog/MTTR metrics, trend exports and automated tests." Use once you can independently reproduce and defend the implementation.
