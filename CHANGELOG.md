# Changelog

## 0.2.0 (unreleased)

- A ramp or sequence stops when any output trips (over-voltage, over-current or a hardware fault),
  within about 0.2 s, even during a step's wait, and honours its "then all off". Its status names
  the output and the protection. A job can't start while an output is tripped.
- Stop server, at the bottom of the page: asks first, and offers ALL OFF when an output is on. Only
  on the computer running the server. Ctrl+C, SIGTERM, Ctrl+Break, closing the terminal (SIGHUP)
  and closing the console window on Windows now all stop it the same clean way: a job's "then all
  off" runs, the log and the connection are closed.
- Fixed: Pause for front panel could wait for ever on Python 3.12, whose locks aren't fair.
- The alerts list shows "Output N turned on" and "Output N turned off" whenever an output changes,
  from the page, the front panel or a job. A turn-off with a delay is listed when the output actually
  stops. No banner or sound.
- CSV log: `mode1` to `mode3` columns, at the end of each row so existing scripts keep working: CV,
  CC, off, tripped-ovp, tripped-ocp, fault, unregulated (on but not yet regulating) or mode<number>.
- Saving a limit below an output's present setting says so and puts the limit in the field to apply;
  the card warns until the setting is lowered. The supply isn't changed automatically.
- Resume watching locks the front panel again if every key was locked before the pause. While paused
  a reminder (banner and beep) every 5 minutes.
- The page opens in the default browser when the server starts; `--no-browser` turns that off. Not on
  Linux without a display.
- Access from other computers through a reverse proxy: `--allow-host NAME` accepts that host name,
  and changes must come from `https://NAME`. The README has an nginx and systemd example. The
  server still listens on 127.0.0.1 only, and Stop server stays local.
- The server exits with status 1 if a job's "then all off" isn't confirmed while stopping.
- Fixed: stopping the server switched every output off if the last ramp or sequence had "then all
  off", even one that had finished long before. Only a job still running does that now.
- Fixed: during a ramp the charts, the CSV log and the charge, energy and range totals got no
  readings at all: every reading overlapped one of the ramp's steps and was dropped. (Since 0.1.0.)

## 0.1.0 (2026-12-03)

First release.

- Finds the supply on the local network (VXI-11 broadcast and *IDN?), or use --ip; --serial picks one
  of several. Never talks to a different supply at a known address; finds its own again if the address
  changes.

- Read and set voltage, current limit, over-voltage limit, over-current protection and its delay, and
  turn-on/turn-off delays for all three outputs. Every value is read back from the supply.
- Turn outputs on and off; ALL OFF, which goes ahead of everything else, also works on a fresh
  connection, and holds at 0 V any output that is counting down its own turn-off delay.
- Status that follows the supply within about 0.2 s: on/off, CV/CC, "turning off", trips.
- Clear protection trips (the output stays off).
- Press and hold (1 s, with fill) to turn an output on or change a live one. Turning off and ALL OFF act
  as soon as the button is pressed down.
- A live output stands out: bright border and header in its own colour, a glow and a solid ON badge.
- Readings to the thousandth (mV, mA), as on the supply's screen; ranges shown while a field is edited;
  statistics, protection settings and limits folded into each output's Details section.
- Watts, charge, energy and voltage/current ranges while on; charts of the last 30 minutes; CSV logging.
- Alerts for trips, hardware faults and sustained current limiting (banner, sound, desktop
  notification); errors from the supply's own error queue listed.
- Presets, ramps and timed sequences (saved by name).
- Tracking, beeper, front panel mode (local, remote, fully locked).
- Pause for front panel: returns the keys to the front panel and stops reading the supply, since each
  reading interrupts typing a value on its keypad. ALL OFF still works while paused.
- Per-output voltage and current limits, optionally backed by the supply's over-voltage limit.
- One-time check when the supply is set to power up in a saved state: acknowledge it, or switch to
  the reset state.
- Colours taken from the supply's own screen; Ioskeley Mono type.
