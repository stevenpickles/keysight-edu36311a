"""Background sampling, CSV logging, presets and ramp/sequence jobs."""
import csv
import json
import math
import threading
import time
from collections import deque
from datetime import datetime

from supply import Refused, SETTINGS, channel, clean, number, write_json

LOG_CAP = 50_000_000
PRESET_KEYS = ("v", "i", "ovp", "ocp_on", "ocp_delay")


def ovp_for(cap, lo, hi):
    """An over-voltage limit just above a voltage cap, inside the supply's range."""
    return min(hi, max(lo, math.ceil(round((cap + max(0.2, cap * 0.05)) * 100, 6)) / 100))


def live_on(c):
    """On and not tripped: the supply still reports a tripped output as on."""
    return c["on"] and not (c["ovp_trip"] or c["ocp_trip"])


def energized(c):
    """Delivering power: on, or still regulating during a turn-off delay (OUTP? already reads off)."""
    return (c["on"] or c["mode"] in (1, 2)) and not (c["ovp_trip"] or c["ocp_trip"])


def mode_name(c):
    """What an output is doing, for the CSV log."""
    if c["ovp_trip"]:
        return "tripped-ovp"
    if c["ocp_trip"]:
        return "tripped-ocp"
    if c["mode"] in (1, 2, 3):
        return {1: "CC", 2: "CV", 3: "fault"}[c["mode"]]
    if c["mode"] == 0:  # on but not regulating: waiting out a turn-on delay
        return "unregulated" if c["on"] else "off"
    return f"mode{c['mode']}"  # anything else the supply reports, as a number


def new_stats():
    return [{"ah": 0.0, "wh": 0.0, "v": None, "i": None, "w": None} for _ in range(3)]


