---
title: "Browser test: holds sometimes don't complete"
status: "review"
rank: 80
tags: ["bug", "gh:11", "test"]
blocked_by: []
assignee: "claude"
created_at: "2026-12-04T15:11:08Z"
updated_at: "2026-12-05T16:17:02Z"
---
## Requirements

GitHub issue #11. `node tests/ui_test.mjs` now and then fails a hold check ("holding applies live", or "output on, CV badge" on release/0.1.0); reruns pass. `hold()` in tests/ui_test.mjs keeps the mouse down 1300 ms against the page's 1000 ms hold. Holds work on the real supply.

## Acceptance
- [x] Find whether the press lands while the button is disabled (`busy`) or the headless browser's timers stall.
- [x] Fix the test (wait until the button is enabled, or similar), and the page if it is at fault.
- [x] Ten browser-test runs in a row pass.

## [claude] 2026-12-05 16:17 UTC
30 runs on the full stack: one failure, "limit refuses 5.2 V", a click on Apply while the previous Apply was busy (a race in the test I added for #21), now waited for. No hold failure reproduced; hold() now waits for an enabled button and logs presses on a disabled one if a run fails. Final 10 in a row pass.
