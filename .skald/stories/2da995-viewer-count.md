---
title: "Viewer count"
status: "backlog"
rank: 100
tags: ["enhancement", "gh:25", "later"]
blocked_by: []
created_at: "2026-12-04T15:53:26Z"
updated_at: "2026-12-04T15:53:26Z"
---
## Requirements

Split from #18. Show how many pages are watching the supply, so people know someone else may be changing it.

Behind an nginx proxy every visitor arrives from 127.0.0.1, so counting needs a random ID per browser tab, sent with each poll, and expiry after a few seconds without polls. "Output N turned on/off" events (#22) cover most of the need, so this waits until #18 is in use.

## Acceptance
- [ ] Two tabs show "2 viewers"; closing one returns to 1 within 10 s.
