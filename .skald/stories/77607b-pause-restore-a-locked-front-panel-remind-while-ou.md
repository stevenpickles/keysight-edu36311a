---
title: "Pause: restore a locked front panel, remind while outputs are on"
status: "backlog"
rank: 80
tags: ["gh:23", "safety", "v0.2.0"]
blocked_by: []
created_at: "2026-12-04T15:53:22Z"
updated_at: "2026-12-04T15:53:22Z"
---
## Requirements

Follow-ups to the Pause for front panel button (#7):
- Pause always switches the supply to local mode (`App.watch`, server.py). Resume doesn't restore an earlier "every key locked" (RWL) mode.
- A pause has no time limit, and while paused there are no alerts, logging or trip detection. With remote users (#18), one person's pause hides the supply from everyone.

- Remember the front panel mode before pausing; on Resume, restore RWL if that's what it was (REM and LOC are left as they are).
- While paused with an output on, remind the person: a banner after 5 minutes, repeated every 5 minutes, with the beep the page already uses for alerts. Don't resume automatically, since that would interrupt keypad entry.
- Every viewer sees who paused and since when; the message line already shows since when.

## Acceptance
- [ ] Unit test: pause from RWL, then resume, leaves RWL; pause from REM, then resume, leaves LOC.
- [ ] Browser test with a short reminder interval: the reminder appears while paused with an output on.
