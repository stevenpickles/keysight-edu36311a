---
title: "Chart, CSV log and totals skip the whole of a ramp"
status: "review"
rank: 100
tags: ["bug", "gh:40", "v0.2.0"]
blocked_by: []
assignee: "claude"
created_at: "2026-12-06T15:23:23Z"
updated_at: "2026-12-06T15:27:06Z"
---
## Requirements

GitHub issue #40. During a ramp every V+I pair is dropped because each ramp step counts as a write.

## Acceptance

- [x] A ramp's own steps don't drop pairs: chart, CSV log and totals keep readings during a ramp
- [x] Any other write, or an output switching, still drops a pair taken across it
- [x] Unit test for both
- [x] CHANGELOG and README Limitations updated

## [claude] 2026-12-06 15:27 UTC
Fixed on feature/40/ramp-history: ramp steps are gradual writes that don't bump supply.writes. Two unit tests, both fail without the fix. 81 unit tests pass.
