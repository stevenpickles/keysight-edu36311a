# EDU36311A web UI

Local web page for a Keysight EDU36311A triple-output supply, over SCPI on port 5025.
Python standard library only; served on 127.0.0.1. Other computers reach it only through a reverse
proxy on the same machine (nginx with HTTPS) and `--allow-host`; see README "Running on a bench computer".

Run: `python server.py --ip <supply address> [--port 8311]`, then open http://127.0.0.1:8311/. See README.md.
Tests: `python -m unittest` (simulated supply) and `node tests/ui_test.mjs` (browser, needs Edge).

## Files
- `supply.py`: the SCPI link and every safety check on writes.
- `runner.py`: background sampling, CSV logs, totals, alerts, named stores, ramps and sequences.
- `server.py`: HTTP layer (`App` maps requests to the above).
- `index.html`: the page. `fonts/`: Ioskeley Mono v2.2.0 (OFL-1.1).
- Local data, not in git: `limits.json`, `presets.json`, `sequences.json`, `logs/`.

## Features
Set voltage, current, OVP, OCP and delays with read-back; on/off per output; ALL OFF; CV/CC/TRIPPED
status; clear trip; watts, charge and energy, min/max while on; alerts (banner, sound, desktop
notification) on trip, fault and CC; charts and table; CSV logging; presets; ramps; saved timed
sequences; tracking; beeper; front-panel mode (local, remote, fully locked); per-output limits, which
can also set the supply's own OVP just above the voltage limit (5% or 0.2 V, rounded up).

## Safety rules (enforced by the server)
1. Every write is validated: real channel, finite number, the supply's own MIN/MAX (re-read on every
   connect), my limits, and voltage not above OVP. No raw SCPI endpoint. All values are read back.
2. All-off bumps a generation counter before taking the lock, so nothing queued earlier can write after
   it; polls give way between queries; it reconnects and resends once; it zeroes turn-off delays first,
   confirms with OUTP? and MEAS:VOLT?, then restores them. It also stops any job.