class Sampler(threading.Thread):
    """Reads the supply continuously and publishes the newest readings.

    Status (on/off, set values, trips, CV/CC, tracking) is read every ~0.2 s and after every write;
    voltage and current take ~0.7 s to measure, so they arrive about once a second. Each reading is
    numbered under the supply's lock, so an older one never replaces a newer one.
    """

    MAX_AGE = {"status": 3, "slow": 10, "v": 10, "i": 10}  # seconds before the page shows "not responding"
    ALL_EVERY = 4  # seconds between measuring outputs that are off (their residual voltage)

    def __init__(self, supply, log_dir, period=1.0, status_every=0.2):
        super().__init__(daemon=True)
        self.supply, self.log_dir, self.period, self.status_every = supply, log_dir, period, status_every
        self.lock = threading.Lock()       # one cycle at a time
        self.pub = threading.Lock()        # guards the published readings
        self.latest = {"status": None, "slow": None, "v": None, "i": None}
        self.error = "no reading yet"
        self.boot = int(time.time() * 1000)  # lets the page notice a server restart
        self.history = deque(maxlen=1800)
        self.log_lock = threading.Lock()
        self.log_file = self.log_path = None
        self.log_error = ""
        self.stats, self.stats_since = new_stats(), time.time()
        self.events, self.event_id, self.event_last = deque(maxlen=200), 0, {}
        self.prev_pair = None  # previous valid measurement: (time, state)
        self.all_at = 0.0      # when every output was last measured
        self.watch_until = {}  # output -> time: keep measuring it after it turns off
        self.on_since, self.cc_since, self.cc_told = {}, {}, set()
        self.paused_at = None  # when watching was paused (each query interrupts keypad entry on the supply)
        self.pausing = False   # a pause is waiting for the cycle in progress to end
        supply.on_snapshot = self.publish_write

    def run(self):
        while True:
            if self.paused_at is not None or self.pausing:
                time.sleep(0.05)
                continue
            try:
                self.cycle()
            except (OSError, ValueError):
                time.sleep(0.5)
            except Exception as e:  # keep sampling whatever happens
                print("sampler:", e, flush=True)
                time.sleep(0.5)

    def step(self, which, chans=(1, 2, 3)):
        try:
            snap = self.supply.read(which, chans)
        except (OSError, ValueError) as e:
            if not self.error:
                print(f"{datetime.now():%H:%M:%S} supply not responding: {e}", flush=True)
            self.error = f"Supply not responding: {e}"
            raise
        if self.error and self.error != "no reading yet":
            print(f"{datetime.now():%H:%M:%S} supply responding again", flush=True)
        self.error = ""
        self.publish(which, snap)
        return snap

    def cycle(self):
        with self.lock:
            if self.paused_at is not None:
                return
            start = time.monotonic()
            if self.latest["slow"] is None or time.time() - self.latest["slow"]["t"] > 1:
                self.step("slow")
                self.supply.read("errors")
            for e in self.supply.take_foreign():
                self._event(time.time(), 0, "supply", f"The supply reported an error: {e}")
            before = self.step("status")
            # Measuring loads the supply, so measure only outputs that are on, and all of them now and then.
            now = time.monotonic()
            # Also outputs still regulating after "off" (a turn-off delay), and ones just switched off.
            chans = [c["ch"] for c in before["channels"]
                     if c["on"] or c["mode"] in (1, 2) or self.watch_until.get(c["ch"], 0) > now]
            if time.monotonic() - self.all_at > self.ALL_EVERY or self.latest["v"] is None:
                chans, self.all_at = [1, 2, 3], time.monotonic()
            if chans:
                v = self.step("v", chans)
                self.step("status")
                i = self.step("i", chans)
                self._pair(before, v, i, self.step("status"))
            while time.monotonic() - start < self.period and not self.pausing:
                time.sleep(self.status_every)
                self.step("status")

    def publish(self, kind, snap):
        with self.pub:
            cur = self.latest[kind]
            if cur is not None and snap["seq"] <= cur["seq"]:
                return  # a newer reading is already published
            if kind in ("v", "i"):  # merge a partial measurement into the last full one
                values = list(cur["values"]) if cur else [0.0, 0.0, 0.0]
                for c, x in zip(snap["chans"], snap["values"]):
                    values[c - 1] = x
                snap = {**snap, "values": values}
            self.latest[kind] = snap
            if kind == "status" and cur is not None:
                self._events(cur, snap)

    def publish_write(self, status, slow, volts=None):
        """Readings taken inside a write's lock hold (called by Supply)."""
        self.publish("status", status)
        if slow is not None:
            self.publish("slow", slow)
        if volts is not None:
            self.publish("v", volts)

    def _event(self, t, ch, kind, text, limit=True):
        # CC/CV can flap; one event per output and kind every 5 s. Trips and supply errors always count.
        # Unlimited events (on/off) neither wait for nor reset the limit, so "back in CV" isn't hidden.
        if limit and kind not in ("trip", "supply"):
            if t - self.event_last.get((ch, kind), 0) < 5:
                return
            self.event_last[(ch, kind)] = t
        self.event_id += 1
        self.events.append({"id": self.event_id, "t": round(t, 2), "ch": ch, "kind": kind, "text": text})

    CC_HOLD = 1.0  # seconds in CC (and since switching on) before it counts as an alert

    def _events(self, prev, now):
        t = now["t"]
        for p, c in zip(prev["channels"], now["channels"]):
            ch = c["ch"]
            for k, name in (("ovp_trip", "over-voltage"), ("ocp_trip", "over-current")):
                if c[k] and not p[k]:
                    self._event(t, ch, "trip", f"Output {ch} tripped: {name} protection")
            # Turned on or off, by anyone: this page, another viewer, the front panel or a job. Not for a
            # trip or a hardware fault, which have their own events, nor for clearing one. Every change
            # counts (a quick on-off-on must not leave the list showing the wrong state); a job only adds
            # entries for the steps that switch an output.
            calm = not any(x[k] for x in (p, c) for k in ("ovp_trip", "ocp_trip")) and 3 not in (p["mode"], c["mode"])
            if calm and energized(c) != energized(p):
                self._event(t, ch, "info", f"Output {ch} turned {'on' if energized(c) else 'off'}", limit=False)
            live, was = live_on(c), live_on(p)
            if was and not live:
                self.watch_until[ch] = time.monotonic() + 5  # measure it while it discharges
            if live and not was:
                self.on_since[ch] = t
            # Charging the output capacitors puts an output briefly in CC when it switches on,
            # so CC counts only once it has lasted a second, a second or more after switching on.
            if live and c["mode"] == 1:
                self.cc_since.setdefault(ch, t)
                if ch not in self.cc_told and t - self.cc_since[ch] >= self.CC_HOLD \
                        and t - self.on_since.get(ch, 0) >= self.CC_HOLD:
                    self.cc_told.add(ch)
                    self._event(t, ch, "cc", f"Output {ch} is at its current limit (CC)")
            else:
                self.cc_since.pop(ch, None)
                if ch in self.cc_told:
                    self.cc_told.discard(ch)
                    if live and c["mode"] == 2:
                        self._event(t, ch, "info", f"Output {ch} is back in CV")
            if c["mode"] == 3 and p["mode"] != 3:
                self._event(t, c["ch"], "trip", f"Output {c['ch']} reports a hardware fault")

    def _pair(self, before, v, i, after):
        """History, log and totals from one voltage+current pair, if nothing changed during it."""
        if before["writes"] != after["writes"] or \
                [c["on"] for c in before["channels"]] != [c["on"] for c in after["channels"]]:
            return  # a write or a front-panel switch happened mid-pair: V and I may not belong together
        slow = self.latest["slow"]
        if slow is None:
            return
        with self.pub:  # the merged values: fresh for the outputs measured, recent for the rest
            mv, mi = list(self.latest["v"]["values"]), list(self.latest["i"]["values"])
        s = self.supply.compose(after, slow, mv, mi)
        now = after["t"]
        self.history.append([round(now, 2)] + mv + mi)
        self._log(now, s)
        prev_t, prev = self.prev_pair or (None, None)
        for c in s["channels"]:
            n, st = c["ch"] - 1, self.stats[c["ch"] - 1]
            w = c["meas_v"] * c["meas_i"]
            if live_on(c):
                for k, x in (("v", c["meas_v"]), ("i", c["meas_i"]), ("w", w)):
                    st[k] = [x, x] if st[k] is None else [min(st[k][0], x), max(st[k][1], x)]
                if prev and live_on(prev["channels"][n]) and now - prev_t <= 5:  # skip gaps
                    p = prev["channels"][n]
                    hours = (now - prev_t) / 3600
                    st["ah"] += (c["meas_i"] + p["meas_i"]) / 2 * hours
                    st["wh"] += (w + p["meas_v"] * p["meas_i"]) / 2 * hours
        self.prev_pair = (now, s)

    def pause(self):
        """Stop querying the supply until resume(). Writes from the page still work."""
        # Ask the loop to stop first: it retakes the lock at once after a cycle, and Python 3.12's
        # locks aren't fair, so waiting for the lock alone could wait forever.
        self.pausing = True
        try:
            with self.lock:  # a cycle in progress finishes first
                if self.paused_at is None:
                    self.paused_at = time.time()
        finally:
            self.pausing = False
        return {"paused": self.paused_at}

    def resume(self):
        self.all_at = 0.0  # measure every output on the next cycle: all readings are old
        self.paused_at = None
        return {"paused": None}

    def reset_stats(self):
        with self.pub:
            self.stats, self.stats_since = new_stats(), time.time()
            return {"since": self.stats_since}

    def view(self):
        with self.pub:
            paused = self.paused_at
            if self.error and paused is None:
                raise OSError(self.error)
            now = time.time()
            for k, snap in self.latest.items():
                if snap is None:
                    raise OSError("no reading yet")
                if paused is None and now - snap["t"] > self.MAX_AGE[k]:
                    raise OSError(f"the last {'measurement' if k in 'vi' else k} reading is too old")
            L = self.latest
            s = self.supply.compose(L["status"], L["slow"], L["v"]["values"], L["i"]["values"])
            return {**s, "boot": self.boot, "paused": paused, "stats": self.stats, "stats_since": self.stats_since,
                    "events": list(self.events)[-30:],
                    "log": {"file": self.log_path and self.log_path.name, "error": self.log_error}}

    def since(self, t):
        return [r for r in list(self.history) if r[0] > t]

    def start_log(self):
        with self.log_lock:
            if self.log_file:
                raise Refused("Already logging")
            try:
                self.log_dir.mkdir(exist_ok=True)
                stem = f"edu36311a-{datetime.now():%Y%m%d-%H%M%S}"
                for n in range(100):
                    path = self.log_dir / (stem + (f"-{n}" if n else "") + ".csv")
                    try:
                        f = path.open("x", newline="", encoding="utf-8")
                        break
                    except FileExistsError:
                        continue
                else:
                    raise Refused("Could not choose a new log file name")
            except OSError as e:
                raise Refused(f"Could not start the log: {e}") from None
            self.log_file, self.log_path, self.log_error = f, path, ""
            csv.writer(self.log_file).writerow(
                ["time"] + [f"{k}{c}" for c in (1, 2, 3) for k in ("on", "set_v", "set_i", "v", "i")]
                + [f"mode{c}" for c in (1, 2, 3)])  # added in 0.2.0, at the end so older readers still work
            return {"file": self.log_path.name}

    def stop_log(self):
        with self.log_lock:
            name = self.log_path and self.log_path.name
            if self.log_file:
                self.log_file.close()
            self.log_file = self.log_path = None
            return {"file": name}

    def _log(self, now, s):
        with self.log_lock:
            if not self.log_file:
                return
            try:
                row = [datetime.fromtimestamp(now).isoformat(timespec="milliseconds")]
                for c in s["channels"]:
                    row += [int(c["on"]), c["set_v"], c["set_i"], c["meas_v"], c["meas_i"]]
                row += [mode_name(c) for c in s["channels"]]
                csv.writer(self.log_file).writerow(row)
                self.log_file.flush()
                full = self.log_file.tell() > LOG_CAP
                if full:
                    self.log_error = "Log stopped: 50 MB reached"
            except OSError as e:
                full, self.log_error = True, f"Log stopped: {e}"
            if full:
                try:
                    self.log_file.close()
                finally:
                    self.log_file = self.log_path = None


