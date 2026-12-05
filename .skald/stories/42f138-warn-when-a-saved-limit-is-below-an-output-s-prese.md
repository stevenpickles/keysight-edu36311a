---
title: "Warn when a saved limit is below an output's present setting"
status: "review"
rank: 40
tags: ["gh:21", "safety", "v0.2.0"]
blocked_by: []
assignee: "claude"
created_at: "2026-12-04T15:53:17Z"
updated_at: "2026-12-05T15:33:54Z"
---
## Requirements

`Limits.set` (supply.py:116-124) saves a voltage or current limit without comparing it with the output's present settings. An output can stay live at 12 V under a newly saved "5 V limit", and the page shows nothing wrong. It's caught only when "also set the over-voltage limit" is ticked, and then only for voltage.

- Saving a limit below an output's present setting is allowed, since the limit restricts future changes, but the page says so plainly: "Output 1 is set to 12 V, above the 5 V limit you just saved. Lower it?"
- The card keeps showing a warning while a setting is above its limit, for example on the protection line.
- The supply isn't changed automatically.

## Acceptance
- [x] Unit test: the limits response reports which present settings are above the new limits.
- [x] Browser test: saving a limit below the setting shows the message and the card warning; lowering the setting clears it.

## [claude] 2026-12-05 15:33 UTC · decision
The /api/limits response is now {limits, above} (was the limits dict). After saving, the page fills the setting field with the limit and marks it changed, so lowering it is one Apply (or a hold if live); nothing is sent automatically. The browser test's existing 5 V limit step already hit this case (the fake starts at 5.05 V), so it became the check.
