---
title: "List and download CSV logs from the page"
status: "backlog"
rank: 90
tags: ["enhancement", "gh:24", "later"]
blocked_by: []
created_at: "2026-12-04T15:53:24Z"
updated_at: "2026-12-04T15:53:24Z"
---
## Requirements

Once the server runs on a bench computer (#18), its CSV logs are on that machine. Let people list and download them from the page.

- `GET /api/logs` lists files in `logs/` with size and time; `GET /logs/<name>` downloads one.
- Serve only names matching the generated pattern (`edu36311a-YYYYMMDD-HHMMSS.csv`). Anything else gets 404, so there's no path traversal.
- A list under Charts and logging: name, size, a download link, and which one is being written now.

## Acceptance
- [ ] Unit tests: listing; download; `../`, absolute paths and unmatched names refused.
- [ ] Browser test: the current log appears in the list and downloads.
