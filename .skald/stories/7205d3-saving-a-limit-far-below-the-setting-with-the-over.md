---
title: "Saving a limit far below the setting with the over-voltage box ticked shows an error"
status: "review"
rank: 100
tags: ["gh:41", "v0.2.0"]
blocked_by: []
assignee: "claude"
created_at: "2026-12-06T15:30:30Z"
updated_at: "2026-12-06T15:30:35Z"
---
## Requirements

GitHub issue #41. Found in v0.2.0 bench testing: with 'Also set the over-voltage limit just above my voltage limit' ticked, a voltage limit whose over-voltage limit would be below the present setting made set_limits raise, so the page showed an error and skipped the fill.

## Acceptance

- [x] set_limits leaves the over-voltage limit alone and returns ovp_skipped instead of raising
- [x] The page reports the limit as usual, fills the field, and says the over-voltage limit wasn't changed
- [x] No 'change its over-voltage limit now?' question when it won't be changed
- [x] Unit and browser tests
- [x] CHANGELOG and README
