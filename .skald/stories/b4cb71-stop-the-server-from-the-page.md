---
title: "Stop the server from the page"
status: "ready"
rank: 10
tags: ["enhancement", "gh:13", "v0.2.0"]
blocked_by: []
created_at: "2026-12-04T15:11:08Z"
updated_at: "2026-12-04T15:11:08Z"
---
## Requirements

GitHub issue #13. Today the server runs until Ctrl+C, so it's easy to leave it running against a supply that's powered down.

## Requirements
- A **Stop server** button in the bottom settings section, not in the header next to ALL OFF.
- Confirmation first. If an output is on or a ramp or sequence is running, the confirmation says outputs stay at their values (no watchdog) and offers ALL OFF first.
- `POST /api/shutdown` answers, then stops jobs, closes the CSV log and the supply connection, and calls `server.shutdown()` from another thread; the process exits with status 0.
- Afterwards the page says the server was stopped and how to start it again.
- Front panel mode is left as it is.

## Acceptance
- [ ] Unit test: shutdown closes the log and the connection, and the HTTP server stops.
- [ ] Browser test: the confirmation and the stopped message (run last).
- [ ] Real supply: stop with outputs off; with one on, the confirmation warns.
