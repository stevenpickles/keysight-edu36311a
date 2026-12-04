---
title: "Browser test: holds sometimes don't complete"
status: "backlog"
rank: 10
tags: ["bug", "gh:11", "test"]
blocked_by: []
created_at: "2026-12-04T15:11:08Z"
updated_at: "2026-12-04T15:11:08Z"
---
## Requirements

GitHub issue #11. `node tests/ui_test.mjs` now and then fails a hold check ("holding applies live", or "output on, CV badge" on release/0.1.0); reruns pass. `hold()` in tests/ui_test.mjs keeps the mouse down 1300 ms against the page's 1000 ms hold. Holds work on the real supply.

## Acceptance
- [ ] Find whether the press lands while the button is disabled (`busy`) or the headless browser's timers stall.
- [ ] Fix the test (wait until the button is enabled, or similar), and the page if it is at fault.
- [ ] Ten browser-test runs in a row pass.
