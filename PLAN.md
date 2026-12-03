# EDU36311A web UI: build plan

Status: reviewed by Fable (verdict: build with changes). The changes below override anything
that conflicts with them. Building in phase order.

## Goal
Easy-to-use local page, clear monospace type (Ioskeley Mono), able to set values and use the rest of
the supply's features. Local PC only (127.0.0.1), Python standard library, no build step.

## Evidence
Confirmed on this unit by query (firmware K-01.03.03): VOLT 0-6.18 / 0-30.9 V; CURR 0.002-5.15 /
0.001-1.03 A; OVP 0.5-6.6 / 1.5-33 V; OCP state, OCP delay 0-3600 s; OUTP:DEL:RISE/FALL; OUTP:TRAC
(OUTP:TRAC:STAT); ISUM<n>:COND; TRIG:SOUR, VOLT:TRIG, CURR:TRIG; DISP; SYST:BEEP:STAT; SYST:COMM:RLST.
Rejected (-113): OUTP:COUP, INST:COUP:TRIG, LIST:VOLT, STEP, VOLT:SLEW, VOLT:SENS, FETC, SENS:DLOG,
SYST:RWL query. Inconclusive (-410): VOLT:PROT:STAT, LIST:DWEL, MEM:STAT:CAT.
Only writes tried so far: OUTP ON/OFF. No setpoint write has been tried.
From the E36300 guide, a sibling series, NOT confirmed for this model:
- ISUM<n>:COND 0 = off/unregulated, 1 = CC, 2 = CV, 3 = hardware failure.
- OUTP:PROT:CLE (@n) clears a trip and can restore the output to its pre-fault state, so it may
  turn the output ON.
- Enabling tracking copies one 30 V output's voltage to the other; the triggering change is instant.
- *SAV/*RCL 0-9; on the base model recall covers V, I, OVP, OCP; recalling an unused slot gives *RST
  values. *SAV overwrites silently.
- Delays apply to off-to-on transitions, including after a protection clear.

## Safety rules (server-enforced)
1. Every write goes through one validated endpoint per feature: finite number, real channel, type
   checks, range from VOLT?/CURR?/VOLT:PROT? MIN/MAX at connect time. No raw SCPI endpoint.
2. Optional per-output cap on voltage and current, stored in `limits.json`, checked on every path
   that sets a value (set, preset, ramp, sequence, tracking, recall). Default: no cap.
3. After each write read back; compare against a tolerance; report mismatch. Never auto-retry a write.
   Error queue: drain before, read after each write, show any error.
4. All-off: one button, always enabled, jumps any running ramp/sequence, never blocked by a cap.
5. Reducing over-voltage limit below the present voltage, or turning an output on, shows the values
   first. Changes to a live output are flagged on the button ("Apply live").
6. Clear trip: turn the output off first, then clear, then read back and confirm it is still off.
7. Tracking: require both 30 V outputs off; show resulting setpoint; enforce caps on both.
8. Ramps/sequences run in the server: bounded length and step rate, one at a time, stop on any
   error, on All-off, and on page request. On stop: hold last value (default) or turn off (option).
9. *RCL only with all outputs off; only offered for slots this tool saved; no silent *SAV overwrite.
10. Existing Host check + JSON content type stay on every endpoint.
11. If the server loses the supply, output state shows "unknown", jobs abort, writes are rejected.

## Phases
1. Core: font; setpoint editing (V, I, OVP, OCP state and delay) with Apply per output; caps;
   all-off; CV/CC badge; clear trip. Number entry accepts 3.3, 3.3V, 500mA; shows range; Enter
   applies, Esc reverts; unsaved edits are never overwritten by the 1 s poll.
2. Live: charts of V and I per output (canvas, last 10 min, no library), CSV logging to
   `logs/` with start/stop, size cap.
3. Multi-output: tracking, turn-on/off delays.
4. Automation: named presets (JSON), ramps, timed sequences.
5. Instrument: display/beeper, save/recall slots, triggered changes if still useful.

## UI
Three output cards in a row (stack when narrow). Large tabular-figure readouts for measured V/I;
smaller editable fields for set values, units outside the field. Status always text + color, not
color alone. All-off fixed top right, red. Advanced groups (delays, tracking, ramps) collapsed.
Ioskeley Mono v2.2.0 (OFL-1.1, https://github.com/ahatem/IoskeleyMono): Regular, Medium, SemiBold,
Bold woff2 in `fonts/` with the license file, served locally; fallback ui-monospace, Consolas.
Keyboard usable, visible focus, 44 px targets, light and dark.

## Testing
Unit tests with a fake SCPI server for parsing, range/cap checks, mismatch, disconnect mid-write,
job abort. Live tests with nothing connected: writes to low values, read back, restore every original
setting (5.05/24/24 V, 3/1/1 A, OVP 6.6/33/33, OCP off) and leave outputs off. First live write uses
the unchanged current value. Protection-trip and clear-trip behavior is tested only if reachable
without external hardware; otherwise marked untested. Browser checks in headless Edge with the fake.

## Out of scope
Remote access, users/passwords, raw SCPI console, calibration commands, firmware.

## Open questions
Per-output caps: user has not given values (default none). *SAV/*RCL writes non-volatile memory:
confirm slot use with the user before any test of it.

## Changes after Fable's review (these take precedence)
1. All-off: bumps a generation counter and sets an urgent flag before taking the lock; every other write
   re-checks the generation under the lock, so nothing queued earlier can write after it. Polls give way
   between queries. It reconnects once and resends if the link is down (the only retried write, as OFF is
   safe to repeat). It zeroes turn-off delays first, confirms with OUTP? AND MEAS:VOLT?, then restores the
   delays. Running jobs are stopped and joined. It works even while other writes are rejected.
2. Delays are capped at 10 s. Clear-trip waits out the rise delay before declaring the output still off.
3. Tracking is polled, and a voltage write to 2 or 3 checks range, cap, OVP and live state of both.
4. Voltage above OVP is refused, and so is OVP below the set voltage. Output-on is refused when the
   present setpoint is above a cap (front panel can change it). UI says caps are software-only.
5. Number entry: strict full-match grammar, unit must fit the field, "M" rejected. A live output needs an
   explicit live flag, checked by the server.
6. Cut: *SAV/*RCL (JSON presets replace it), triggered changes, display control. Keep the beeper toggle.
   Confirmation on every output-on is also cut.
7. Server samples in the background for charts/logs; fonts served from a whitelist; presets are keys in
   one JSON file; POST body bounded at 32 KB; ranges re-read at every connect; unknown ISUM shown raw.
8. A server crash mid-ramp leaves the output at its last value: shown in the UI.
9. Order: 1a write path/caps/all-off/voltage+current; 1b OVP, OCP, CV/CC, clear trip; 2 charts+CSV;
   3 presets, ramps, sequences; 4 delays and tracking last; 5 beeper.
10. Live tests snapshot real settings and restore in `finally`. Output-on tests need the user to confirm
    nothing is connected for that session.
