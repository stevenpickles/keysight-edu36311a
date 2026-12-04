---
title: "Access from another computer (server on a bench thin client)"
status: "backlog"
rank: 40
tags: ["enhancement", "gh:18", "security", "v0.2.0"]
blocked_by: []
created_at: "2026-12-04T15:14:52Z"
updated_at: "2026-12-04T15:14:57Z"
---
## Requirements

Use case: a thin client on the workbench (for example a Raspberry Pi next to the supply) runs the server, and someone elsewhere on the network uses the page.

Today the server listens on 127.0.0.1 only. `_host_ok()` in server.py accepts only the `127.0.0.1` and `localhost` Host headers, to block DNS rebinding, and other websites can't send JSON requests to it. Opening it to the network makes the supply controllable by anyone who can reach the port, so access control is required, not optional.

## Requirements
- `--host` option (default `127.0.0.1`, unchanged). Listening on anything else requires access control to be configured, or the server refuses to start.
- Allowed Host names configurable (the thin client's name and address), so the DNS rebinding check still holds.
- **Access control:** sign-in with a password or token set on the thin client, checked on every request (page, `/api/state`, every POST). Comparisons in constant time, and a session cookie that is `HttpOnly` and `SameSite=Strict`.
- **Who has control:** watching is safe for several people; changing settings from two pages at once is not. At minimum, say on the page that another viewer is connected.
- **ALL OFF** keeps working for any signed-in user.
- **Transport:** the password crosses the network. Plain HTTP is acceptable only on a trusted bench network; document it, or support TLS (certificate and key options) or running behind a reverse proxy.
- README: a section on running it on a thin client, including the risks.

## Acceptance
- [ ] Default behaviour unchanged: 127.0.0.1 only, no sign-in.
- [ ] `--host 0.0.0.0` without access control refuses to start, with a clear message.
- [ ] With access control, a request without a valid session gets 401 (page shows a sign-in form); with one, everything works.
- [ ] The Host check still blocks names that aren't configured.
- [ ] Unit tests for the sign-in, the Host check and the refusal to start; browser test for the sign-in form.
- [ ] Tried from a second computer against a server on another machine.

## [claude] 2026-12-04 15:14 UTC · question
Before building: (1) sign-in by password (typed once, kept in a session cookie) or by a long token in the URL/bookmark? (2) plain HTTP on a trusted bench network, built-in TLS, or behind a reverse proxy? (3) several viewers with anyone able to control, or one controller at a time with others watching?
