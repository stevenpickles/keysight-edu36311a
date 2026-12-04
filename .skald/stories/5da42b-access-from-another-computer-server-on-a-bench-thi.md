---
title: "Access from another computer (server on a bench thin client)"
status: "backlog"
rank: 40
tags: ["enhancement", "gh:18", "security", "v0.2.0"]
blocked_by: []
created_at: "2026-12-04T15:14:52Z"
updated_at: "2026-12-04T15:20:46Z"
---
## Requirements

Use case: a thin client on the workbench (for example a Raspberry Pi next to the supply) runs the server, and someone elsewhere on the network uses the page.

**Decided (Q1):** no sign-in; HTTPS comes from an nginx reverse proxy on the thin client, not from the server; anyone who can reach the page may control the supply.

So the server keeps listening on 127.0.0.1 only, and nginx on the same machine is the only thing exposed to the network. It terminates HTTPS and passes requests to `http://127.0.0.1:8311`.

- **Host check behind a proxy:** `_host_ok()` accepts only `127.0.0.1:<port>` and `localhost:<port>`, to block DNS rebinding. Either:
  - document `proxy_set_header Host 127.0.0.1:8311;` in the nginx config, so no code change is needed;
  - or add an option listing extra allowed host names, so the page's real name is checked as well.

  Pick one and test it.
- **Other websites still can't control it:** the JSON content type forces a CORS preflight, which is never granted. Also check `Origin` on POSTs against the allowed names, since the page is now reachable from other machines.
- **Several users:** anyone may control the supply. The page already shows changes from anywhere within about 0.2 s. Add a "N viewers" indicator so people know someone else may be making changes.
- **ALL OFF** works for every user, as today.
- **README:** a "Running on a bench computer" section, covering:
  - an example nginx server block: HTTPS, `proxy_pass`, the Host header, `proxy_read_timeout` above 30 s for long actions;
  - starting the server as a service with `--no-browser` (#16);
  - the risk that anyone who can reach the page controls the supply, so it belongs only on a trusted network. Optional nginx basic auth or a client certificate can be added later.

## Acceptance
- [ ] Default behaviour unchanged: 127.0.0.1 only.
- [ ] Through nginx with HTTPS, the page works from another computer: readings, a change, turning an output on and off, ALL OFF.
- [ ] A request with a Host or Origin that isn't allowed is refused (unit test).
- [ ] Viewer count shows 2 with two pages open.
- [ ] README section with the nginx example, checked on the thin client.

## [claude] 2026-12-04 15:14 UTC · question
Before building: (1) sign-in by password (typed once, kept in a session cookie) or by a long token in the URL/bookmark? (2) plain HTTP on a trusted bench network, built-in TLS, or behind a reverse proxy? (3) several viewers with anyone able to control, or one controller at a time with others watching?

## [claude] 2026-12-04 15:20 UTC · decision
Answers Q1 [claude] 2026-12-04 15:14 UTC · Before building: (1) sign-in by password (typed once, kept in a session cookie) or by a long token in the URL/bookmark? (2) plain HTTP on a trusted bench network, built-in TLS, or behind a reverse proxy? (3) several viewers with anyone able to control, or one controller at a time with others watching?
No sign-in. HTTPS through an nginx reverse proxy on the thin client, not built into the server. Anyone who can reach the page may control the supply.