3. A change to a live output needs an explicit live flag. Output-on is refused above a limit.
4. Tracking: both 30 V outputs must be off to enable; voltage writes check the partner too.
5. Delays are capped at 10 s. Clear trip turns the output off first and confirms it stays off.
6. Presets validate every output before writing any. *SAV/*RCL are not used.
7. Host header check and JSON content type on every request (blocks other websites).

## Behavior of this supply, found by testing (firmware K-01.03.03)
- OUTP? reports the configured state: a tripped output still reads 1, and ISUM<n>:COND reads 4
  (undocumented). The page shows TRIPPED from the trip flags instead.
- After OUTP:PROT:CLE the trip flags take 1 to 2 s to clear.
- SYST:LOC does not hold over LAN; SYST:COMM:RLST LOC does, even while the page keeps polling.
- A command from a second client can interrupt the page's query (-410); the page shows "not
  responding" for about 2 s, then reconnects.
- A screenshot is available with HCOP:SDUM:DATA? (BMP, 800x480, RGB555, about 6 s); the page colors
  were sampled from it.
- Typical write round trip 1 to 4 s including read-back; all-off answered in 1 to 3.5 s.

## Not done / limits
- If this PC or server stops mid-ramp or mid-sequence, outputs stay at their last values.
- Alerts are only raised while the page is open (events are kept on the server, last 200).
- My limits are software-only; only the OVP is enforced by the supply.
- Remote access is through a reverse proxy only: no sign-in, anyone who reaches the page controls the
  supply, Stop server stays local-only.
- Out of scope: users and sign-in, raw SCPI console, calibration, firmware.

## History
Planned 2026-12-02, reviewed by Fable (verdict: build with changes; all changes adopted). The review's
cuts: *SAV/*RCL, triggered changes, display control.

## Latency (2026-12-02, built after Fable's review: build with changes)
Before: clicks took 1-4 s to confirm; front-panel changes reached the page in up to ~3 s.
After, on this supply: switching an output median 130-220 ms, max ~0.8 s; status refresh ~0.2 s
(max ~0.7 s); the page polls every 0.25 s and also takes the state returned by each write.

How:
- Status (on/off, set values, trips, CV/CC, tracking) is one combined query (~33 ms); settings
  (OVP, OCP, delays, beeper, front panel) another (~76 ms). A reply with the wrong number of parts closes
  the connection: on a failing part the supply cuts the reply short, or answers late into the next query.
- The sampler takes the lock per reading and gives way to waiting writers, before and after taking the
  lock (Python's lock is not fair). Writes and all-off hold the lock for their whole operation.
- Every reading and write is numbered under the lock; an older reading never replaces a newer one, and
  the page ignores states older than the one shown. Writes publish a status read inside their own lock
  hold and return it in the reply. Switching an output uses 2-3 round trips (limit check; command;
  error check and status in one reply).
- Only outputs that are on are measured each cycle (0.1-0.15 s each); all three every 4 s.
- Energy, min/max, history and CSV rows come only from voltage+current pairs with no write and no
  on/off change between them. CSV rows: about one per second while an output is on, one per 4 s
  when all are off.
- CC/CV events are limited to one per output per 5 s. A server restart resets the page's alert state.
- Fable's advice not to use Server-Sent Events was followed: each open tab would hold one of the browser's
  ~6 connections per site and could block ALL OFF.

Found while building:
- After a measurement the supply is sometimes slow to answer (60-400 ms per query instead of ~8 ms).
- A new connection can receive a reply meant for an earlier client; the server skips replies until it
  sees the identity string.
- ALL OFF sends OFF at once, but its reply waits up to 1.5 s for outputs to fall below 0.5 V; with no
  load connected that discharge is slow.

## Adversarial review (2026-12-02, Fable) and fixes
Fable found no way to turn an output on or raise a value past the checks. Fixed, each with a test that
fails on the old code:
- ALL OFF sends `OUTP:DEL:FALL 0` and `OUTP OFF` as its first bytes, even on a fresh connection, before
  any query (it used to need *IDN?, 8 range queries and a delay query first). Delays are restored from
  the newest settings reading.
- A write cancelled by ALL OFF stops querying at once (cancellation points in validation; no snapshot).
- Unexpected bytes before a query close the link instead of being read as the answer; strict 0/1 and
  error-queue replies; ALL OFF fails as "not confirmed" if its own status read fails.
- Several outputs in one change: all OVP raises first, then currents, voltages, OVP lowers (with tracking,
  output 2's voltage moves output 3, whose OVP must already be up).
- Concurrent ALL OFFs keep readers waiting until the last one ends; limits file has a lock and each writer
  its own temp file; log start can't show a file that failed to open.
- HTTP: frame-ancestors 'none' and X-Frame-Options DENY (clickjacking); every bad request gets an answer
  (huge numbers, deep JSON, bad `since`).
- Page: keeps polling during actions; every request has a time limit; shows "no update for N s" when
  stale; messages expire; live or hidden changes ask first, naming the values; own-property preset names.
- Totals ignore tripped outputs (they still read "on").
- CC alerts need 1 s in CC and 1 s since switching on (charging the output caps causes a brief CC).

Found on the supply while fixing (firmware K-01.03.03):
- With a turn-off delay, OUTP? reads 0 at once while the output keeps regulating (ISUM reads CV) until
  the delay ends. The page shows "Turning off", measures it, and counts it as live.
- Neither FALL 0 + OFF nor a second OFF cuts a running turn-off delay short. VOLT 0 does (ON then OFF
  also does, but sends ON, so it is not used). ALL OFF holds such outputs at 0 V and restores their
  voltage setting once they report off, unless the setting was changed meanwhile.
Not changed: a request sent just before ALL OFF but handled just after it can still run (ms window);
alerts lag in background tabs (browser timer throttling).

## Release gaps closed for 0.1.0 (2026-12-02)
- Errors already in the supply's queue (front panel, other programs) are listed as "supply" events
  instead of being discarded by the drain before each write; the sampler also checks the queue ~1/s.
- Power-on state (OUTP:PON:STAT?) is read at connect; anything but RST shows a warning with a fix
  (OUTP:PON:STAT RST, non-volatile). This unit was found set to RCL0; left unchanged for the owner.
- Each page request carries the all-off generation it last saw; the server refuses it if an ALL OFF
  came since, and uses that generation for the write's own cancellation check (closes the ms window).
  Found by its test: generation 0 was treated as "not given" (`or`), now an explicit None check.
- The page's poll timer runs in a Web Worker, which browsers do not slow in background tabs.
- No default supply address (--ip or EDU36311A_IP). Version 0.1.0 shown in the page and --version.
- Tested: Python 3.12-3.15 (tests made independent of Windows' coarse 3.12 clock); Edge and Chrome
  (browser test finds either, or BROWSER). Firefox: headless screenshots fail on this machine; untested.
Before tagging v0.1.0: test with a real load (current measurement, CC alert, OCP trip, energy).
