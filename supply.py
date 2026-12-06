"""SCPI access to an EDU36311A, with all safety checks on writes."""
import json
import math
import os
import re
import select
import socket
import threading
import time

CHANNELS = 3
CHS = range(1, CHANNELS + 1)
MAX_DELAY = 10.0     # seconds; longer turn-off delays would blunt all-off
OFF_VOLTS = 0.5      # below this a channel counts as discharged
FAST = {
    "on": "OUTP? (@1:3)", "set_v": "VOLT? (@1:3)", "set_i": "CURR? (@1:3)",
    "meas_v": "MEAS:VOLT? (@1:3)", "meas_i": "MEAS:CURR? (@1:3)",
    "ovp_trip": "VOLT:PROT:TRIP? (@1:3)", "ocp_trip": "CURR:PROT:TRIP? (@1:3)",
}
SLOW = {
    "ovp": "VOLT:PROT? (@1:3)", "ocp_on": "CURR:PROT:STAT? (@1:3)",
    "ocp_delay": "CURR:PROT:DEL? (@1:3)",
    "rise": "OUTP:DEL:RISE? (@1:3)", "fall": "OUTP:DEL:FALL? (@1:3)",
}
FLAGS = {"on", "ocp_on", "ovp_trip", "ocp_trip"}
# Combined queries: one round trip each (status ~33 ms, settings ~76 ms on this supply).
STATUS_Q = ";:".join([FAST[k] for k in ("on", "set_v", "set_i", "ovp_trip", "ocp_trip")]
                     + [f"STAT:QUES:INST:ISUM{c}:COND?" for c in CHS] + ["OUTP:TRAC?"])
SLOW_KEYS = ("ovp", "ocp_on", "ocp_delay", "rise", "fall")
SLOW_Q = ";:".join([SLOW[k] for k in SLOW_KEYS] + ["SYST:BEEP:STAT?", "SYST:COMM:RLST?"])
# key: (set command, read-back query, tolerance, unit)
SETTINGS = {
    "v": ("VOLT", FAST["set_v"], 0.002, "V"),
    "i": ("CURR", FAST["set_i"], 0.002, "A"),
    "ovp": ("VOLT:PROT", SLOW["ovp"], 0.02, "V"),
    "ocp_delay": ("CURR:PROT:DEL", SLOW["ocp_delay"], 0.002, "s"),
    "ocp_on": ("CURR:PROT:STAT", SLOW["ocp_on"], 0, ""),
    "rise": ("OUTP:DEL:RISE", SLOW["rise"], 0.002, "s"),
    "fall": ("OUTP:DEL:FALL", SLOW["fall"], 0.002, "s"),
}
ERROR_LINE = re.compile(r'[+-]?\d+,".*"')
RANGED = {"v": "VOLT", "i": "CURR", "ovp": "VOLT:PROT", "ocp_delay": "CURR:PROT:DEL"}


class Refused(Exception):
    """The request was understood and declined; the link is fine."""


class Busy(Exception):
    """A poll gave way to all-off."""


def number(x):
    try:
        if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
            raise Refused("expected a finite number")
        return float(x)
    except OverflowError:
        raise Refused("expected a finite number") from None


def nums(part):
    values = [float(x) for x in part.split(",")]
    if len(values) != CHANNELS:
        raise ValueError(f"expected {CHANNELS} values, got {part!r}")
    return values


def flag(part):
    if part.lstrip("+") not in ("0", "1"):
        raise ValueError(f"expected 0 or 1, got {part!r}")
    return part.lstrip("+") == "1"


def channel(x):
    if type(x) is not int or x not in CHS:
        raise Refused("no such output")
    return x


def clean(want):
    """Type-check a {setting: value} dict."""
    if type(want) is not dict or not want:
        raise Refused("nothing to set")
    out = {}
    for k, x in want.items():
        if k not in SETTINGS:
            raise Refused(f"unknown setting {k}")
        if k == "ocp_on":
            if type(x) is not bool:
                raise Refused("over-current protection must be true or false")
            out[k] = x
        else:
            out[k] = number(x)
    return out


def write_json(path, data):
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, path)


