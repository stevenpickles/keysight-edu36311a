---
title: "Review leftovers before 0.2.0"
status: "review"
rank: 90
tags: ["gh:38", "v0.2.0"]
blocked_by: []
assignee: "claude"
created_at: "2026-12-05T17:45:24Z"
updated_at: "2026-12-05T17:54:04Z"
---
## Requirements

GitHub issue #38. Fable's non-blocking points from the 0.2.0 review.

## Acceptance

- [x] The comment above remind() describes reminding whenever paused
- [x] Browser test: reminder while paused with every output off
- [x] Unit test: Resume when re-locking the panel gets a garbled reply
- [x] Release workflow requires a dated changelog entry
- [x] The server exits non-zero when the final ALL OFF isn't confirmed

## [claude] 2026-12-05 17:54 UTC
Done on feature/38/review-leftovers. Unit tests 78 pass; browser test passed 4 of 5 runs (one run had 3 hold-to-apply failures earlier in the test, the known #11 area, not the new checks).
