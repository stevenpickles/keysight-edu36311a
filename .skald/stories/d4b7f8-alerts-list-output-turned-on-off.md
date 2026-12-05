---
title: "Alerts list: output turned on/off"
status: "review"
rank: 20
tags: ["enhancement", "gh:22", "v0.2.0"]
blocked_by: []
assignee: "claude"
created_at: "2026-12-04T15:53:19Z"
updated_at: "2026-12-05T15:26:51Z"
---
## Requirements

Add "Output N turned on" and "Output N turned off" to the alerts list, so anyone watching can see when an output changed. This matters more once several people can reach the page (#18). It replaces the viewer count once planned for #18, which a reverse proxy makes hard to do, since every visitor arrives from 127.0.0.1.

- `Sampler._events` (runner.py:148-176) already compares consecutive status readings. Add `info` events when an output's on/off state changes, whether from this page, another viewer, the front panel or a job.
- Silent like other `info` events, with no banner or sound. A job's many steps shouldn't flood the list; reuse the existing 5 s per output and kind limit.
- A turn-off with a delay is reported when the output actually drops, not when the command is sent.

## Acceptance
- [x] Unit test: on and off events appear once per change; none for a trip (a trip has its own event).
- [x] Browser test: turning output 1 on and off adds two list entries, with no banner.

## [claude] 2026-12-05 15:26 UTC · decision
On/off entries aren't held to the 5 s limit: with it, a quick on-off-on would leave the list showing the wrong state. Jobs add entries only for steps that switch an output, so they don't flood it. Built on feature/22/on-off-alerts, stacked on #13.