class Limits:
    """Per-channel software caps, {"1": {"v": 5.0, "i": null}, ...}."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.data = {str(c): {"v": None, "i": None} for c in CHS}
        if path.exists():
            # A damaged file must stop startup, not silently remove the caps.
            for c, d in json.loads(path.read_text(encoding="utf-8")).items():
                self.data[c] = {k: None if d[k] is None else number(d[k]) for k in ("v", "i")}

    def set(self, ch, v, i):
        new = {k: None if x is None else number(x) for k, x in (("v", v), ("i", i))}
        if any(x is not None and x < 0 for x in new.values()):
            raise Refused("a cap cannot be negative")
        with self.lock:
            data = {**self.data, str(channel(ch)): new}
            write_json(self.path, data)
            self.data = data
            return data

    def check(self, ch, v, i):
        cap = self.data[str(ch)]
        if cap["v"] is not None and v > cap["v"] + 1e-9:
            raise Refused(f"Output {ch}: {v:g} V is above your {cap['v']:g} V limit")
        if cap["i"] is not None and i > cap["i"] + 1e-9:
            raise Refused(f"Output {ch}: {i:g} A is above your {cap['i']:g} A limit")


class Supply:
    """One persistent SCPI socket; every exchange is serialized by a lock."""

    def __init__(self, ip, limits, port=5025, timeout=2):
        self.addr = (ip, port)
        self.limits = limits
        self.timeout = timeout
        self.lock = threading.Lock()
        self.urgent = threading.Event()
        self.gen_lock = threading.Lock()
        self.gen = 0
        self.before_all_off = lambda: None  # set by the job runner
        self.sock = None
        self.buf = b""
        self.idn = None
        self.ranges = None
        self.seq = 0          # numbers every read and write, in lock order
        self.writes = 0       # counts writes, so a reading can tell if one happened meanwhile
        self.waiting = 0      # writers waiting for the lock; readers give way to them
        self._snapped = False  # set when a write already published its own status
        self.identified = False  # *IDN? and ranges read on this connection
        self.urgent_n = 0      # all-offs in progress
        self.last_slow = None  # newest settings reading (all-off restores turn-off delays from it)
        self.pon = None        # power-on state: RST (outputs off) or RCL0-9 (a saved state)
        self.serial = None     # pinned at the first connect (or given): never talk to a different supply
        self.finder = None     # serial -> (host, port) or None: finds the supply if its address changes
        self.next_search = 0.0
        self.foreign = []      # errors in the supply's queue that our own commands did not cause
        self.expected = threading.local()  # the all-off generation a request was made under
        self.on_snapshot = lambda status, slow, volts=None: None  # set by the sampler

    # -- link ---------------------------------------------------------------
    def close(self):
        """Close the connection for good (the server is stopping); waits for an operation in progress."""
        got = self.lock.acquire(timeout=4 * self.timeout)
        try:
            self._close()
        finally:
            if got:
                self.lock.release()

    def _close(self):
        if self.sock:
            self.sock.close()
        self.sock = None
        self.buf = b""
        self.idn = None
        self.identified = False

    def _open(self):
        """Connect without sending anything, so all-off can send OFF before any query."""
        if self.sock is None:
            try:
                self.sock = socket.create_connection(self.addr, timeout=self.timeout)
            except OSError:
                # The supply may have a new address (a DHCP lease, say): look for the same serial,
                # at most every 30 s, since a search takes about 2 s.
                if not (self.finder and self.serial and time.monotonic() >= self.next_search):
                    raise
                self.next_search = time.monotonic() + 30
                found = self.finder(self.serial)
                if not found or found == self.addr:
                    raise
                print(f"Supply {self.serial} moved from {self.addr[0]} to {found[0]}", flush=True)
                self.addr = found
                self.sock = socket.create_connection(self.addr, timeout=self.timeout)
            self.identified = False

    def _connect(self):
        self._open()
        if not self.identified:
            # The supply can hand a new connection replies meant for an earlier one; skip them.
            while select.select([self.sock], [], [], 0.05)[0]:
                if not self.sock.recv(4096):
                    raise OSError("supply closed the connection")
            self.buf = b""
            self._write("*IDN?")
            self.idn = self._line()
            for _ in range(5):
                if self.idn.startswith("Keysight"):
                    break
                self.idn = self._line()
            if "EDU36311A" not in self.idn:
                raise OSError(f"unexpected instrument: {self.idn}")
            serial = self.idn.split(",")[2].strip() if self.idn.count(",") >= 2 else ""
            if self.serial and serial != self.serial:
                raise OSError(f"a different supply (serial {serial}) is at {self.addr[0]}; expected {self.serial}")
            self.serial = serial
            self.ranges = {
                k: [self._list(f"{cmd}? {end},(@1:3)") for end in ("MIN", "MAX")]
                for k, cmd in RANGED.items()
            }
            self.ranges["rise"] = self.ranges["fall"] = [[0.0] * 3, [MAX_DELAY] * 3]
            pon = self._query("OUTP:PON:STAT?")
            if not re.fullmatch(r"RST|RCL[0-9]", pon):
                raise ValueError(f"unexpected power-on state {pon!r}")
            self.pon = pon
            self.identified = True

    def _write(self, cmd):
        self.sock.sendall(cmd.encode("ascii") + b"\n")

    def _query(self, cmd):
        # Bytes waiting before we ask mean a reply we did not expect: the stream can no longer
        # be matched to our queries, so start over rather than take the wrong answer.
        if self.buf or select.select([self.sock], [], [], 0)[0]:
            raise OSError("unexpected data from the supply")
        self._write(cmd)
        return self._line()

    def _line(self):
        while b"\n" not in self.buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise OSError("supply closed the connection")
            self.buf += chunk
        line, self.buf = self.buf.split(b"\n", 1)
        return line.decode("ascii").strip()

    def _list(self, cmd):
        values = [float(v) for v in self._query(cmd).split(",")]
        if len(values) != CHANNELS:
            raise ValueError(f"unexpected reply to {cmd}")
        return values

    def _flag(self, cmd):
        return flag(self._query(cmd))

    def _errors(self):
        found = []
        for _ in range(20):
            line = self._query("SYST:ERR?")
            if not ERROR_LINE.fullmatch(line):
                raise ValueError(f"not an error-queue reply: {line!r}")
            if line.lstrip("+").startswith("0,"):
                break
            found.append(line)
        return found

    def _groups(self, cmd, n):
        """A combined query's reply, which must have exactly n parts.

        A failing part makes the supply cut the reply short, or answer late into the next
        query, so any other count means the stream can no longer be trusted.
        """
        parts = self._query(cmd).split(";")
        if len(parts) != n:
            raise ValueError(f"expected {n} replies, got {len(parts)}")
        return parts

    def _gate(self):
        """Readers wait while a write or all-off wants the lock (the lock itself is not fair)."""
        deadline = time.monotonic() + 5
        while (self.urgent.is_set() or self.waiting) and time.monotonic() < deadline:
            time.sleep(0.005)

    def _locked(self, fn, writer=False):
        if writer:
            with self.gen_lock:
                self.waiting += 1
            try:
                self.lock.acquire()
            finally:
                with self.gen_lock:
                    self.waiting -= 1
        else:
            while True:
                self._gate()
                self.lock.acquire()
                # The lock is not fair: if a writer queued while we waited, let it go first.
                if not (self.urgent.is_set() or self.waiting):
                    break
                self.lock.release()
                time.sleep(0.002)
        try:
            try:
                self._connect()
                return fn()
            except (OSError, ValueError):
                # A late reply would desynchronize the stream, so start over.
                self._close()
                raise
        finally:
            self.lock.release()

    def _write_op(self, fn, extra=None, slow=True, gradual=False):
        """Run a write; refuse it if all-off was requested after it began.

        `extra` is a further check (a job's own stop flag). `gradual`: one small step of a ramp, which
        doesn't count in `writes`, so readings taken across it still pair up (see Sampler._pair).
        """
        gen = self.current_gen()

        def guarded():
            def check():
                if extra:
                    extra()
                if gen != self.gen:
                    raise Refused("Cancelled by all-off")
            check()
            # Start from an empty queue so errors are ours; what was there already (from the front
            # panel or another program) is kept to show on the page, not thrown away.
            found = self._errors()
            if found:
                with self.gen_lock:
                    self.foreign += found
            check()
            if not gradual:
                self.writes += 1
            self.seq += 1
            self._snapped = False
            try:
                result = fn(check)
            except Refused:
                if not self._snapped and gen == self.gen:  # never hold up an all-off for this
                    self._snapshot(slow)  # the link is fine; show what the supply is doing now
                raise
            if not self._snapped:
                self._snapshot(slow)
            return result
        return self._locked(guarded, writer=True)

    def current_gen(self):
        """The all-off generation this request belongs to: the one the page last saw, if it said."""
        with self.gen_lock:
            gen = getattr(self.expected, "gen", None)
            return self.gen if gen is None else gen  # not "or": generation 0 is a real value

    def take_foreign(self):
        with self.gen_lock:
            out, self.foreign = self.foreign, []
        return out

    def _snapshot(self, slow=True):
        """Read status (and settings) inside the write's own lock hold, so the page sees the result."""
        try:
            self.on_snapshot(self._read_status(), self._read_slow() if slow else None)
        except (OSError, ValueError):
            self._close()  # the write itself is done; the sampler will reconnect

    def _command(self, cmd):
        self._write(cmd)
        errors = self._errors()
        if errors:
            raise Refused(f"Supply rejected {cmd}: {'; '.join(errors)}")

    # -- reading ------------------------------------------------------------
    def _stamp(self, d):
        self.seq += 1
        return {"seq": self.seq, "t": time.time(), "writes": self.writes, "idn": self.idn, **d}

    def _read_status(self):
        return self._status_from(self._groups(STATUS_Q, 9))

    def _status_from(self, p):
        on, set_v, set_i, ovp_t, ocp_t = (nums(x) for x in p[:5])
        mode = [int(float(x)) for x in p[5:8]]
        chans = [{"ch": c, "on": bool(on[n]), "set_v": set_v[n], "set_i": set_i[n], "ovp_trip": bool(ovp_t[n]),
                  "ocp_trip": bool(ocp_t[n]), "mode": mode[n]} for n, c in enumerate(CHS)]
        return self._stamp({"track": flag(p[8]), "channels": chans})

    def _read_slow(self):
        p = self._groups(SLOW_Q, 7)
        v = {k: nums(x) for k, x in zip(SLOW_KEYS, p)}
        chans = [{k: bool(v[k][n]) if k in FLAGS else v[k][n] for k in SLOW_KEYS} for n in range(CHANNELS)]
        if p[6] not in ("LOC", "REM", "RWL"):
            raise ValueError(f"unexpected front panel mode {p[6]!r}")
        self.last_slow = self._stamp({"beep": flag(p[5]), "panel": p[6], "channels": chans})
        return self.last_slow

    def _read_meas(self, kind, chans=CHS):
        """Measure some outputs; each one costs the supply about 0.1 to 0.15 s."""
        chans = list(chans)
        where = "1:3" if chans == [1, 2, 3] else ",".join(map(str, chans))
        reply = self._query(f"MEAS:{'VOLT' if kind == 'v' else 'CURR'}? (@{where})")
        values = [float(x) for x in reply.split(",")]
        if len(values) != len(chans):
            raise ValueError(f"expected {len(chans)} measurements, got {reply!r}")
        return self._stamp({"chans": chans, "values": values})

    def _read_errors(self):
        found = self._errors()
        if found:
            with self.gen_lock:
                self.foreign += found
        return self._stamp({"errors": found})

    def read(self, which, chans=CHS):
        """One reading: "status", "slow", "v", "i" or "errors". Gives way to writers first."""
        fn = {"status": self._read_status, "slow": self._read_slow, "errors": self._read_errors,
              "v": lambda: self._read_meas("v", chans), "i": lambda: self._read_meas("i", chans)}[which]
        return self._locked(fn)

    def read_value(self, ch, key):
        return self._locked(lambda: self._list(FAST["set_" + key])[ch - 1])

    def compose(self, status, slow, v, i):
        """The page's view of the supply from separate readings."""
        channels = [{**sc, **slow["channels"][n], "meas_v": v[n], "meas_i": i[n]}
                    for n, sc in enumerate(status["channels"])]
        return {"idn": status["idn"], "seq": status["seq"], "gen": self.gen, "pon": self.pon,
                "track": status["track"], "beep": slow["beep"],
                "panel": slow["panel"], "channels": channels, "ranges": self.ranges, "limits": self.limits.data}

    def state(self):
        """Everything at once (tests and tools; the page uses the sampler)."""
        def read():
            st, sl = self._read_status(), self._read_slow()
            return self.compose(st, sl, self._read_meas("v")["values"], self._read_meas("i")["values"])
        return self._locked(read)

    # -- settings -----------------------------------------------------------
    def _plan(self, changes, live, check):
        """Validate {ch: {setting: value}} against the supply's present state."""
        now = {}
        for k, setting in SETTINGS.items():
            check()  # an all-off must not wait for the rest of these queries
            now[k] = self._list(setting[1])
        check()
        on = self._list(FAST["on"])
        check()
        target = {c: {k: changes.get(c, {}).get(k, now[k][c - 1]) for k in SETTINGS} for c in CHS}
        touched = {c: set(w) for c, w in changes.items()}
        if self._flag("OUTP:TRAC?"):
            asked = {w["v"] for c, w in changes.items() if c in (2, 3) and "v" in w}
            if len(asked) > 1:
                raise Refused("Tracking is on, so outputs 2 and 3 need the same voltage")
            if asked:  # voltage follows on the partner
                for c in (2, 3):
                    target[c]["v"] = next(iter(asked))
                    touched.setdefault(c, set()).add("v")
        for c, keys in touched.items():
            t = target[c]
            for k in keys:
                if k in self.ranges:
                    lo, hi = self.ranges[k][0][c - 1], self.ranges[k][1][c - 1]
                    if not lo <= t[k] <= hi:
                        u = SETTINGS[k][3]
                        raise Refused(f"Output {c}: {t[k]:g} {u} is outside {lo:g} to {hi:g} {u}")
            if keys & {"v", "i"}:
                self.limits.check(c, t["v"], t["i"])
            if keys & {"v", "ovp"} and t["v"] > t["ovp"]:
                raise Refused(f"Output {c}: {t['v']:g} V is above its over-voltage limit ({t['ovp']:g} V)")
            if on[c - 1] and live is not True:
                raise Refused(f"Output {c} is on; confirm the live change")
        return now, touched

    def apply(self, changes, live=False, extra=None, dry=False, gradual=False):
        """Set values on one or more outputs: all are validated before any is written.

        gradual=True only for a ramp's steps (see _write_op)."""
        changes = {channel(c): clean(w) for c, w in changes.items()}

        def run(check):
            now, touched = self._plan(changes, live, check)
            if dry:
                return {"ok": True}
            # Across all outputs: raise OVPs, then currents, voltages, lowered OVPs, the rest. With
            # tracking, a voltage on output 2 also moves output 3, so output 3's OVP must already be up.
            steps = []
            for c, want in changes.items():
                raise_ovp = want.get("ovp", 0) > now["ovp"][c - 1]
                for k in want:
                    phase = {"ovp": 0 if raise_ovp else 3, "i": 1, "v": 2}.get(k, 4)
                    steps.append((phase, c, k))
            for _, c, k in sorted(steps):
                want = changes[c]
                cmd, q, tol, _ = SETTINGS[k]
                value = f"{want[k]:.4f}" if k != "ocp_on" else str(int(want[k]))
                check()
                self._command(f"{cmd} {value},(@{c})")
                got = self._list(q)
                both = k == "v" and c in (2, 3) and touched.keys() >= {2, 3}
                for x in (2, 3) if both and "v" in touched[5 - c] and self._flag("OUTP:TRAC?") else (c,):
                    if abs(got[x - 1] - float(want[k])) > tol:
                        raise Refused(f"Output {x} reads back {got[x - 1]:g}, not {want[k]:g}")
            return {"ok": True}
        return self._write_op(run, extra, gradual=gradual)

    def set_output(self, ch, on, extra=None):
        channel(ch)
        if type(on) is not bool:
            raise Refused("on must be true or false")

        def switch(check):
            # Few round trips: each can take 0.1 to 0.4 s when the supply is busy measuring.
            if on:
                v, i = self._groups(f"VOLT? (@{ch});:CURR? (@{ch})", 2)
                self.limits.check(ch, float(v), float(i))
            check()
            self._write(f"OUTP {'ON' if on else 'OFF'},(@{ch})")
            # The error check and the new status in one reply.
            parts = self._groups("SYST:ERR?;:" + STATUS_Q, 10)
            if not parts[0].lstrip("+").startswith("0,"):
                raise Refused(f"Supply rejected OUTP {'ON' if on else 'OFF'}: {'; '.join([parts[0]] + self._errors())}")
            status = self._status_from(parts[1:])
            self.on_snapshot(status, None)
            self._snapped = True
            if status["channels"][ch - 1]["on"] != on:
                raise Refused(f"Output {ch} did not turn {'on' if on else 'off'}")
            # OUTP? reports the configured state, so with a turn-off delay the output is still live.
            fall = self.last_slow["channels"][ch - 1]["fall"] if self.last_slow and not on else 0
            return {"ch": ch, "on": on, "fall_delay": fall}
        return self._write_op(switch, extra, slow=False)

    def set_track(self, on):
        if type(on) is not bool:
            raise Refused("on must be true or false")

        def run(check):
            if on:
                if any(self._list(FAST["on"])[1:]):
                    raise Refused("Turn outputs 2 and 3 off before turning tracking on")
                v, i = self._list(FAST["set_v"]), self._list(FAST["set_i"])
                # Output 3 takes output 2's voltage.
                self.limits.check(3, v[1], i[2])
                if v[1] > self._list(SLOW["ovp"])[2]:
                    raise Refused(f"Output 2's {v[1]:g} V is above output 3's over-voltage limit")
            check()
            self._command(f"OUTP:TRAC {int(on)}")
            if self._flag("OUTP:TRAC?") != on:
                raise Refused("Tracking did not change")
            return {"track": on}
        return self._write_op(run)

    def clear_trip(self, ch):
        """Clear a protection trip, leaving the output off."""
        channel(ch)

        def clear(check):
            n = ch - 1
            if not (self._list(FAST["ovp_trip"])[n] or self._list(FAST["ocp_trip"])[n]):
                raise Refused(f"Output {ch} is not tripped")
            rise = self._list(SLOW["rise"])[n]
            check()
            # Off first: clearing can restore the pre-fault state.
            self._command(f"OUTP OFF,(@{ch})")
            self._command(f"OUTP:PROT:CLE (@{ch})")
            if self._list(FAST["on"])[n]:
                self._command(f"OUTP OFF,(@{ch})")
                raise Refused(f"Output {ch} came back on after clearing; it was turned off again")
            return rise
        rise = self._write_op(clear)
        time.sleep(min(rise, MAX_DELAY))  # without the lock, so all-off is never held up

        def verify(check):
            n = ch - 1
            if self._list(FAST["on"])[n] or abs(self._list(FAST["meas_v"])[n]) >= OFF_VOLTS:
                raise Refused(f"CHECK OUTPUT {ch}: it shows voltage after clearing")
            return bool(self._list(FAST["ovp_trip"])[n] or self._list(FAST["ocp_trip"])[n])
        # The trip flags take a second or two to update on this supply.
        deadline = time.monotonic() + 5
        while self._write_op(verify):
            if time.monotonic() > deadline:
                raise Refused(f"Output {ch} is still tripped; fix the cause first")
            time.sleep(0.5)
        return {"ch": ch, "cleared": True}

    def set_power_on_reset(self):
        """Make the supply power up in its reset state (all outputs off). A non-volatile setting."""
        def run(check):
            check()
            self._command("OUTP:PON:STAT RST")
            got = self._query("OUTP:PON:STAT?")
            if got != "RST":
                raise Refused(f"Power-on state is {got}, not RST")
            self.pon = got
            return {"pon": got}
        return self._write_op(run)

    def set_beep(self, on):
        if type(on) is not bool:
            raise Refused("on must be true or false")

        def run(check):
            check()
            self._command(f"SYST:BEEP:STAT {int(on)}")
            return {"beep": on}
        return self._write_op(run)

    def set_panel(self, mode):
        """LOC: front panel works; REM: keys off except Lock/Unlock; RWL: all keys off."""
        if mode not in ("LOC", "REM", "RWL"):
            raise Refused("mode must be LOC, REM or RWL")

        def run(check):
            check()
            # Not SYST:LOC: over LAN the supply goes straight back to remote after it.
            self._command(f"SYST:COMM:RLST {mode}")
            got = self._query("SYST:COMM:RLST?")
            if got != mode:
                raise Refused(f"Front panel is {got}, not {mode}")
            return {"panel": got}
        return self._write_op(run)

    # -- all off ------------------------------------------------------------
    def all_off(self):
        """Turn everything off, ahead of anything else queued.

        OFF is the first thing sent, even on a fresh connection; checks come after.
        The only retried write: switching off twice is safe.
        """
        self.before_all_off()
        with self.gen_lock:
            self.gen += 1
            self.urgent_n += 1
            self.urgent.set()
        try:
            if not self.lock.acquire(timeout=4 * self.timeout):
                raise OSError("link busy; all-off NOT sent")
            try:
                for attempt in range(2):
                    try:
                        return self._all_off_once()
                    except (OSError, ValueError):
                        self._close()
                        if attempt:
                            raise
            finally:
                self.lock.release()
        finally:
            with self.gen_lock:
                self.urgent_n -= 1
                if not self.urgent_n:
                    self.urgent.clear()

    def _all_off_once(self):
        # Turn-off delays would keep outputs live, so zero them in the same breath, and restore
        # them afterwards from the newest settings reading (if there is one).
        falls = [c["fall"] for c in self.last_slow["channels"]] if self.last_slow else None
        self._open()
        self.sock.sendall(b"OUTP:DEL:FALL 0,(@1:3)\nOUTP OFF,(@1:3)\n")
        self.writes += 1
        self.seq += 1
        self._connect()  # identify only now, after OFF has gone
        # An output already counting down its own turn-off delay ignores both of those: it reads off
        # but keeps regulating. Zero volts ends that at once (tested on this supply); lowering a
        # voltage can never energise anything. Its setting is restored once it has really turned off.
        first = self._read_status()
        held = {c["ch"]: c["set_v"] for c in first["channels"] if not c["on"] and c["mode"] in (1, 2)}
        for ch in held:
            self._write(f"VOLT 0,(@{ch})")
        on = [bool(x) for x in self._list(FAST["on"])]
        deadline = time.monotonic() + 1.5
        while True:
            volts = self._list(FAST["meas_v"])
            if all(abs(x) < OFF_VOLTS for x in volts) or time.monotonic() > deadline:
                break
            time.sleep(0.1)
        restored = False
        if falls is not None:
            for n, d in enumerate(falls):
                if d:
                    self._write(f"OUTP:DEL:FALL {d:.3f},(@{n + 1})")
            restored = self._list(SLOW["fall"]) == falls
        # Publish what the supply now says; if this cannot be read, the result is not confirmed.
        status = self._read_status()
        self.on_snapshot(status, self._read_slow(), self._stamp({"chans": [1, 2, 3], "values": volts}))
        # Still in CV or CC means still regulating, whatever OUTP? says (unless we hold it at 0 V).
        live = [c for c in CHS if on[c - 1] or abs(volts[c - 1]) >= OFF_VOLTS
                or (status["channels"][c - 1]["mode"] in (1, 2) and c not in held)]
        if held:
            threading.Thread(target=self._restore_held, args=(held,), daemon=True).start()
        return {"off": not live, "still_live": live, "volts": volts, "delays_kept": restored,
                "held_at_zero": {str(c): v for c, v in held.items()}}

    def _restore_held(self, held):
        """Put back the voltage settings all-off zeroed, once each output has really turned off.

        Only if nothing else changed them meanwhile; a later all-off cancels this, leaving 0 V.
        """
        deadline = time.monotonic() + MAX_DELAY + 3
        while held and time.monotonic() < deadline:
            time.sleep(0.5)
            try:
                st = self.read("status")
            except (OSError, ValueError):
                continue
            for c in [c for c in held if not st["channels"][c - 1]["on"] and st["channels"][c - 1]["mode"] == 0]:
                v = held.pop(c)
                if st["channels"][c - 1]["set_v"] == 0:
                    try:
                        self.apply({c: {"v": v}})
                    except (Refused, OSError, ValueError) as e:
                        print(f"Output {c}: voltage setting left at 0 V after all-off ({e})", flush=True)
