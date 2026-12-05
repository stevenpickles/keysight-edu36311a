---
title: "Stop the server from the page"
status: "review"
rank: 10
tags: ["enhancement", "gh:13", "v0.2.0"]
blocked_by: []
assignee: "claude"
created_at: "2026-12-04T15:11:08Z"
updated_at: "2026-12-04T16:56:26Z"
---
## Requirements

GitHub issue #13. Today the server runs until Ctrl+C, so it's easy to leave it running against a supply that's powered down. Also, only Ctrl+C shuts it down cleanly (`server.py:253` catches only `KeyboardInterrupt`). On SIGTERM (a service manager) or a closed console window, a job's "then all off" doesn't run and the CSV log isn't closed.

- **One shutdown function** used by Ctrl+C, SIGTERM, SIGBREAK / console close on Windows, and the button. It:
  - stops any ramp or sequence and honours its "then all off";
  - closes the CSV log;
  - closes the supply connection;
  - stops the HTTP server.

  Exit status 0.
- A **Stop server** button in the bottom settings section, not in the header next to ALL OFF.
- **Only on the bench computer:** shown and accepted only when the page was opened as `127.0.0.1` or `localhost`. Through the proxy (#18) a remote user could otherwise stop a headless server with no way to restart it.
- Confirmation first. If an output is on, or a ramp or sequence is running, the confirmation says outputs stay at their values (no watchdog) and offers ALL OFF first.
- Afterwards the page says the server was stopped and how to start it again.
- Front panel mode is left as it is.

## Acceptance

- [x] Unit test: the shutdown function stops a job with "then all off" (outputs off), closes the log and the connection, and stops the HTTP server.
- [x] Unit test: `/api/shutdown` with a Host other than 127.0.0.1/localhost is refused.
- [ ] SIGTERM on Linux (CI) and console close on Windows run the same shutdown (checked by hand on Windows).
- [x] Browser test: the confirmation and the stopped message (run last).
- [ ] Real supply: stop with outputs off; with one on, the confirmation warns.

## [claude] 2026-12-04 16:52 UTC · decision
One App.close() (idempotent, any thread) used by server.run() for Ctrl+C, SIGTERM, SIGBREAK, Stop server, and by a Windows SetConsoleCtrlHandler for console close/log-off/shutdown. /api/shutdown answers before shutting down, only when Host is 127.0.0.1/localhost. SIGTERM test runs on Ubuntu CI (skipped on Windows). Left: console close on Windows and the real-supply check, by hand.
