---
title: "Access from another computer (server on a bench thin client)"
status: "review"
rank: 70
tags: ["enhancement", "gh:18", "security", "v0.2.0"]
blocked_by: []
assignee: "claude"
created_at: "2026-12-04T15:14:52Z"
updated_at: "2026-12-05T15:44:03Z"
---
## Requirements

Use case: a thin client on the workbench (for example a Raspberry Pi next to the supply) runs the server, and someone elsewhere on the network uses the page.

**Decided (Q1):** no sign-in; HTTPS comes from an nginx reverse proxy on the thin client, not from the server; anyone who can reach the page may control the supply.

So the server keeps listening on 127.0.0.1 only, and nginx on the same machine is the only thing exposed to the network. It terminates HTTPS and passes requests to `http://127.0.0.1:8311`.

- **Allowed host names:** an `--allow-host NAME` option, repeatable, for example `--allow-host bench.lan`. Requests whose Host is one of these names or 127.0.0.1/localhost are accepted. nginx passes the real Host (`proxy_set_header Host $host;`). Don't rewrite Host to 127.0.0.1 in nginx: that would defeat the DNS rebinding check in `_host_ok()` (server.py:159-165) for all proxied traffic.
- **Origin check:** on every POST, `Origin`, when present, must be `https://<allowed name>`, `http://127.0.0.1:<port>` or `http://localhost:<port>`. This is on top of the JSON content type forcing a CORS preflight.
- **Anyone may control the supply,** and ALL OFF works for every user. The viewer count moved to #25. On/off entries in the alerts list (#22) show remote changes.
- **Docs that become wrong:** README line 85 ("Only this PC can open the page"), and PLAN.md's "Out of scope: remote access".
- **README: a new section, "Running on a bench computer",** with:
  - an nginx server block: HTTPS, `proxy_pass`, `proxy_set_header Host $host`, and `proxy_read_timeout` above 30 s;
  - a service unit using `--no-browser` (#16) and `--allow-host`;
  - a warning that anyone who can reach the page controls the supply, so a remote user can switch an output on while someone is working on the circuit. Keep it to a trusted network; nginx basic auth or client certificates can be added there.
- **Stop server** stays local-only (#13).

## Acceptance

- [x] Default behaviour unchanged: 127.0.0.1 only, no extra hosts.
- [x] Unit tests: an allowed name is accepted; an unlisted Host gets 403; a POST with a foreign Origin is refused.
- [ ] Through nginx with HTTPS, the page works from another computer: readings, a change, turning an output on and off, ALL OFF.
- [ ] README section with the nginx example and service unit, checked on the thin client; line 85 and PLAN.md corrected.

## [claude] 2026-12-04 15:14 UTC · question
Before building: (1) sign-in by password (typed once, kept in a session cookie) or by a long token in the URL/bookmark? (2) plain HTTP on a trusted bench network, built-in TLS, or behind a reverse proxy? (3) several viewers with anyone able to control, or one controller at a time with others watching?

## [claude] 2026-12-04 15:20 UTC · decision
Answers Q1 [claude] 2026-12-04 15:14 UTC · Before building: (1) sign-in by password (typed once, kept in a session cookie) or by a long token in the URL/bookmark? (2) plain HTTP on a trusted bench network, built-in TLS, or behind a reverse proxy? (3) several viewers with anyone able to control, or one controller at a time with others watching?
No sign-in. HTTPS through an nginx reverse proxy on the thin client, not built into the server. Anyone who can reach the page may control the supply.

## [claude] 2026-12-05 15:44 UTC
Built on feature/18/remote-access. Left for the bench: through nginx with HTTPS from another computer (readings, a change, on/off, ALL OFF), and checking the README nginx block and service unit on the thin client. The proxy must pass $host (never carries a port), so Host 127.0.0.1:<port> can only come from this computer; shutdown also refuses a non-local Origin.
