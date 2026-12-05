---
title: "Open the page in the browser when the server starts"
status: "review"
rank: 60
tags: ["enhancement", "gh:16", "v0.2.0"]
blocked_by: []
assignee: "claude"
created_at: "2026-12-04T15:14:47Z"
updated_at: "2026-12-05T15:39:53Z"
---
## Requirements

Open the page in the default browser once the server is ready, so starting it is one step.

- After the server is listening (and the supply is found), open `http://127.0.0.1:<port>/` with Python's `webbrowser`.
- `--no-browser` turns it off, for running it as a service or on a thin client with no screen. Never opens one when the server listens on another address (see the remote-access story).
- If opening fails, carry on; the address is printed as today.

## Acceptance
- [ ] `python server.py` opens the page once, after the supply is found.
- [x] `--no-browser` doesn't open it.
- [x] Unit test with `webbrowser.open` replaced: called once with the right address, not called with `--no-browser`.
- [x] README Start section updated.

## [claude] 2026-12-05 15:39 UTC
Acceptance 1 (python server.py opens the page once, on the real supply) is a hand check for the release. main() now takes argv so it can be tested; the test replaces App, run and webbrowser.open.