class Store:
    """Named items in one JSON file; names are keys, never file names."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def _name(self, name):
        if type(name) is not str or not name.strip() or len(name) > 40 or not name.isprintable():
            raise Refused("A preset name is 1 to 40 printable characters")
        return name.strip()

    def save(self, name, value, overwrite):
        name = self._name(name)
        with self.lock:
            if name in self.data and overwrite is not True:
                raise Refused(f"{name} already exists")
            if name not in self.data and len(self.data) >= 50:
                raise Refused("50 is the maximum")
            data = {**self.data, name: value}
            write_json(self.path, data)
            self.data = data
            return {"items": data}

    def delete(self, name):
        with self.lock:
            if self._name(name) not in self.data:
                raise Refused("No such preset")
            data = {k: v for k, v in self.data.items() if k != name.strip()}
            write_json(self.path, data)
            self.data = data
            return {"items": data}

    def get(self, name):
        item = self.data.get(self._name(name))
        if item is None:
            raise Refused("No such item")
        return item


def preset_of(state):
    return {str(c["ch"]): {"v": c["set_v"], "i": c["set_i"], "ovp": c["ovp"],
                           "ocp_on": c["ocp_on"], "ocp_delay": c["ocp_delay"]} for c in state["channels"]}


def preset_changes(cfg):
    return {int(c): clean({k: v for k, v in w.items() if k in PRESET_KEYS}) for c, w in cfg.items()}


def parse_steps(steps):
    """Check a sequence's shape; ranges and limits are checked when it runs."""
    if type(steps) is not list or not 1 <= len(steps) <= 50:
        raise Refused("a sequence has 1 to 50 steps")
    plan = []
    for s in steps:
        if type(s) is not dict:
            raise Refused("bad step")
        ch = channel(s.get("ch"))
        want = {k: s[k] for k in ("v", "i") if s.get(k) is not None}
        want = clean(want) if want else {}
        on, wait = s.get("on"), number(s.get("wait", 0))
        if on is not None and type(on) is not bool:
            raise Refused("on must be true, false or empty")
        if not 0 <= wait <= 3600:
            raise Refused("a step waits 0 to 3600 seconds")
        plan.append((ch, want, on, wait))
    return plan


