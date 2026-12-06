"""Local web UI for a Keysight EDU36311A. Standard library only.

Usage: python server.py --ip <supply address> [--port 8311]
"""
import argparse
import json
import math
import os
import signal
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import discover
from runner import Runner, Sampler, Store, ovp_for, parse_steps, preset_changes, preset_of
from supply import Busy, Limits, Refused, Supply, channel

VERSION = "0.1.0"
HERE = Path(__file__).parent
FONTS = {f"/fonts/IoskeleyMono-{w}.woff2" for w in ("Regular", "Medium", "SemiBold", "Bold")}


def since(query):
    try:
        t = float(parse_qs(query).get("since", ["0"])[0])
    except ValueError:
        raise Refused("since must be a number") from None
    if not math.isfinite(t):
        raise Refused("since must be a number")
    return t


class App:
    """Everything the HTTP layer can ask for."""

    def __init__(self, ip, port=5025, home=HERE):
        self.supply = Supply(ip, Limits(home / "limits.json"), port)
        self.sampler = Sampler(self.supply, home / "logs")
        self.presets = Store(home / "presets.json")
        self.sequences = Store(home / "sequences.json")
        self.settings = Store(home / "settings.json")  # page settings, e.g. an acknowledged power-up state
        self.runner = Runner(self.supply)
        self.runner.status = lambda: self.sampler.latest["status"]
        self.closing, self.closed = threading.Lock(), False
        self.off_failed = False  # stopping: a job's "then all off" was not confirmed
        self.panel_before = None  # front panel mode before a pause; Resume restores a lock (RWL)

    def close(self):
        """Stop cleanly: end a job (applying its "then all off"), stop reading, close the log and connection.

        Safe to call more than once and from any thread (Ctrl+C, SIGTERM, console close, Stop server).
        """
        with self.closing:
            if self.closed:
                return
            self.closed = True
            job = self.runner.job  # the last job started: only one still running counts
            running = job is not None and job["thread"].is_alive()
            self.runner.stop()  # ends a job, and applies its "then all off"
            if running and job["end"] == "off":
                try:
                    r = self.supply.all_off()  # again, in case the job thread had not finished it
                    if not r.get("off"):  # sent, but an output still shows voltage or is regulating
                        self.off_failed = True
                        print("ALL OFF NOT CONFIRMED while stopping: output", r.get("still_live"),
                              "still live", flush=True)
                except Exception as e:
                    self.off_failed = True
                    print("ALL OFF NOT CONFIRMED while stopping:", e, flush=True)
            self.sampler.pause()  # no more queries, and no reconnecting
            self.sampler.stop_log()
            self.supply.close()

    def state(self):
        return {**self.sampler.view(), "version": VERSION, "pon_ok": self.settings.data.get("pon_ok"),
                "presets": self.presets.data,
                "sequences": self.sequences.data, "job": self.runner.info}

    def fresh(self, result):
        """Attach the newest state: the write already published a reading taken inside its own lock hold."""
        try:
            return {**result, "state": self.state()}
        except OSError:
            return result

    def watch(self, r):
        """Pause or resume reading the supply. Pausing first returns its keys to the front panel."""
        on = r.get("on")
        if on is True:
            before, self.panel_before = self.panel_before, None
            result = self.sampler.resume()
            if before == "RWL":  # every key was locked before; REM and LOC are left as they are
                try:
                    result.update(self.supply.set_panel("RWL"))
                except (Refused, OSError, ValueError) as e:  # ValueError: a garbled reply
                    result["warning"] = f"Watching again, but the front panel was not locked again: {e}"
            return self.fresh(result)
        if on is not False:
            raise Refused("on must be true or false")
        if self.runner.info["running"]:
            raise Refused("Stop the ramp or sequence first: it needs readings from the supply")
        if self.sampler.paused_at is None:
            self.panel_before = self.supply._locked(lambda: self.supply._query("SYST:COMM:RLST?"))
        self.supply.set_panel("LOC")
        return self.fresh(self.sampler.pause())

    def apply_preset(self, r):
        return self.supply.apply(preset_changes(self.presets.get(r.get("name"))), r.get("live", False))

    def ack_power_on(self, r):
        """Remember that the owner checked this power-up state (it comes back if the setting changes)."""
        pon = r.get("pon")
        if pon != self.supply.pon or pon in (None, "RST"):
            raise Refused("The power-up setting has changed; check it again")
        return self.settings.save("pon_ok", pon, True)

    def save_sequence(self, r):
        parse_steps(r.get("steps"))
        if r.get("end") not in ("hold", "off"):
            raise Refused("end must be hold or off")
        return self.sequences.save(r.get("name"), {"steps": r["steps"], "end": r["end"]}, r.get("overwrite"))

    def set_limits(self, r):
        """Save a cap; optionally back the voltage cap with the supply's own OVP.

        A cap below the output's present setting is allowed (it restricts later changes) but reported in
        "above", so the page can say so. The supply is not changed.
        """
        ch = channel(r.get("ch"))
        data = self.supply.limits.set(ch, r.get("v"), r.get("i"))
        cap = data[str(ch)]
        now = None
        try:
            now = self.supply._locked(self.supply._read_status)["channels"][ch - 1]
            above = [{"ch": ch, "k": k, "set": now[f"set_{k}"], "cap": cap[k]} for k in ("v", "i")
                     if cap[k] is not None and now[f"set_{k}"] > cap[k] + 1e-9]
        except (OSError, ValueError):  # no answer, or a garbled one: the limit is saved all the same
            above = None  # unknown; the card shows it once the supply answers
        result = {"limits": data, "above": above}
        if r.get("ovp") is True and r.get("v") is not None:
            if self.supply.ranges is None:
                raise Refused("Limit saved, but the supply has not been read yet; OVP not set")
            lo, hi = (self.supply.ranges["ovp"][k][ch - 1] for k in (0, 1))
            ovp = ovp_for(data[str(ch)]["v"], lo, hi)
            if now is not None and ovp < now["set_v"] - 1e-9:
                # The supply refuses an over-voltage limit below the voltage setting. Not an error:
                # the limit is saved, and the page asks for the setting to be lowered first.
                result["ovp_skipped"] = (f"The over-voltage limit wasn't changed, as {ovp:g} V would be below "
                                         f"the present {now['set_v']:g} V setting")
                return result
            try:
                self.supply.apply({ch: {"ovp": ovp}}, r.get("live", False))
            except Refused as e:
                raise Refused(f"Limit saved, but over-voltage limit not set: {e}")
        return result

    def post(self, path, r):
        s, p = self.supply, path.removeprefix("/api/")
        if p == "alloff":
            return self.fresh(s.all_off())
        # The page sends the all-off generation it last saw. A request it made before an ALL OFF
        # (even by milliseconds) must not run after it.
        gen = r.get("gen")
        if gen is not None:
            if type(gen) is not int or gen != s.gen:
                raise Refused("ALL OFF was pressed after this was sent, so it was not carried out")
            s.expected.gen = gen
        try:
            return self._post(s, p, r)
        finally:
            s.expected.gen = None

    def _post(self, s, p, r):
        if p == "job/start":
            if self.sampler.paused_at is not None:
                raise Refused("Resume watching the supply first")
            return self.runner.start(r)
        if p == "job/stop":
            return self.fresh(self.runner.stop())
        calls = {
            "set": lambda: s.apply({channel(r.get("ch")): r.get("values")}, r.get("live", False)),
            "output": lambda: s.set_output(r.get("ch"), r.get("on")),
            "clear": lambda: s.clear_trip(r.get("ch")),
            "track": lambda: s.set_track(r.get("on")),
            "beep": lambda: s.set_beep(r.get("on")),
            "limits": lambda: self.set_limits(r),
            "panel": lambda: s.set_panel(r.get("mode")),
            "watch": lambda: self.watch(r),
            "pon": s.set_power_on_reset,
            "pon/ok": lambda: self.ack_power_on(r),
            "stats/reset": self.sampler.reset_stats,
            "preset/save": lambda: self.presets.save(r.get("name"), preset_of(self.sampler.view()), r.get("overwrite")),
            "sequence/save": lambda: self.save_sequence(r),
            "sequence/delete": lambda: self.sequences.delete(r.get("name")),
            "preset/delete": lambda: self.presets.delete(r.get("name")),
            "preset/apply": lambda: self.apply_preset(r),
            "log": lambda: self.sampler.start_log() if r.get("on") is True else self.sampler.stop_log(),
        }
        if p not in calls:
            return None
        return self.fresh(calls[p]())


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, body, ctype="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _local(self):
        """Asked for on this computer: 127.0.0.1 or localhost with this port (a proxy's $host never
        carries a port), a local or no Origin, and no sign of a proxy in between."""
        port = self.server.server_port
        if any(self.headers.get(h) for h in ("X-Forwarded-For", "X-Real-IP", "Forwarded", "Via")):
            return False  # a proxy that didn't pass the real Host must not make remote requests local
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}") \
            and self.headers.get("Origin") in (None, f"http://127.0.0.1:{port}", f"http://localhost:{port}")

    def _allowed(self, name):
        """A name from --allow-host (a reverse proxy's), with or without a port."""
        host, _, port = (name or "").lower().partition(":")
        return host in getattr(self.server, "allow_hosts", ()) and (not port or port.isdigit())

    def _host_ok(self):
        # Blocks DNS rebinding: other sites must not reach the supply.
        port = self.server.server_port
        host = self.headers.get("Host")
        if host in (f"127.0.0.1:{port}", f"localhost:{port}") or self._allowed(host):
            return True
        self._send(403, {"error": "forbidden host"})
        return False

    def _origin_ok(self):
        """A browser's POST must come from this page: locally, or over HTTPS through an allowed name."""
        origin, port = self.headers.get("Origin"), self.server.server_port
        if origin is None or origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
            return True
        scheme, _, rest = origin.partition("://")
        if scheme == "https" and self._allowed(rest):
            return True
        self._send(403, {"error": "forbidden origin"})
        return False

    def _answer(self, fn):
        try:
            self._send(200, fn())
        except Refused as e:
            self._send(409, {"error": str(e)})
        except Busy:
            self._send(503, {"error": "busy"})
        except (OSError, ValueError) as e:
            self._send(502, {"error": f"Supply not responding, result unknown: {e}"})
        except Exception as e:  # a bug or a strange request: answer instead of dropping the connection
            self._send(500, {"error": f"Server error: {type(e).__name__}: {e}"})

    def do_GET(self):
        if not self._host_ok():
            return
        url = urlsplit(self.path)
        app = self.server.app
        if url.path == "/":
            self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif url.path in FONTS:
            self._send(200, (HERE / url.path[1:]).read_bytes(), "font/woff2")
        elif url.path == "/api/state":
            self._answer(app.state)
        elif url.path == "/api/history":
            self._answer(lambda: app.sampler.since(since(url.query)))
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._host_ok() or not self._origin_ok():
            return
        # A JSON content type forces a CORS preflight, which this server never
        # grants, so other websites cannot control the supply.
        if self.headers.get("Content-Type") != "application/json":
            return self._send(415, {"error": "JSON required"})
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 32768:
                raise ValueError
            req = json.loads(self.rfile.read(length))
            if type(req) is not dict:
                raise ValueError
        except (ValueError, RecursionError):
            return self._send(400, {"error": "bad request"})

        if self.path == "/api/shutdown":
            # Only from the bench computer itself: behind a proxy, a remote user could stop a server
            # that nobody can start again.
            if not self._local():
                return self._send(403, {"error": "Stop the server from the computer it runs on"})
            self._send(200, {"stopping": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return

        def run():
            result = self.server.app.post(self.path, req)
            if result is None:
                raise Refused("unknown request")
            return result
        self._answer(run)

    def log_message(self, fmt, *args):
        if "/api/state" not in getattr(self, "requestline", "") and "/api/history" not in self.requestline:
            super().log_message(fmt, *args)


def open_page(url):
    """Open the page in the default browser, without holding up the server; failing is fine."""
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return  # no screen (an SSH session on a bench computer): webbrowser would start lynx or w3m here

    def go():
        try:
            if not webbrowser.open(url):
                print(f"No browser found: open {url}", flush=True)
        except Exception as e:
            print(f"Could not open a browser ({e}): open {url}", flush=True)
    threading.Thread(target=go, daemon=True).start()


def main(argv=None):
    ap = argparse.ArgumentParser(description=f"Local web UI for a Keysight EDU36311A (v{VERSION})")
    ap.add_argument("--ip", default=os.environ.get("EDU36311A_IP"),
                    help="the supply's IP address (or set EDU36311A_IP); without it, the local network is searched")
    ap.add_argument("--serial", default=os.environ.get("EDU36311A_SERIAL"),
                    help="only use the supply with this serial number (or set EDU36311A_SERIAL)")
    ap.add_argument("--port", type=int, default=8311, help="local port for the page (default 8311)")
    ap.add_argument("--allow-host", action="append", default=[], metavar="NAME",
                    help="also accept this host name, from a reverse proxy on this computer (repeatable); "
                         "the server still listens on 127.0.0.1 only. See README: Running on a bench computer")
    ap.add_argument("--no-browser", action="store_true",
                    help="don't open the page in the browser (for a service, or a computer with no screen)")
    ap.add_argument("--version", action="version", version=VERSION)
    args = ap.parse_args(argv)
    if not args.ip:
        print("Looking for an EDU36311A on the local network…", flush=True)
        found = discover.find(args.serial)
        if not found:
            ap.error("no EDU36311A answered on this subnet" + (f" with serial {args.serial}" if args.serial else "")
                     + ". Give its address with --ip (on the supply: Utilities > I/O Configuration > LAN Settings).")
        if len(found) > 1:
            print("\n".join(f"  {ip}  {idn}" for ip, idn in found))
            ap.error("several EDU36311A supplies answered; choose one with --serial or --ip")
        args.ip = found[0][0]
        print(f"Found {found[0][1]} at {args.ip}", flush=True)
    names = [n.strip().lower() for n in args.allow_host]
    for n in names:
        if not n or any(c in n for c in "/:@ ") or n in ("127.0.0.1", "localhost"):
            ap.error(f"--allow-host takes a bare host name such as bench.lan, not {n!r}")
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.allow_hosts = frozenset(names)
    server.app = App(args.ip)
    server.app.supply.serial = args.serial
    server.app.supply.finder = lambda serial: next(((ip, discover.SCPI_PORT) for ip, _ in discover.find(serial)), None)
    server.app.sampler.start()
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"EDU36311A UI v{VERSION}: {url} for the supply at {args.ip}"
          "  (Ctrl+C, or Stop server on the page, to stop)", flush=True)
    if names:
        print("Also accepting, through a reverse proxy: " + ", ".join(f"https://{n}/" for n in names), flush=True)
    if not args.no_browser:
        open_page(url)  # already listening, so the page loads even before serving starts
    return run(server)


def on_console_close(fn):
    """Windows: run fn when the console window is closed, or at log-off or shutdown.

    Windows ends the process about 5 s after this handler is called, so fn must be quick.
    """
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes
    handler_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

    def handler(event):
        if event in (2, 5, 6):  # CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT
            fn()
            return True
        return False  # Ctrl+C and Ctrl+Break go to the signal handlers
    on_console_close.handler = handler_type(handler)  # must outlive this call
    ctypes.windll.kernel32.SetConsoleCtrlHandler(on_console_close.handler, True)


def run(server, ready=lambda: None):
    """Serve until Ctrl+C, SIGTERM, Ctrl+Break, the console closing or Stop server, then close cleanly.

    ready() is called once the handlers are in place: a signal before then would end the process
    without closing it cleanly. Returns the exit status: 1 if a job's "then all off" was not
    confirmed, so a service manager or script sees it."""
    def stop(*_):
        threading.Thread(target=server.shutdown, daemon=True).start()  # not from the serving thread
    signal.signal(signal.SIGTERM, stop)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, stop)
    if hasattr(signal, "SIGHUP"):  # the terminal closed (Linux, macOS)
        signal.signal(signal.SIGHUP, stop)
    on_console_close(server.app.close)
    ready()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.app.close()
        print("Server stopped." if not server.app.off_failed
              else "Server stopped, but ALL OFF was not confirmed: check the outputs.", flush=True)
    return 1 if server.app.off_failed else 0


if __name__ == "__main__":
    sys.exit(main())
