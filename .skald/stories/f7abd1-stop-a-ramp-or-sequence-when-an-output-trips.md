---
title: "Stop a ramp or sequence when an output trips"
status: "ready"
rank: 5
tags: ["gh:19", "safety", "v0.2.0"]
blocked_by: []
created_at: "2026-12-04T15:53:13Z"
updated_at: "2026-12-04T15:54:00Z"
---
## Requirements

A running ramp or sequence ignores protection trips. Its only check (`Runner._check`, runner.py:385-390) is for Stop and ALL OFF. A tripped output still reads as on, so nothing raises:
- If an output trips mid-sequence, later steps still change settings and switch other outputs on.
- A ramp keeps raising a tripped output's setting.

- Each job step checks the latest status. If any output has tripped since the job started (OVP, OCP, or a hardware fault), the job stops.
- On a trip the job ends as it would on Stop, honouring "then all off" if that was chosen. Its status text names the output and the protection, for example "stopped: output 2 tripped (over-current)".
- A trip already present when the job starts: refuse to start, saying which output to clear.
- The trip alert itself is unchanged.

## Acceptance
- [ ] Unit test: a sequence stops at the next step after the fake supply trips an output; later steps aren't sent.
- [ ] Unit test: a ramp stops when its output trips; with "then all off", every output is off afterwards.
- [ ] Unit test: starting a job with an output tripped is refused.
- [ ] Real supply: a sequence with OCP set and the load pushed over the limit stops at the trip.
