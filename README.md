# EDU36311A web UI

A web page for the **Keysight EDU36311A** triple-output bench power supply, run from your own PC.
It shows what the supply is doing as it happens and lets you set values and switch outputs, with
safety checks on every change.

![The page with outputs 1 and 2 on](docs/screenshot.png)

It talks to the supply over your network (SCPI on port 5025) and uses only Python's standard
library: nothing to install besides Python.

> Not made by, endorsed by or affiliated with Keysight Technologies. "Keysight" and "EDU36311A" are
> Keysight's names for their products. This software controls a power source: read
> [Safety](#safety) before connecting anything you care about.

## What it does

- **Outputs:** voltage, current limit, over-voltage limit, over-current protection and its delay,
  turn-on and turn-off delays. Type `3.3`, `3.3V` or `500mA`; every value is read back from the supply.
- **On/off, ALL OFF:** status follows the supply within about 0.2 s, including changes made at the
  front panel: on, off, CV/CC, "turning off" (during a turn-off delay) and tripped.
- **Protection:** clear a trip (the output stays off), optional per-output voltage and current limits
  that this page enforces, and a button to set the supply's own over-voltage limit just above yours.
- **Measurements:** volts, amps and watts; charge and energy; voltage and current ranges while on;
  charts of the last 30 minutes with a table view; CSV logging.
- **Alerts:** banner, sound and optional desktop notification for a protection trip, a hardware
  fault, or an output that stays at its current limit for a second. Errors in the supply's own error
  queue are listed too, and so is every output turning on or off, whoever switched it (this page, the
  front panel or a sequence), without a banner or sound.
- **Automation:** presets, ramps (voltage or current over time) and timed sequences, saved by name.
- **Supply settings:** tracking (outputs 2 and 3 follow each other), beeper, front panel mode (local,
  remote, or every key locked), and a one-time check if the supply is set to power up in a saved
  state, since one with an output on would switch it on by itself.

## Requirements

- Python 3.12 or later, no other packages. The unit tests run on 3.12, 3.13 and 3.14 on Ubuntu and
  Windows (GitHub Actions), and on 3.15 on Windows 11. The browser test and testing with a real
  supply were on Windows 11 with Edge only.
- A recent Edge or Chrome. Firefox has not been tested.
- The supply on your network. Tested with firmware K-01.03.03-01.00-01.03-01.01.

## Start

```
git clone https://github.com/stevenpickles/keysight-edu36311a.git
cd keysight-edu36311a
python server.py
```

The page opens in your browser when the server starts (after finding the supply, if it searched):
**http://127.0.0.1:8311/** (`--port` changes the port). `--no-browser` leaves the browser
alone, for a service or a computer with no screen.

With no address given, the server looks for the supply on your local network. It sends one broadcast
asking which devices run the VXI-11 instrument service (the method Keysight's own tools use; no mDNS),
then asks each one to identify itself and keeps the EDU36311A. To list what it finds without starting
the page, run `python discover.py`.

- **Several supplies:** choose one with `--serial CN12345678` (or `EDU36311A_SERIAL`).
- **Not found** (a supply behind a router, or a firewall blocking the replies): give its address with
  `--ip 192.168.1.50` (or `EDU36311A_IP`). It is on the supply under
  **Utilities > I/O Configuration > LAN Settings**.

The server remembers the serial number of the supply it first connects to and never talks to a
different one at that address. If the supply stops answering at its address, for example after a new
DHCP lease, the server searches for that serial again (at most every 30 s) and reconnects.

Stop it with **Stop server** at the bottom of the page (only on the computer running it), or with
Ctrl+C. If an output is on, the page offers to turn everything off first. The server also stops
cleanly when it gets SIGTERM (a service manager), when its terminal is closed, or, on Windows, when
its console window is closed: a ramp or sequence set to end with all outputs off does so, and the
CSV log is closed. Outputs that are on otherwise stay on; the supply has no watchdog. If that
final ALL OFF isn't confirmed, the server says so and exits with status 1 (except when the
Windows console window is closed: Windows ends the process itself).

Your limits, presets and sequences are saved next to `server.py` in `limits.json`, `presets.json`
and `sequences.json`, and CSV logs in `logs/`.

## Running on a bench computer

A small computer next to the supply, such as a Raspberry Pi, can run the server for people elsewhere
on the network. The server still listens on 127.0.0.1 only. nginx on the same computer is the only
thing other computers reach: it provides HTTPS and passes requests to the server.

> **Anyone who can reach the page controls the supply.** There is no sign-in. A remote user can switch
> an output on while someone is working on the circuit, lock every front-panel key,
> or pause watching. Keep it to a trusted network. If you need more, add nginx basic auth or client
> certificates.

Start the server with the name people will use, and without a browser:

```
python server.py --no-browser --allow-host bench.lan
```

`--allow-host` can be repeated. Requests for any other name are refused (this blocks DNS
rebinding), and a change from the page must come from `https://` plus one of those names.

An nginx server block (certificate paths are examples):

```nginx
server {
    listen 443 ssl;
    server_name bench.lan;
    ssl_certificate     /etc/ssl/bench.lan.crt;
    ssl_certificate_key /etc/ssl/bench.lan.key;

    location / {
        proxy_pass http://127.0.0.1:8311;
        proxy_set_header Host $host;   # the real name: never rewrite it to 127.0.0.1
        proxy_set_header X-Forwarded-For $remote_addr;   # marks requests as coming through the proxy
        proxy_read_timeout 60s;        # nginx's default; ALL OFF can wait out a 10 s turn-off delay
    }
}
```

Use `$host`, not `$http_host`, and don't set Host to 127.0.0.1: the server tells local and remote
requests apart by it. **Stop server** works only on the bench computer itself.

A systemd service so it starts with the computer (`/etc/systemd/system/edu36311a.service`):

```ini
[Unit]
Description=EDU36311A web UI
After=network-online.target
Wants=network-online.target

[Service]
User=bench
WorkingDirectory=/home/bench/keysight-edu36311a
# Give the supply's address (--ip) or serial number (--serial): searching fails while it is off.
ExecStart=/usr/bin/python3 server.py --no-browser --allow-host bench.lan --ip 192.168.1.50
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Then `sudo systemctl enable --now edu36311a`. `systemctl stop` sends SIGTERM, which stops the server
cleanly. With `Restart=on-failure`, a stop whose final ALL OFF wasn't confirmed (status 1) starts
the server again after 10 s. Everyone sees the same page: outputs turned on or off by anyone
appear in the alerts list.

## Safety

The page checks every change before sending it, then reads it back:

- Values must be in the supply's own range, under your limits, and a voltage can't be set above the
  over-voltage limit.
- Turning an output on, and changing one that is on, take a one-second press and hold: the button
  fills while you hold it and acts only when full (Enter or Space work too). The page shows what will
  change. Turning off is a single click.
- **ALL OFF** goes ahead of everything else. It sends OFF before anything else, even on a fresh
  connection, then checks the outputs really dropped. Anything sent before ALL OFF, by you or a
  running ramp or sequence, can no longer take effect after it.
- If the supply stops answering, the page says so, dims its readings and disables its buttons.
- Only this PC can open the page, unless you set up a reverse proxy for other computers (see
  [Running on a bench computer](#running-on-a-bench-computer)). Other websites can't control it or
  embed it.

Know these limits:

- **Your limits are enforced only by this page.** The front panel and other programs ignore them.
  The supply's over-voltage limit is the one protection it enforces itself. A limit saved below an
  output's present setting doesn't change the output: the page says so, puts the limit in the field
  for you to apply, and the card shows a warning until the setting is lowered. If the over-voltage
  limit to go with it would also be below the setting, the supply would refuse it: it is left as it
  was until you lower the voltage and save the limit again.
- **If this PC or the server stops during a ramp or sequence, outputs stay at their last values.**
  The supply has no watchdog this software can use.
- **A trip stops a ramp or sequence.** If any output trips while one runs, it stops (and turns
  everything off if it was set to), so later steps don't drive a circuit that has just failed.
- **Alerts appear only while the page is open** in a browser tab.
- **Using the supply's keypad:** while this page reads the supply, its keys are off (remote mode), and
  even in local mode each reading interrupts typing a value. Click **Pause for front panel** first:
  the keys work and the page stops reading (no alerts, charts or log) until you click Resume watching.
  If every key was locked before, Resume locks them again (stopping the server while paused leaves
  them unlocked). While paused, the page reminds you every 5 minutes; it never resumes by itself,
  which would interrupt typing.
- **Turn-off delays:** with one set, the supply reports an output as off at once but keeps it powered
  until the delay ends. The page shows "Turning off" until then. ALL OFF holds such an output at
  0 V and restores its voltage setting afterwards.
- **Power-up state:** if the supply is set to restore a saved state at power-up, an output that is on
  in that state comes on when the supply is switched on, with or without this page. The page can't see
  inside saved states, so it asks once: confirm that the state has its outputs off (the warning then
  stays away unless the setting changes), or switch the supply to its reset state at power-up.

## Limitations

This is a convenient way to watch a supply over the network, not an oscilloscope or data logger.

- **About one reading every 1.2 s while an output is on.** Outputs that are off are measured every
  4 s. The supply takes about 0.25 s to measure voltage and 0.45 s to measure current, so this is
  close to the most it can do.
- **Voltage and current are read 0.3 to 0.5 s apart,** so watts are approximate on a changing load.
  A pair interrupted by a change from this page or by an output switching is dropped. A change made
  elsewhere, such as at the load, can leave one mismatched pair: in testing, 3.301 V with 0.526 A as
  a load stepped past a 0.5 A limit.
- **Switch-on surges and pulses shorter than about a second are missed or averaged.** Use an
  oscilloscope or current probe for those.
- **Charts show up to 30 minutes.** The server keeps the last 1800 readings in memory. Charts,
  alerts and the energy and range totals start over when the server restarts.
- **Energy is added up from consecutive readings.** Gaps longer than 5 s, such as a pause for the
  front panel, are left out.
- **CSV log:** about 145 bytes a row, about 0.45 MB an hour. A log stops at 50 MB, about four and a
  half days. Times are local, with no time zone. Values for an output that is off can be up to 4 s
  older than the rest of the row. Columns: `time`, then `on`, `set_v`, `set_i`, `v` and `i` for each
  output, then `mode1` to `mode3` at the end: `CV`, `CC`, `off`, `tripped-ovp`, `tripped-ocp`,
  `fault`, `unregulated` (on, but not yet regulating, as during a turn-on delay) or `mode<number>` for
  anything else the supply reports. The supply reports a tripped output as on, so `on` reads 1
  with a `tripped-…` mode.
- **One program at a time.** Another program, or a second copy of the server, talking to the supply
  interrupts replies, and the page shows "not responding" for a moment.

## How it works

`server.py` serves the page on 127.0.0.1 and talks to the supply. `supply.py` holds the connection
and every safety check, `runner.py` reads the supply continuously and runs ramps and sequences, and
`index.html` is the page. `PLAN.md` is the design log, including the supply's quirks found by
testing.

## Development

```
python -m unittest            # tests against a simulated supply
node tests/ui_test.mjs        # browser test; finds Edge or Chrome, or set BROWSER
python tests/fake_app.py      # the page against the simulated supply, on http://127.0.0.1:8399/
```

Branches, pull requests and releases are described in [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT, see [LICENSE](LICENSE). The bundled Ioskeley Mono font is under the SIL Open Font License 1.1,
see [fonts/LICENSE.txt](fonts/LICENSE.txt).
