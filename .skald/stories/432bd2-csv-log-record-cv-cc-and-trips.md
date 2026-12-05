---
title: "CSV log: record CV/CC and trips"
status: "review"
rank: 30
tags: ["enhancement", "gh:20", "v0.2.0"]
blocked_by: []
assignee: "claude"
created_at: "2026-12-04T15:53:15Z"
updated_at: "2026-12-05T15:29:00Z"
---
## Requirements

The CSV log can't show when an output was current limiting or tripped:
- the header (runner.py:261-262) has only on, set and measured values per output;
- a tripped output is logged as on=1;
- events are kept only in memory (the last 200).

An unattended log should show it.

- Add a `mode<n>` column per output (`CV`, `CC`, `off`, `tripped-ovp`, `tripped-ocp`, `fault`) at the **end** of each row, after the existing columns, so scripts reading the current columns keep working.
- `on<n>` keeps meaning what the supply reports; the README explains that a tripped output reads on=1 with mode `tripped-â€¦`.
- README Limitations / CSV description updated.

## Acceptance
- [x] Unit test: header has the new columns at the end; rows show CV, CC and a trip from the fake supply.
- [x] Existing log tests pass unchanged apart from the added columns.

## [claude] 2026-12-05 15:28 UTC
Built on feature/20/csv-mode, stacked on #22. mode_name() in runner.py; README CSV line lists the columns. Log rows are ~15 bytes longer.
