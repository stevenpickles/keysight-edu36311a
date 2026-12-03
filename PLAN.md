# EDU36311A web UI

Local web page for a Keysight EDU36311A triple-output supply, over SCPI on port 5025.
Python standard library only; served on 127.0.0.1 so only this PC can use it.

Run: `python server.py [--ip 192.168.1.158] [--port 8311]`, then open http://127.0.0.1:8311/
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
- Out of scope: remote access, users, raw SCPI console, calibration, firmware.

## History
Planned 2026-12-02, reviewed by Fable (verdict: build with changes; all changes adopted). The review's
cuts: *SAV/*RCL, triggered changes, display control.

## Latency plan (2026-12-02, draft for review)
Measured on the supply, one client, median of 5 (ms): simple queries (OUTP?, VOLT?, trips, ISUM, TRAC,
SYST:ERR?) 6-9; compound "OUTP? (@1:3);:VOLT:PROT:TRIP? (@1:3);:CURR:PROT:TRIP? (@1:3)" 10, reply
"0,0,0;0,0,0;0,0,0"; MEAS:VOLT? (@1:3) 255; MEAS:CURR? (@1:3) 410-460; MEAS:VOLT? (@1) 115;
OUTP OFF + OUTP? 22; OUTP OFF + *OPC? 16. No FETCh (rejected -113), so every reading is a new measurement.

Today: Sampler.sample() holds the lock for one full state read (~0.9 s: two MEAS + ~15 small queries;
slow settings every 5 s). A write waits for the lock (up to ~0.9 s), runs (~60 ms incl. error drain and
read-back), then App.fresh() takes a whole new sample (~0.9 s) before the HTTP reply. The page polls
/api/state every 1 s. Front-panel changes reach the page in up to ~3 s; clicks take 1-4 s.

Plan:
1. Split the read: a status read every 0.2 s (one compound query: OUTP?, VOLT?, CURR?, both TRIP?,
   ISUM1-3, TRAC?, ~15 ms) and a measurement read about once a second (MEAS:VOLT?, MEAS:CURR?).
2. Take the lock per query, not per sample, so a write waits for at most one MEAS (~0.45 s).
3. Writes reply as soon as their own read-back confirms; the next status read (0.2 s) shows it everywhere.
   Drop App.fresh()'s full sample.
4. Push updates to the page with Server-Sent Events (/api/events) instead of 1 s polling; keep polling as
   a fallback.
5. The page shows the pending action at once ("Turning on…") until the server confirms.
Unchanged: validation, read-back, error check, all-off generation counter and priority, CSV log rows
(one per measurement), history, totals and alert events.