class Stopped(Exception):
    pass


class Tripped(Stopped):
    """An output tripped or reported a fault while a job ran."""


def trips(status):
    """Outputs that have tripped or report a hardware fault, as text: "output 2 tripped (over-current)"."""
    found = []
    for c in (status or {}).get("channels", []):
        why = [name for k, name in (("ovp_trip", "over-voltage"), ("ocp_trip", "over-current")) if c.get(k)]
        if c.get("mode") == 3:
            why.append("hardware fault")
        if why:
            found.append(f"output {c['ch']} tripped ({', '.join(why)})")
    return found


class Runner:
    """Runs one ramp or sequence at a time."""

    def __init__(self, supply):
        self.supply = supply
        self.lock = threading.Lock()
        self.job = None
        self.info = {"running": False, "text": ""}
        self.status = lambda: None  # the newest status reading; the server connects it to the sampler
        supply.before_all_off = self.cancel

    def cancel(self, by_all_off=True):
        j = self.job
        if j:
            j["by_all_off"] = by_all_off
            j["stop"].set()

    def _check(self, job, gen):
        def check():
            # An all-off at any time since the request began also ends the job.
            if job["stop"].is_set() or gen != self.supply.gen:
                raise Stopped
            # A trip ends the job: later steps must not drive a circuit that has just failed.
            found = trips(self.status())
            if found:
                raise Tripped("; ".join(found))
        return check

    @staticmethod
    def _wait(job, seconds, check):
        """Wait between steps, still noticing a trip within about 0.2 s."""
        end = time.monotonic() + seconds
        while not job["stop"].wait(min(0.2, max(0.0, end - time.monotonic()))):
            check()
            if time.monotonic() >= end:
                return

    def start(self, spec):
        if type(spec) is not dict:
            raise Refused("bad job")
        end = spec.get("end", "hold")
        if end not in ("hold", "off"):
            raise Refused("end must be hold or off")
        live = spec.get("live") is True
        found = trips(self.status())
        if found:
            raise Refused(f"Clear the trip first: {'; '.join(found)}")
        gen = self.supply.current_gen()
        job = {"stop": threading.Event(), "end": end}
        check = self._check(job, gen)
        if spec.get("kind") == "ramp":
            work = self._ramp(spec, live, check, job)
        elif spec.get("kind") == "sequence":
            work = self._sequence(spec, live, check, job)
        else:
            raise Refused("unknown job")
        with self.lock:
            if self.job and self.job["thread"].is_alive():
                raise Refused("Another ramp or sequence is running")
            job["thread"] = threading.Thread(target=self._run, args=(job, work), daemon=True)
            self.job = job
            self.info = {"running": True, "text": "starting", "end": end}
            job["thread"].start()
        return self.info

    def _run(self, job, work):
        text, failed = "finished", False
        try:
            work()
        except Tripped as e:
            text, failed = f"stopped: {e}", True
        except Stopped:
            text = "stopped"
        except Refused as e:
            text, failed = f"stopped: {e}", "Cancelled" not in str(e)
        except Exception as e:
            text, failed = f"stopped, result unknown: {e}", True
        if job["end"] == "off" and not job.get("by_all_off"):
            try:
                r = self.supply.all_off()
                text += "; outputs off" if r["off"] else f"; CHECK OUTPUT {r['still_live']}"
            except Exception as e:
                text, failed = text + f"; ALL OFF NOT CONFIRMED: {e}", True
        else:
            text += "; outputs unchanged" if failed or text == "stopped" else ""
        self.info = {"running": False, "text": text, "failed": failed}

    def stop(self):
        self.cancel(by_all_off=False)
        j = self.job
        if j:
            j["thread"].join(5)
        return self.info

    def _ramp(self, spec, live, check, job):
        ch, key = channel(spec.get("ch")), spec.get("key")
        if key not in ("v", "i"):
            raise Refused("a ramp changes voltage or current")
        to, seconds = number(spec.get("to")), number(spec.get("seconds"))
        if not 1 <= seconds <= 3600:
            raise Refused("a ramp takes 1 to 3600 seconds")
        self.supply.apply({ch: {key: to}}, live, dry=True)
        begin = self.supply.read_value(ch, key)

        def work():
            t0 = time.monotonic()
            while True:
                check()
                frac = min(1.0, (time.monotonic() - t0) / seconds)
                value = begin + (to - begin) * frac
                # gradual: a step every 0.5 s would otherwise drop every reading of the ramp from the
                # chart, the log and the totals (Sampler._pair discards pairs taken across a write).
                self.supply.apply({ch: {key: round(value, 4)}}, live, check, gradual=True)
                self.info = {"running": True, "end": job["end"],
                             "text": f"ramp output {ch}: {value:.3f} {SETTINGS[key][3]} ({frac:.0%})"}
                if frac >= 1:
                    return
                self._wait(job, 0.5, check)
        return work

    def _sequence(self, spec, live, check, job):
        if not live:
            raise Refused("Confirm that this sequence may change live outputs")
        plan = parse_steps(spec.get("steps"))
        for ch, want, _, _ in plan:
            if want:
                self.supply.apply({ch: want}, True, dry=True)

        def work():
            for n, (ch, want, on, wait) in enumerate(plan, 1):
                check()
                self.info = {"running": True, "end": job["end"], "text": f"sequence step {n} of {len(plan)}"}
                if want:
                    self.supply.apply({ch: want}, True, check)
                if on is not None:
                    self.supply.set_output(ch, on, check)
                self._wait(job, wait, check)
            check()
        return work
