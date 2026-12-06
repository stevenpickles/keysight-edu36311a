import csv, http.client, json, re, socket, socketserver, struct, tempfile, threading, time, unittest
from pathlib import Path
from runner import Runner, Sampler, Store, ovp_for, preset_changes, preset_of
from server import App
import discover
from supply import Limits, Refused, Supply


class Fake(socketserver.ThreadingTCPServer):
    """A minimal EDU36311A that records every write."""
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), FakeHandler)
        self.v, self.i = [5.05, 24.0, 24.0], [3.0, 1.0, 1.0]
        self.on, self.fall = [0, 0, 0], [0.0, 0.0, 0.0]
        self.ovp, self.track = [6.6, 33.0, 33.0], 0
        self.ocp, self.ocpd, self.rise, self.trip, self.beep = [0]*3, [.05]*3, [0.0]*3, [0]*3, 1
        self.restore_on_clear = False
        self.panel = "REM"
        self.idn = "Keysight Technologies,EDU36311A,FAKE,1"
        self.pon = "RST"
        self.load = [0.0] * 3    # resistor across each output, ohms (0: nothing connected)
        self.modes = [None] * 3  # force an ISUM condition value
        self.ctrip = [0] * 3
        self.pending = [0.0] * 3  # time a delayed turn-off ends (output reads off but still regulates)
        self.log = []            # every command received, in order
        self.delay = {}          # command -> seconds to wait before handling it
        self.writes, self.errors = [], []
        self.drop_on = None      # close the connection when this command arrives
        self.gate = None         # hold a matching query until released
        self.ignore_set = False  # accept a setting but do not change it
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def reply(self, cmd):
        fmt = lambda xs: ",".join(f"{x:+.8E}" for x in xs)
        table = {"*IDN?": lambda: self.idn,
                 "OUTP:PON:STAT?": lambda: self.pon,
                 "OUTP? (@1:3)": lambda: ",".join(map(str, self.on)),
                 "VOLT? (@1:3)": lambda: fmt(self.v), "CURR? (@1:3)": lambda: fmt(self.i),
                 "VOLT? MIN,(@1:3)": lambda: fmt([0, 0, 0]),
                 "VOLT? MAX,(@1:3)": lambda: fmt([6.18, 30.9, 30.9]),
                 "CURR? MIN,(@1:3)": lambda: fmt([.002, .001, .001]),
                 "CURR? MAX,(@1:3)": lambda: fmt([5.15, 1.03, 1.03]),
                 "MEAS:VOLT? (@1:3)": lambda: fmt([v if (o or p > time.time()) and not (t or ct) else 0
                                                   for v, o, p, t, ct in zip(self.v, self.on, self.pending, self.trip, self.ctrip)]),
                 "MEAS:CURR? (@1:3)": lambda: fmt([min(v / r, i) if r and o and not (t or ct) else 0  # V/R, up to the limit
                                                   for v, i, r, o, t, ct in zip(self.v, self.i, self.load, self.on, self.trip, self.ctrip)]),
                 "VOLT:PROT? (@1:3)": lambda: fmt(self.ovp),
                 "OUTP:DEL:FALL? (@1:3)": lambda: fmt(self.fall),
                 "VOLT:PROT? MIN,(@1:3)": lambda: fmt([.5, 1.5, 1.5]),
                 "VOLT:PROT? MAX,(@1:3)": lambda: fmt([6.6, 33, 33]),
                 "CURR:PROT:DEL? MIN,(@1:3)": lambda: fmt([0, 0, 0]),
                 "CURR:PROT:DEL? MAX,(@1:3)": lambda: fmt([3600] * 3),
                 "CURR:PROT:DEL? (@1:3)": lambda: fmt(self.ocpd),
                 "CURR:PROT:STAT? (@1:3)": lambda: ",".join(map(str, self.ocp)),
                 "OUTP:DEL:RISE? (@1:3)": lambda: fmt(self.rise),
                 "VOLT:PROT:TRIP? (@1:3)": lambda: ",".join(map(str, self.trip)),
                 "SYST:BEEP:STAT?": lambda: str(self.beep),
                 "SYST:COMM:RLST?": lambda: self.panel,
                 "CURR:PROT:TRIP? (@1:3)": lambda: ",".join(map(str, self.ctrip)),
                 **{f"STAT:QUES:INST:ISUM{c}:COND?": (lambda c=c: f"+{self.modes[c - 1]}" if self.modes[c - 1] is not None
                    else "+4" if self.trip[c - 1] or self.ctrip[c - 1]  # seen on the real supply while tripped
                    else "+2" if self.on[c - 1] or self.pending[c - 1] > time.time() else "+0") for c in (1, 2, 3)},
                 "OUTP:TRAC?": lambda: str(self.track),
                 "SYST:ERR?": lambda: self.errors.pop(0) if self.errors else '+0,"No error"'}
        if cmd in table:
            return table[cmd]()
        m = re.fullmatch(r"(MEAS:VOLT|MEAS:CURR|VOLT|CURR)\? \(@([0-9,]+)\)", cmd)
        if m:  # the same queries for a subset of outputs
            full = table[f"{m[1]}? (@1:3)"]().split(",")
            return ",".join(full[int(c) - 1] for c in m[2].split(","))
        if "?" in cmd:
            # Like the real supply: an unknown query gets an error and no reply at all.
            self.errors.append('-113,"Undefined header"')
            return None
        self.writes.append(cmd)
        head, _, rest = cmd.partition(" ")
        if head == "OUTP:TRAC":
            self.track = int(rest)
            if self.track: self.v[2] = self.v[1]
            return None
        if head == "OUTP:PON:STAT":
            self.pon = rest; return None
        if head == "SYST:COMM:RLST":
            self.panel = rest; return None
        if head == "SYST:BEEP:STAT":
            self.beep = int(rest); return None
        if head == "OUTP:PROT:CLE":
            n = int(rest[2]) - 1
            self.trip[n] = 0
            if self.restore_on_clear: self.on[n] = 1
            return None
        arg, _, chans = rest.partition(",")
        ns = [0, 1, 2] if "1:3" in chans else [int(chans[2]) - 1]
        for n in ns:
            if head == "OUTP":
                tripped = self.trip[n] or self.ctrip[n]  # already off: no turn-off delay applies
                if arg == "OFF" and self.on[n] and self.fall[n] and not tripped:  # delayed, and
                    self.pending[n] = time.time() + self.fall[n]  # neither FALL 0 nor OFF cut it short
                self.on[n] = int(arg == "ON")
            elif head == "OUTP:DEL:FALL":
                self.fall[n] = float(arg)
            elif head in ("VOLT:PROT", "CURR:PROT:DEL", "CURR:PROT:STAT", "OUTP:DEL:RISE"):
                {"VOLT:PROT": self.ovp, "CURR:PROT:DEL": self.ocpd, "CURR:PROT:STAT": self.ocp,
                 "OUTP:DEL:RISE": self.rise}[head][n] = (int if "STAT" in head else float)(arg)
            elif not self.ignore_set and head in ("VOLT", "CURR"):
                (self.v if head == "VOLT" else self.i)[n] = float(arg)
                if head == "VOLT" and self.track and n in (1, 2):
                    self.v[1] = self.v[2] = float(arg)
        return None


class FakeHandler(socketserver.StreamRequestHandler):
    def handle(self):
        for raw in self.rfile:
            cmd = raw.decode().strip()
            if self.server.drop_on == cmd:
                self.server.drop_on = None
                return
            if self.server.gate and cmd == self.server.gate[0]:
                _, entered, release = self.server.gate
                entered.set(); release.wait(3)
            self.server.log.append(cmd)
            time.sleep(self.server.delay.get(cmd, 0))
            outs = []
            for part in cmd.split(";:"):  # combined queries, as the real supply answers them
                out = self.server.reply(part)
                if out is None and "?" in part:
                    break  # a failed part cuts the reply short
                if out is not None:
                    outs.append(out)
            if outs:
                self.wfile.write(";".join(outs).encode() + b"\n")


class Tests(unittest.TestCase):
    def setUp(self):
        self.fake = Fake()
        self.dir = tempfile.TemporaryDirectory()
        self.lim = Limits(Path(self.dir.name) / "limits.json")
        self.s = Supply("127.0.0.1", self.lim, port=self.fake.server_address[1], timeout=1)

    def tearDown(self):
        self.s._close(); self.fake.shutdown(); self.fake.server_close(); self.dir.cleanup()

    def sampler(self):
        s = Sampler(self.s, Path(self.dir.name) / "logs", period=0, status_every=0)
        s.ALL_EVERY = -1  # measure every output every cycle (not 0: clocks can tick coarsely)
        return s

    def put(self, ch, live=False, **want):
        return self.s.apply({ch: want}, live)

    def refused(self, text, *a, **k):
        with self.assertRaisesRegex(Refused, text):
            self.put(*a, **k)
        self.assertEqual([w for w in self.fake.writes if w.startswith(("VOLT", "CURR"))], [])

    def test_set_and_read_back(self):
        self.put(1, v=3.3, i=0.5)
        self.assertEqual((self.fake.v[0], self.fake.i[0]), (3.3, 0.5))

    def test_ranges_caps_ovp_live(self):
        self.refused("outside", 1, v=7)
        self.refused("outside", 2, i=2)
        self.refused("finite", 1, v=float("nan"))
        self.refused("finite", 1, v=True)
        self.lim.set(2, 5.0, None)
        self.refused("your 5 V limit", 2, v=6)
        self.fake.ovp[0] = 4.0
        self.refused("over-voltage", 1, v=5)
        self.fake.on[0] = 1
        self.refused("live", 1, v=3)
        self.put(1, v=3, live=True)

    def test_tracking_checks_partner(self):
        self.fake.track = 1
        self.lim.set(3, 10.0, None)
        self.refused("Output 3", 2, v=12)
        self.fake.on[2] = 1
        self.refused("Output 3 is on", 2, v=5)
        self.fake.on[2] = 0
        self.put(2, v=5)
        self.assertEqual(self.fake.v[1:], [5, 5])

    def test_mismatch_and_instrument_error(self):
        self.fake.ignore_set = True
        with self.assertRaisesRegex(Refused, "reads back"):
            self.put(1, v=3)
        orig = self.fake.reply
        def failing(cmd):
            if cmd.startswith("VOLT 2"):
                self.fake.errors.append('-222,"Data out of range"')
            return orig(cmd)
        self.fake.reply = failing
        with self.assertRaisesRegex(Refused, "rejected"):
            self.put(1, v=2)

    def test_output_on_refused_above_cap(self):
        self.lim.set(2, 5.0, None)
        with self.assertRaisesRegex(Refused, "your 5 V limit"):
            self.s.set_output(2, True)
        self.assertEqual(self.fake.on, [0, 0, 0])
        self.s.set_output(2, False)

    def test_disconnect_mid_write_not_retried(self):
        self.fake.drop_on = "VOLT 3.0000,(@1)"
        with self.assertRaises(OSError):
            self.put(1, v=3)
        self.assertEqual(self.fake.writes, [])
        self.s.state()

    def test_all_off_zeroes_and_restores_fall_delay(self):
        self.fake.on, self.fake.fall = [1, 1, 1], [0, 8.0, 0]
        self.s.state()  # the sampler's settings reading, which all-off restores from
        r = self.s.all_off()
        self.assertTrue(r["delays_kept"])
        self.assertTrue(r["off"])
        self.assertEqual(self.fake.on, [0, 0, 0])
        self.assertEqual(self.fake.fall, [0, 8.0, 0])
        w = self.fake.writes
        self.assertLess(w.index("OUTP:DEL:FALL 0,(@1:3)"), w.index("OUTP OFF,(@1:3)"))

    def test_all_off_reports_voltage_still_present(self):
        self.fake.on = [1, 0, 0]
        orig = self.fake.reply
        self.fake.reply = lambda c: "5.0,0,0" if c == "MEAS:VOLT? (@1:3)" else orig(c)
        self.assertEqual(self.s.all_off()["still_live"], [1])

    def test_all_off_reconnects(self):
        self.s.state()
        self.fake.on = [1, 1, 1]
        self.fake.drop_on = "OUTP:DEL:FALL? (@1:3)"
        self.assertTrue(self.s.all_off()["off"])

    def test_queued_write_cannot_follow_all_off(self):
        s = self.sampler()
        s.cycle()
        entered, release = threading.Event(), threading.Event()
        self.fake.gate = ("MEAS:VOLT? (@1:3)", entered, release)
        poll = threading.Thread(target=lambda: self.ignore(s.cycle)); poll.start()
        entered.wait(2)  # the sampler is now inside a measurement
        res = []
        def turn_on():
            try: res.append(self.s.set_output(1, True))
            except Refused as e: res.append(str(e))
        on = threading.Thread(target=turn_on); on.start(); time.sleep(.1)
        off = threading.Thread(target=self.s.all_off); off.start(); time.sleep(.1)
        self.fake.gate = None; release.set()
        for t in (poll, on, off): t.join(5)
        self.assertEqual(self.fake.on, [0, 0, 0])
        self.assertIn("Cancelled", str(res[0]))
        log = self.fake.log
        first_off = log.index("OUTP:DEL:FALL? (@1:3)")  # all-off's first command
        self.assertEqual(log[first_off - 1], "MEAS:VOLT? (@1:3)")  # straight after the held measurement

    def ignore(self, fn):
        try: fn()
        except Exception: pass

    def test_measures_only_live_outputs(self):
        s = Sampler(self.s, Path(self.dir.name) / "logs", period=0, status_every=0)
        s.cycle(); self.fake.log.clear(); s.cycle()
        self.assertFalse([c for c in self.fake.log if c.startswith("MEAS")])  # all off: nothing to measure
        self.fake.on[2] = 1; s.cycle()
        self.assertIn("MEAS:VOLT? (@3)", self.fake.log)
        self.assertAlmostEqual(s.view()["channels"][2]["meas_v"], 24.0)

    def test_limits_persist(self):
        self.lim.set(1, 4.0, 1.5)
        self.assertEqual(Limits(self.lim.path).data["1"], {"v": 4.0, "i": 1.5})
        with self.assertRaises(Refused):
            self.lim.set(1, float("inf"), None)

    def test_protection_settings(self):
        self.put(1, v=3, ovp=3.5, ocp_on=True, ocp_delay=.2, rise=1, fall=2)
        self.assertEqual((self.fake.v[0], self.fake.ovp[0], self.fake.ocp[0], self.fake.ocpd[0], self.fake.rise[0],
                          self.fake.fall[0]), (3, 3.5, 1, .2, 1, 2))
        w = self.fake.writes
        self.assertLess(w.index("VOLT 3.0000,(@1)"), w.index("VOLT:PROT 3.5000,(@1)"))
        self.put(1, v=5, ovp=6)
        self.assertLess(w.index("VOLT:PROT 6.0000,(@1)"), w.index("VOLT 5.0000,(@1)"))
        for bad in (dict(ovp=3), dict(fall=11), dict(ovp=7), dict(ocp_on=1), dict(nonsense=1)):
            with self.assertRaises(Refused):
                self.put(1, **bad)

    def test_tracking(self):
        self.fake.v[1] = 10.0
        self.lim.set(3, 9.0, None)
        with self.assertRaisesRegex(Refused, "limit"):
            self.s.set_track(True)
        self.lim.set(3, None, None)
        self.fake.on[1] = 1
        with self.assertRaisesRegex(Refused, "off before"):
            self.s.set_track(True)
        self.fake.on[1] = 0
        self.s.set_track(True)
        self.assertEqual(self.fake.v[2], 10.0)
        with self.assertRaisesRegex(Refused, "same voltage"):
            self.s.apply({2: {"v": 3.0}, 3: {"v": 4.0}})

    def test_clear_trip(self):
        with self.assertRaisesRegex(Refused, "not tripped"):
            self.s.clear_trip(1)
        self.fake.trip[0] = 1
        self.s.clear_trip(1)
        self.assertEqual((self.fake.trip[0], self.fake.on[0]), (0, 0))
        self.fake.trip[0], self.fake.restore_on_clear = 1, True
        with self.assertRaisesRegex(Refused, "turned off again"):
            self.s.clear_trip(1)
        self.assertEqual(self.fake.on[0], 0)

    def wait_job(self, r, t=8):
        end = time.monotonic() + t
        while r.info["running"] and time.monotonic() < end: time.sleep(.05)
        return r.info

    def test_ramp(self):
        r = Runner(self.s)
        r.start({"kind": "ramp", "ch": 1, "key": "v", "to": 1.0, "seconds": 1})
        self.assertIn("finished", self.wait_job(r)["text"])
        self.assertAlmostEqual(self.fake.v[0], 1.0)
        for bad in (dict(to=9), dict(seconds=0), dict(key="ovp"), dict(ch=7)):
            with self.assertRaises(Refused):
                r.start({"kind": "ramp", "ch": 1, "key": "v", "to": 1.0, "seconds": 1, **bad})
        self.fake.on[0] = 1
        with self.assertRaisesRegex(Refused, "live"):
            r.start({"kind": "ramp", "ch": 1, "key": "v", "to": 2.0, "seconds": 1})

    def test_all_off_stops_job_for_good(self):
        r = Runner(self.s)
        r.start({"kind": "sequence", "live": True, "steps": [
            {"ch": 1, "on": True, "wait": .3}, {"ch": 2, "on": True, "wait": .3}, {"ch": 3, "on": True, "wait": 5}]})
        time.sleep(.2); self.s.all_off(); time.sleep(1.2)
        self.assertEqual(self.fake.on, [0, 0, 0])
        self.assertFalse(r.info["running"])

    def tripping_runner(self):
        r = Runner(self.s)  # status from memory, as the server gives it (never a query inside a write)
        f = self.fake
        r.status = lambda: {"channels": [{"ch": n + 1, "ovp_trip": f.trip[n], "ocp_trip": f.ctrip[n], "mode": 2}
                                         for n in range(3)]}
        return r

    def test_sequence_stops_when_an_output_trips(self):
        r = self.tripping_runner()
        r.start({"kind": "sequence", "live": True, "steps": [
            {"ch": 1, "v": 2.0, "on": True, "wait": 3}, {"ch": 2, "on": True}]})
        time.sleep(.5)
        self.fake.trip[0] = 1  # over-voltage on output 1 during the wait
        t0 = time.monotonic()
        info = self.wait_job(r)
        self.assertLess(time.monotonic() - t0, 1.5)  # noticed during the wait, not after it
        self.assertIn("output 1 tripped (over-voltage)", info["text"])
        self.assertTrue(info["failed"])
        self.assertEqual(self.fake.on[1], 0)  # the next step never ran

    def test_ramp_stops_on_trip_and_ends_off(self):
        r = self.tripping_runner()
        self.fake.on[1] = 1
        r.start({"kind": "ramp", "ch": 1, "key": "v", "to": 4, "seconds": 3, "end": "off"})
        time.sleep(.6)
        self.fake.ctrip[2] = 1  # over-current on another output
        info = self.wait_job(r)
        self.assertIn("output 3 tripped (over-current)", info["text"])
        self.assertIn("outputs off", info["text"])
        self.assertEqual(self.fake.on, [0, 0, 0])
        self.assertGreater(self.fake.v[0], 4)  # from 5.05 V down to 4 V: stopped before the end

    def test_server_gives_jobs_the_sampler_status(self):
        app = App("127.0.0.1", self.fake.server_address[1], Path(self.dir.name)); app.sampler.cycle()
        self.assertIs(app.runner.status(), app.sampler.latest["status"])

    def test_job_refused_while_an_output_is_tripped(self):
        r = self.tripping_runner()
        self.fake.trip[1] = 1
        with self.assertRaisesRegex(Refused, "Clear the trip first: output 2 tripped"):
            r.start({"kind": "sequence", "live": True, "steps": [{"ch": 1, "on": True}]})
        self.assertEqual(self.fake.on, [0, 0, 0])

    def test_sequence_end_off_and_validation(self):
        r = Runner(self.s)
        with self.assertRaisesRegex(Refused, "Confirm"):
            r.start({"kind": "sequence", "steps": [{"ch": 1, "on": True}]})
        with self.assertRaisesRegex(Refused, "outside"):
            r.start({"kind": "sequence", "live": True, "steps": [{"ch": 1, "on": True}, {"ch": 1, "v": 50}]})
        self.assertEqual(self.fake.on, [0, 0, 0])
        r.start({"kind": "sequence", "live": True, "end": "off", "steps": [{"ch": 1, "v": 2.0, "on": True, "wait": .1}]})
        self.assertIn("outputs off", self.wait_job(r)["text"])
        self.assertEqual(self.fake.on, [0, 0, 0])

    def test_presets_validate_all_before_writing(self):
        p = Store(Path(self.dir.name) / "presets.json")
        p.save("bench", preset_of(self.s.state()), False)
        with self.assertRaisesRegex(Refused, "exists"):
            p.save("bench", preset_of(self.s.state()), False)
        self.put(1, v=1); self.put(2, v=2)
        self.lim.set(3, 1.0, None); self.fake.writes.clear()
        with self.assertRaisesRegex(Refused, "Output 3"):
            self.s.apply(preset_changes(p.get("bench")))
        self.assertEqual(self.fake.writes, [])
        self.lim.set(3, None, None)
        self.s.apply(preset_changes(Store(p.path).get("bench")))
        self.assertEqual(self.fake.v, [5.05, 24.0, 24.0])

    def test_sampler_and_log(self):
        s = self.sampler()
        s.start_log(); name = s.log_path; s.cycle(); s.cycle(); s.stop_log()
        self.assertEqual(len(name.read_text().splitlines()), 3)
        self.assertEqual(len(s.since(0)), 2)
        self.assertEqual(s.view()["channels"][1]["set_v"], 24.0)
        self.s.addr = ("127.0.0.1", 1); self.s._close()
        with self.assertRaises(OSError):
            s.cycle()
        with self.assertRaises(OSError):
            s.view()

    def test_log_mode_columns_at_the_end(self):
        s = self.sampler()
        s.start_log(); name = s.log_path
        self.fake.on = [1, 1, 0]; self.fake.modes = [2, 1, None]; s.cycle(); s.cycle()
        self.fake.modes = [None] * 3; self.fake.ctrip[0] = 1; s.cycle(); s.cycle()
        s.stop_log()
        with name.open(newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[0][:16], ["time"] + [f"{k}{c}" for c in (1, 2, 3) for k in ("on", "set_v", "set_i", "v", "i")])
        self.assertEqual(rows[0][16:], ["mode1", "mode2", "mode3"])
        self.assertEqual(rows[1][16:], ["CV", "CC", "off"])
        self.assertEqual((rows[-1][1], rows[-1][16:]), ("1", ["tripped-ocp", "CV", "off"]))
        from runner import mode_name
        base = {"ovp_trip": False, "ocp_trip": False}
        self.assertEqual([mode_name({**base, "on": on, "mode": m}) for on, m in ((True, 0), (False, 0), (True, 4))],
                         ["unregulated", "off", "mode4"])

    def test_panel(self):
        self.assertEqual(self.s.state()["panel"], "REM")
        self.assertEqual(self.s.set_panel("LOC"), {"panel": "LOC"})
        self.assertEqual(self.s.state()["panel"], "LOC")
        with self.assertRaises(Refused):
            self.s.set_panel("XYZ")

    def test_stats_and_events(self):
        s = self.sampler()
        s.cycle()
        self.fake.on[0] = 1
        orig = self.fake.reply
        self.fake.reply = lambda c: "1.0,0,0" if c == "MEAS:CURR? (@1:3)" else "1.0" if c == "MEAS:CURR? (@1)" else orig(c)
        s.cycle(); time.sleep(.5); s.cycle()
        st = s.view()["stats"][0]
        self.assertAlmostEqual(st["ah"], 1.0 * .5 / 3600, delta=2e-5)
        self.assertAlmostEqual(st["wh"], 5.05 * .5 / 3600, delta=1e-4)
        self.assertEqual(st["i"], [1.0, 1.0])
        self.assertIsNone(s.view()["stats"][1]["v"])
        self.fake.trip[1] = 1; s.cycle()
        self.assertEqual([e["text"] for e in s.view()["events"]],
                         ["Output 1 turned on", "Output 2 tripped: over-voltage protection"])
        s.reset_stats()
        self.assertEqual(s.view()["stats"][0]["ah"], 0)

    def test_limit_with_ovp(self):
        app = App("127.0.0.1", self.fake.server_address[1], Path(self.dir.name))
        app.supply.state()
        self.assertEqual(ovp_for(5.0, .5, 6.6), 5.25)
        self.assertEqual(ovp_for(6.5, .5, 6.6), 6.6)
        self.assertEqual(ovp_for(1.0, 1.5, 33), 1.5)
        app.set_limits({"ch": 1, "v": 5.1, "i": None, "ovp": True})
        self.assertEqual(app.supply.limits.data["1"]["v"], 5.1)
        self.assertAlmostEqual(self.fake.ovp[0], 5.36)
        with self.assertRaisesRegex(Refused, "OVP|over-voltage"):
            app.set_limits({"ch": 1, "v": 3.0, "i": None, "ovp": True})  # 5.05 V set is above 3.2 V
        self.assertEqual(app.supply.limits.data["1"]["v"], 3.0)

    def test_limit_below_setting_is_saved_and_reported(self):
        app = App("127.0.0.1", self.fake.server_address[1], Path(self.dir.name))
        self.fake.v[0], self.fake.i[0] = 12.0, 0.5
        r = app.set_limits({"ch": 1, "v": 5.0, "i": 0.2})
        self.assertEqual(r["limits"]["1"], {"v": 5.0, "i": 0.2})
        self.assertEqual(r["above"], [{"ch": 1, "k": "v", "set": 12.0, "cap": 5.0},
                                      {"ch": 1, "k": "i", "set": 0.5, "cap": 0.2}])
        self.assertEqual((self.fake.v[0], self.fake.i[0]), (12.0, 0.5))  # the supply isn't changed
        self.assertEqual(app.set_limits({"ch": 1, "v": 20.0, "i": None})["above"], [])

    def test_saved_sequence(self):
        app = App("127.0.0.1", self.fake.server_address[1], Path(self.dir.name))
        app.save_sequence({"name": "boot", "end": "off", "steps": [{"ch": 1, "v": 1.0, "on": True, "wait": 0}]})
        self.assertEqual(app.sequences.get("boot")["end"], "off")
        for bad in ({"name": "x", "end": "off", "steps": []}, {"name": "", "end": "off", "steps": [{"ch": 1}]},
                    {"name": "y", "end": "later", "steps": [{"ch": 1}]}):
            with self.assertRaises(Refused):
                app.save_sequence(bad)


    def test_short_combined_reply_reconnects(self):
        s = self.sampler(); s.cycle()
        orig = self.fake.reply
        self.fake.reply = lambda c: None if c == "OUTP:TRAC?" else orig(c)  # truncates the status reply
        with self.assertRaises(ValueError):
            self.s.read("status")
        self.assertIsNone(self.s.sock)  # closed, not trusted
        self.fake.reply = orig
        self.assertEqual(self.s.read("status")["track"], False)

    def test_write_reply_carries_newer_state(self):
        s = self.sampler(); s.cycle()
        old = self.s.read("status")  # taken before the write, published after it
        self.s.set_output(1, True)
        self.assertTrue(s.latest["status"]["channels"][0]["on"])
        s.publish("status", old)
        self.assertTrue(s.latest["status"]["channels"][0]["on"])  # the older reading was ignored
        self.s.all_off()
        self.assertFalse(s.view()["channels"][0]["on"])

    def test_preset_after_ovp_change_stores_new_ovp(self):
        app = App("127.0.0.1", self.fake.server_address[1], Path(self.dir.name))
        app.sampler.cycle()
        app.post("/api/set", {"ch": 1, "values": {"ovp": 6.0}})
        app.post("/api/preset/save", {"name": "p"})
        self.assertEqual(app.presets.get("p")["1"]["ovp"], 6.0)

    def test_switch_mid_pair_is_not_counted(self):
        s = self.sampler(); s.cycle()
        entered, release = threading.Event(), threading.Event()
        self.fake.gate = ("MEAS:CURR? (@1:3)", entered, release)
        poll = threading.Thread(target=s.cycle); poll.start(); entered.wait(2)
        on = threading.Thread(target=lambda: self.s.set_output(1, True)); on.start(); time.sleep(.1)
        self.fake.gate = None; release.set(); poll.join(5); on.join(5)
        self.assertIsNone(s.view()["stats"][0]["v"])  # the pair straddled the switch
        rows = len(s.since(0)); s.cycle()
        self.assertEqual(len(s.since(0)), rows + 1)
        self.assertEqual(s.view()["stats"][0]["v"], [5.05, 5.05])

    def test_ramp_step_mid_pair_still_counts_but_other_writes_do_not(self):
        self.fake.on[0] = 1
        s = self.sampler(); s.cycle()
        for gradual, added, volts in ((True, 1, 4.0), (False, 0, 3.0)):
            rows = len(s.since(0))
            entered, release = threading.Event(), threading.Event()
            self.fake.gate = ("MEAS:CURR? (@1:3)", entered, release)
            poll = threading.Thread(target=s.cycle); poll.start(); entered.wait(2)
            w = threading.Thread(target=lambda: self.s.apply({1: {"v": volts}}, True, gradual=gradual))
            w.start(); time.sleep(.1)
            self.fake.gate = None; release.set(); poll.join(5); w.join(5)
            self.assertEqual(self.fake.v[0], volts)  # the write happened inside the pair
            self.assertEqual((gradual, len(s.since(0))), (gradual, rows + added))

    def test_ramp_steps_do_not_count_as_writes(self):
        # Steps every 0.5 s against a reading every 1.2 s: counted, they dropped every pair of a ramp.
        self.fake.on[0] = 1
        s = self.sampler(); s.cycle()
        rows = len(s.since(0))
        r = Runner(self.s)
        r.start({"kind": "ramp", "ch": 1, "key": "v", "to": 2.0, "seconds": 2, "live": True})
        writes = self.s.writes  # after start's own check (a dry run, counted once)
        deadline = time.time() + 10
        while r.info["running"] and time.time() < deadline:
            s.cycle()
        self.assertIn("finished", r.info["text"])
        self.assertAlmostEqual(self.fake.v[0], 2.0)
        self.assertEqual(self.s.writes, writes)
        self.assertGreater(len(s.since(0)), rows)

    def test_stale_measurements_show_not_responding(self):
        s = self.sampler(); s.cycle(); s.view()
        s.latest["v"] = {**s.latest["v"], "t": time.time() - 30}
        with self.assertRaisesRegex(OSError, "measurement"):
            s.view()

    def test_all_off_without_a_settings_reading_says_delays_were_lost(self):
        self.fake.on, self.fake.fall = [1, 1, 1], [0, 8.0, 0]
        r = self.s.all_off()
        self.assertEqual((r["off"], r["delays_kept"], self.fake.fall), (True, False, [0, 0, 0]))

    def test_events_rate_limited(self):
        s = self.sampler()
        def st(t, mode):
            return {"t": t, "channels": [{"ch": 1, "on": True, "mode": mode, "ovp_trip": False, "ocp_trip": False}]}
        prev = st(0, 2)
        for t, m in ((10, 1), (11.5, 1), (12, 2), (12.5, 1), (14, 1), (14.5, 2)):  # CC, CV, CC again
            s._events(prev, st(t, m)); prev = st(t, m)
        self.assertEqual([e["kind"] for e in s.events], ["cc", "info"])  # the second CC is within 5 s

    def test_writes_keep_working_with_sampler_running(self):
        s = self.sampler(); stop = threading.Event()
        def loop():
            while not stop.is_set():
                self.ignore(s.cycle)
        t = threading.Thread(target=loop); t.start()
        try:
            for n in range(15):
                self.put(1, v=1 + n / 10)
        finally:
            stop.set(); t.join(5)
        self.assertAlmostEqual(self.fake.v[0], 2.4)

    # -- Fable's adversarial review -------------------------------------------------------
    def test_all_off_sends_off_before_any_query_on_a_new_link(self):
        self.s.state(); self.fake.on = [1, 1, 1]
        self.s._close(); self.fake.log.clear()
        orig = self.fake.reply
        self.fake.reply = lambda c: None if c == "VOLT? MIN,(@1:3)" else orig(c)  # identify will fail
        with self.assertRaises(OSError):
            self.s.all_off()
        self.assertEqual(self.fake.on, [0, 0, 0])  # OFF went out anyway
        self.assertEqual(self.fake.log[:2], ["OUTP:DEL:FALL 0,(@1:3)", "OUTP OFF,(@1:3)"])

    def test_all_off_off_is_first_even_when_queries_are_slow(self):
        self.s.state(); self.fake.on = [1, 1, 1]; self.s._close(); self.fake.log.clear()
        self.fake.delay = {"*IDN?": 0.3, "VOLT? MIN,(@1:3)": 0.3}
        t = time.monotonic(); threading.Thread(target=lambda: self.ignore(self.s.all_off)).start()
        while self.fake.on != [0, 0, 0] and time.monotonic() - t < 3:
            time.sleep(0.01)
        self.assertLess(time.monotonic() - t, 0.25)

    def test_cancelled_write_stops_querying_for_all_off(self):
        self.s.state()
        entered, release = threading.Event(), threading.Event()
        self.fake.gate = ("CURR? (@1:3)", entered, release)  # inside the write's checks
        res = []
        w = threading.Thread(target=lambda: res.append(self.catch(lambda: self.put(1, v=2.0)))); w.start()
        entered.wait(2)
        off = threading.Thread(target=self.s.all_off); off.start(); time.sleep(.1)
        self.fake.gate = None; release.set(); w.join(5); off.join(5)
        log = self.fake.log
        i = log.index("CURR? (@1:3)")
        self.assertEqual(log[i + 1], "OUTP:DEL:FALL 0,(@1:3)")  # no more queries from the cancelled write
        self.assertIn("Cancelled", res[0])
        self.assertNotIn("VOLT 2.0000,(@1)", log)

    def catch(self, fn):
        try:
            return fn()
        except Refused as e:
            return str(e)

    def test_stale_reply_is_never_taken_as_data(self):
        self.s.state(); self.fake.on = [1, 0, 0]
        orig = self.fake.reply  # output 1 stays at 24 V whatever we send
        self.fake.reply = lambda c: "24.0,0,0" if c == "MEAS:VOLT? (@1:3)" else orig(c)
        self.s.buf = b"0,0,0\n"  # a reply nobody asked for
        r = self.s.all_off()
        self.assertFalse(r["off"])
        self.assertEqual(r["still_live"], [1])

    def test_strict_flag_and_error_replies(self):
        self.s.state()
        orig = self.fake.reply
        self.fake.reply = lambda c: "0,0,0" if c == "OUTP:TRAC?" else orig(c)
        with self.assertRaises(ValueError):
            self.s.set_track(False)
        self.fake.reply = lambda c: "0,0,0" if c == "SYST:ERR?" else orig(c)
        with self.assertRaises(ValueError):
            self.s.set_beep(True)

    def test_tracking_raises_both_ovps_before_any_voltage(self):
        self.fake.track = 1; self.fake.v[1] = self.fake.v[2] = 10.0
        self.fake.ovp[1] = self.fake.ovp[2] = 12.0; self.fake.writes.clear()
        self.s.apply({2: {"v": 20.0, "ovp": 22.0}, 3: {"v": 20.0, "ovp": 22.0}})
        w = [x.split(" ")[0] for x in self.fake.writes]
        self.assertEqual(w[:2], ["VOLT:PROT", "VOLT:PROT"])
        self.assertEqual(self.fake.v[1:], [20.0, 20.0])

    def test_two_all_offs_keep_readers_waiting(self):
        self.s.state()
        self.fake.delay = {"OUTP? (@1:3)": 0.4}
        a = threading.Thread(target=self.s.all_off); b = threading.Thread(target=self.s.all_off)
        a.start(); time.sleep(.05); b.start()
        a.join(5)
        if b.is_alive():
            self.assertTrue(self.s.urgent.is_set())  # the second is still pending
        b.join(5)
        self.assertFalse(self.s.urgent.is_set())

    def test_trip_is_not_counted_as_on(self):
        s = self.sampler(); self.fake.on[0] = 1; s.cycle(); s.cycle()
        self.fake.trip[0] = 1
        orig = self.fake.reply
        self.fake.reply = lambda c: "0.0" if c == "MEAS:VOLT? (@1)" else orig(c)
        s.cycle(); s.cycle()
        self.assertEqual(s.view()["stats"][0]["v"], [5.05, 5.05])

    def test_on_off_events_once_per_change_and_not_for_trips(self):
        s = self.sampler()
        def st(t, on, mode=0, trip=False):
            return {"t": t, "channels": [{"ch": 1, "on": on, "mode": mode, "ovp_trip": False, "ocp_trip": trip}]}
        seq = [st(0, False), st(1, True, 2), st(1.2, True, 2), st(2, False, 2),  # off, but a turn-off delay
               st(3, False, 0), st(3.5, True, 2), st(6, True, 4, trip=True), st(7, False, 0, trip=True),
               st(8, False, 0)]
        for p, c in zip(seq, seq[1:]):
            s._events(p, c)
        self.assertEqual([(e["t"], e["kind"], e["text"]) for e in s.events if e["kind"] != "trip"],
                         [(1, "info", "Output 1 turned on"), (3, "info", "Output 1 turned off"),
                          (3.5, "info", "Output 1 turned on")])
        self.assertEqual([e["kind"] for e in s.events].count("trip"), 1)

    def test_on_off_entries_dont_hide_back_in_cv(self):
        s = self.sampler()
        def st(t, on, mode):
            return {"t": t, "channels": [{"ch": 1, "on": on, "mode": mode, "ovp_trip": False, "ocp_trip": False}]}
        seq = [st(100, False, 0), st(100.1, True, 1), st(101.0, True, 1), st(101.5, True, 1), st(103.0, True, 2)]
        for p, c in zip(seq, seq[1:]):  # on into an overload, CC alert, overload removed at 3 s
            s._events(p, c)
        self.assertEqual([e["text"] for e in s.events], ["Output 1 turned on", "Output 1 is at its current limit (CC)",
                                                          "Output 1 is back in CV"])

    def test_cc_alert_needs_one_second(self):
        s = self.sampler()
        def st(t, on, mode):
            return {"t": t, "channels": [{"ch": 1, "on": on, "mode": mode, "ovp_trip": False, "ocp_trip": False}]}
        s._events(st(0, False, 0), st(10.0, True, 1))   # switch on: brief CC while charging
        s._events(st(10.0, True, 1), st(10.04, True, 2))
        self.assertEqual([e["kind"] for e in s.events], ["info"])  # turned on, but no CC alert
        for t in (20.0, 20.5, 21.1):                      # a real overload, 1.1 s long
            s._events(st(t - 0.1, True, 1 if t > 20.0 else 2), st(t, True, 1))
        self.assertEqual([e["kind"] for e in s.events], ["info", "cc"])

    def test_output_turned_off_is_measured_until_discharged(self):
        s = Sampler(self.s, Path(self.dir.name) / "logs", period=0, status_every=0)
        self.fake.on[1] = 1; s.cycle(); self.s.set_output(2, False); s.step("status")
        self.fake.log.clear(); s.cycle()
        self.assertIn("MEAS:VOLT? (@2)", self.fake.log)

    def test_log_start_collision_and_failure(self):
        s = self.sampler(); s.cycle()
        a = s.start_log()["file"]; s.stop_log()
        b = s.start_log()["file"]; s.stop_log()
        self.assertNotEqual(a, b)
        s.log_dir = Path(self.dir.name) / "limits.json" / "x"  # cannot be created
        with self.assertRaises(Refused):
            s.start_log()
        self.assertIsNone(s.view()["log"]["file"])

    def test_limits_concurrent_writers_keep_both(self):
        orig = self.lim.path.write_text
        threads = [threading.Thread(target=self.lim.set, args=(c, float(c), None)) for c in (1, 2, 3) for _ in range(5)]
        for t in threads: t.start()
        for t in threads: t.join()
        saved = Limits(self.lim.path).data
        self.assertEqual([saved[str(c)]["v"] for c in (1, 2, 3)], [1.0, 2.0, 3.0])

    def test_http_bad_requests_get_answers_and_framing_is_denied(self):
        from http.server import ThreadingHTTPServer
        import server
        h = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        h.app = App("127.0.0.1", self.fake.server_address[1], Path(self.dir.name)); h.app.sampler.cycle()
        threading.Thread(target=h.serve_forever, daemon=True).start()
        port = h.server_port
        def req(method, path, body=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request(method, path, body, {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"})
            r = c.getresponse(); out = (r.status, r.getheader("X-Frame-Options"), r.read()); c.close(); return out
        try:
            self.assertEqual(req("GET", "/")[1], "DENY")
            self.assertEqual(req("POST", "/api/set", '{"ch": 1, "values": {"v": 1' + "0" * 400 + '}}')[0], 409)
            self.assertEqual(req("POST", "/api/set", "[" * 10000 + "]" * 10000)[0], 400)  # under the size limit
            self.assertEqual(req("GET", "/api/history?since=abc")[0], 409)
            self.assertEqual(req("GET", "/api/history?since=nan")[0], 409)
        finally:
            h.shutdown(); h.server_close()

    def test_close_ends_job_with_all_off_and_closes_log_and_connection(self):
        app = App("127.0.0.1", self.fake.server_address[1], Path(self.dir.name)); app.sampler.cycle()
        app.sampler.start_log()
        self.fake.on[0] = 1
        app.post("/api/job/start", {"kind": "sequence", "live": True, "end": "off",
                                    "steps": [{"ch": 2, "on": True, "wait": 30}]})
        time.sleep(.3)
        app.close()
        self.assertFalse(app.runner.info["running"])
        self.assertEqual(self.fake.on, [0, 0, 0])  # the job's "then all off"
        self.assertIsNone(app.sampler.log_file)
        self.assertIsNone(app.supply.sock)
        n = len(self.fake.log)
        app.sampler.cycle(); app.close()  # no more reading, and a second close does nothing
        self.assertEqual(len(self.fake.log), n)

    def test_close_leaves_outputs_alone_after_a_finished_job(self):
        app = App("127.0.0.1", self.fake.server_address[1], Path(self.dir.name)); app.sampler.cycle()
        app.post("/api/job/start", {"kind": "sequence", "live": True, "end": "off",
                                    "steps": [{"ch": 2, "on": True, "wait": 0}]})
        deadline = time.time() + 10
        while app.runner.info["running"] and time.time() < deadline:
            time.sleep(.05)
        self.assertFalse(app.runner.info["running"])
        self.fake.on[0] = 1  # switched on by hand afterwards
        app.close()
        self.assertEqual(self.fake.on[0], 1)
        self.assertFalse(app.off_failed)

    def test_http_shutdown_only_from_this_computer(self):
        from http.server import ThreadingHTTPServer
        import server

        # Through a proxy (an allowed name), or a local Host with the proxy's Origin: refused.
        for host, origin, status in (("bench.lan", None, 403), ("{local}", "https://bench.lan", 403),
                                     ("{local}", "proxied", 403), ("{local}", None, 200)):
            h = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            h.allow_hosts = frozenset({"bench.lan"})
            h.app = App("127.0.0.1", self.fake.server_address[1], Path(self.dir.name))
            served = threading.Thread(target=h.serve_forever, daemon=True); served.start()
            c = http.client.HTTPConnection("127.0.0.1", h.server_port, timeout=5)
            headers = {"Host": host.format(local=f"127.0.0.1:{h.server_port}"), "Content-Type": "application/json"}
            if origin == "proxied":  # a proxy that didn't pass the real Host
                headers["X-Forwarded-For"] = "192.0.2.7"
            elif origin:
                headers["Origin"] = origin
            c.request("POST", "/api/shutdown", "{}", headers)
            self.assertEqual(c.getresponse().status, status); c.close()
            served.join(3)
            self.assertEqual(served.is_alive(), status == 403)  # serving stops only after an allowed request
            if served.is_alive(): h.shutdown()
            h.server_close()

    def test_http_allowed_hosts_and_origins(self):
        from http.server import ThreadingHTTPServer
        import server
        h = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        h.app = App("127.0.0.1", self.fake.server_address[1], Path(self.dir.name))
        threading.Thread(target=h.serve_forever, daemon=True).start()
        port = h.server_port

        def ask(method, host, origin=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            headers = {"Host": host, "Content-Type": "application/json"}
            if origin:
                headers["Origin"] = origin
            c.request(method, "/" if method == "GET" else "/api/watch", '{"on": true}' if method == "POST" else None, headers)
            status = c.getresponse().status; c.close()
            return status
        try:
            self.assertEqual(ask("GET", "bench.lan"), 403)  # default: 127.0.0.1 and localhost only
            self.assertEqual(ask("GET", f"127.0.0.1:{port}"), 200)
            h.allow_hosts = frozenset({"bench.lan"})
            for host, status in (("bench.lan", 200), ("BENCH.lan:443", 200), ("other.lan", 403),
                                 ("bench.lan.evil.example", 403), (f"localhost:{port}", 200)):
                self.assertEqual(ask("GET", host), status, host)
            for origin, status in ((None, 200), ("https://bench.lan", 200), ("https://bench.lan:8443", 200),
                                   ("http://bench.lan", 403), ("https://evil.example", 403), ("null", 403),
                                   (f"http://127.0.0.1:{port}", 200), (f"http://127.0.0.1:{port + 1}", 403)):
                self.assertEqual(ask("POST", "bench.lan", origin), status, origin)
        finally:
            h.shutdown(); h.server_close()

    def run_fake_app(self, **kw):
        import subprocess, sys
        ports = []
        for _ in range(2):
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0)); ports.append(s.getsockname()[1])
        p = subprocess.Popen([sys.executable, str(Path(__file__).parent / "tests" / "fake_app.py"), *map(str, ports)],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, **kw)
        self.assertEqual(p.stdout.readline().strip(), "ready")
        return p, ports[0]

    def test_process_stops_cleanly_on_shutdown_request(self):
        p, port = self.run_fake_app()
        try:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("POST", "/api/shutdown", "{}", {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"})
            self.assertEqual(c.getresponse().status, 200); c.close()
            out, _ = p.communicate(timeout=15)
            self.assertEqual(p.returncode, 0)
            self.assertIn("Server stopped.", out)
        finally:
            p.kill()

    @unittest.skipIf(__import__("os").name == "nt", "Windows has no SIGTERM to catch; console close is checked by hand")
    def test_process_stops_cleanly_on_sigterm(self):
        p, _ = self.run_fake_app()
        try:
            p.terminate()  # SIGTERM
            out, _ = p.communicate(timeout=15)
            self.assertEqual(p.returncode, 0)
            self.assertIn("Server stopped.", out)
        finally:
            p.kill()

    @unittest.skipUnless(__import__("os").name == "nt", "Ctrl+Break is Windows only")
    def test_process_stops_cleanly_on_ctrl_break(self):
        import signal, subprocess
        p, _ = self.run_fake_app(creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        try:
            p.send_signal(signal.CTRL_BREAK_EVENT)
            out, _ = p.communicate(timeout=15)
            self.assertEqual(p.returncode, 0)
            self.assertIn("Server stopped.", out)
        finally:
            p.kill()

    def test_output_regulating_after_off_counts_as_live(self):
        s = Sampler(self.s, Path(self.dir.name) / "logs", period=0, status_every=0)
        s.cycle()  # measures everything once; after this only live outputs
        self.fake.modes = [2, None, None]  # off by OUTP?, but still in CV (a turn-off delay)
        self.fake.log.clear(); s.cycle()
        self.assertIn("MEAS:VOLT? (@1)", self.fake.log)  # still measured
        r = self.s.all_off()
        self.assertEqual((r["off"], r["held_at_zero"]), (True, {"1": 5.05}))  # held at 0 V, not ignored
        self.assertEqual(self.fake.v[0], 0.0)
        self.fake.modes = [None] * 3  # its delay ends
        deadline = time.monotonic() + 5
        while self.fake.v[0] != 5.05 and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertEqual(self.fake.v[0], 5.05)

    def test_all_off_during_a_turn_off_delay_holds_zero_then_restores(self):
        self.s.state()
        self.fake.on, self.fake.fall, self.fake.v[0] = [1, 0, 0], [1.5, 0, 0], 3.0
        self.s.set_output(1, False)  # starts a 1.5 s delayed turn-off
        r = self.s.all_off()
        self.assertTrue(r["off"])
        self.assertEqual(r["held_at_zero"], {"1": 3.0})
        self.assertEqual(self.fake.v[0], 0.0)  # held at 0 V meanwhile
        deadline = time.monotonic() + 6
        while self.fake.v[0] != 3.0 and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertEqual(self.fake.v[0], 3.0)  # setting restored once it really turned off
        self.assertEqual(self.fake.on, [0, 0, 0])

    def test_held_setting_not_restored_after_a_later_change(self):
        self.s.state()
        self.fake.on, self.fake.fall, self.fake.v[0] = [1, 0, 0], [1.0, 0, 0], 3.0
        self.s.set_output(1, False); self.s.all_off()
        self.put(1, v=2.0)  # the user sets a new value meanwhile
        time.sleep(2.5)
        self.assertEqual(self.fake.v[0], 2.0)

    # -- release gaps ------------------------------------------------------------------------
    def test_foreign_errors_are_shown_not_discarded(self):
        s = self.sampler(); s.cycle()
        self.fake.errors.append('-113,"Undefined header"')  # e.g. from the front panel or another program
        self.put(1, v=2.0)  # our write drains the queue first
        s.cycle()
        texts = [e["text"] for e in s.view()["events"] if e["kind"] == "supply"]
        self.assertEqual(texts, ['The supply reported an error: -113,"Undefined header"'])
        self.fake.errors.append('-222,"Data out of range"')
        s.latest["slow"] = {**s.latest["slow"], "t": time.time() - 5}  # due for its once-a-second check
        s.cycle()  # found by the sampler too
        self.assertEqual(len([e for e in s.view()["events"] if e["kind"] == "supply"]), 2)

    def test_power_on_state_read_and_reset(self):
        self.fake.pon = "RCL3"
        self.assertEqual(self.s.state()["pon"], "RCL3")
        self.s.set_power_on_reset()
        self.assertEqual((self.fake.pon, self.s.state()["pon"]), ("RST", "RST"))

    def test_request_made_before_all_off_is_refused(self):
        app = App("127.0.0.1", self.fake.server_address[1], Path(self.dir.name)); app.sampler.cycle()
        seen = app.state()["gen"]
        app.post("/api/alloff", {})
        with self.assertRaisesRegex(Refused, "ALL OFF was pressed"):
            app.post("/api/output", {"ch": 1, "on": True, "gen": seen})
        self.assertEqual(self.fake.on, [0, 0, 0])
        app.post("/api/output", {"ch": 1, "on": True, "gen": app.state()["gen"]})
        self.assertEqual(self.fake.on, [1, 0, 0])

    def test_pause_returns_promptly_with_the_sampler_running(self):
        s = Sampler(self.s, Path(self.dir.name) / "logs", period=0.3, status_every=0.05)
        s.start()
        time.sleep(0.5)
        t0 = time.monotonic(); s.pause()
        self.assertLess(time.monotonic() - t0, 3)  # hung on Python 3.12 (unfair locks)
        n = len(self.fake.log); time.sleep(0.4)
        self.assertEqual(len(self.fake.log), n)

    def test_pause_for_front_panel(self):
        app = App("127.0.0.1", self.fake.server_address[1], Path(self.dir.name)); app.sampler.cycle()
        app.runner.info = {"running": True, "text": "ramp"}
        with self.assertRaisesRegex(Refused, "Stop the ramp"):
            app.post("/api/watch", {"on": False})
        app.runner.info = {"running": False, "text": ""}
        r = app.post("/api/watch", {"on": False})
        self.assertIsNotNone(r["state"]["paused"])
        self.assertEqual(self.fake.panel, "LOC")  # the keys work while paused
        n = len(self.fake.log)
        app.sampler.cycle()
        self.assertEqual(len(self.fake.log), n)  # not a single query while paused
        for snap in app.sampler.latest.values():
            snap["t"] -= 60  # old readings: shown as paused, not as "not responding"
        self.assertIsNotNone(app.state()["paused"])
        with self.assertRaisesRegex(Refused, "Resume"):
            app.post("/api/job/start", {"kind": "ramp"})
        app.post("/api/alloff", {})  # still works
        self.assertEqual(self.fake.on, [0, 0, 0])
        with self.assertRaisesRegex(Refused, "true or false"):
            app.post("/api/watch", {"on": "yes"})
        app.post("/api/watch", {"on": True})
        app.sampler.cycle()
        self.assertGreater(len(self.fake.log), n)
        self.assertIsNone(app.state()["paused"])

    def test_start_opens_the_page_once_unless_no_browser(self):
        import server
        from unittest import mock
        for argv, calls in ((["--ip", "192.0.2.1", "--port", "0"], 1), (["--ip", "192.0.2.1", "--port", "0", "--no-browser"], 0)):
            served = []
            with mock.patch.dict("os.environ", {"DISPLAY": ":0"}), mock.patch("server.App"), \
                    mock.patch("webbrowser.open") as wb, \
                    mock.patch("server.run", side_effect=lambda s: (served.append(s), s.server_close())):
                server.main(argv)
                time.sleep(0.2)  # opened from a thread
            self.assertEqual(len(served), 1)
            self.assertEqual(wb.call_count, calls)
            if calls:
                self.assertEqual(wb.call_args.args, (f"http://127.0.0.1:{served[0].server_port}/",))

    def test_no_browser_on_linux_without_a_display(self):
        import server
        from unittest import mock
        with mock.patch("sys.platform", "linux"), mock.patch.dict("os.environ", clear=True), \
                mock.patch("webbrowser.open") as wb:
            server.open_page("http://127.0.0.1:8311/"); time.sleep(0.2)
        self.assertEqual(wb.call_count, 0)

    def test_resume_restores_a_locked_front_panel_only(self):
        app = App("127.0.0.1", self.fake.server_address[1], Path(self.dir.name)); app.sampler.cycle()
        for before, after in (("RWL", "RWL"), ("REM", "LOC"), ("LOC", "LOC")):
            self.fake.panel = before
            app.post("/api/watch", {"on": False})
            app.post("/api/watch", {"on": False})  # pressed twice: still remembers the mode from before
            self.assertEqual(self.fake.panel, "LOC")
            r = app.post("/api/watch", {"on": True})
            self.assertEqual((before, self.fake.panel), (before, after))
            self.assertEqual(r.get("panel"), "RWL" if after == "RWL" else None)

    def test_resume_reports_a_garbled_reply_when_locking_again(self):
        from unittest import mock
        app = App("127.0.0.1", self.fake.server_address[1], Path(self.dir.name)); app.sampler.cycle()
        self.fake.panel = "RWL"
        app.post("/api/watch", {"on": False})
        orig = app.supply.set_panel
        def garbled(mode):
            if mode == "RWL":
                raise ValueError("could not convert string to float: '#'")
            return orig(mode)
        with mock.patch.object(app.supply, "set_panel", side_effect=garbled):
            r = app.post("/api/watch", {"on": True})
        self.assertIn("not locked again", r["warning"])
        self.assertIsNone(app.sampler.paused_at)  # watching again all the same
        self.assertEqual(self.fake.panel, "LOC")

    def test_exit_status_says_whether_the_final_all_off_was_confirmed(self):
        from http.server import ThreadingHTTPServer
        from unittest import mock
        import server
        # all_off: confirmed, no answer at all, or sent but an output still live.
        for case, status in (("ok", 0), ("raises", 1), ("still live", 1)):
            h = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            h.app = App("127.0.0.1", self.fake.server_address[1], Path(self.dir.name)); h.app.sampler.cycle()
            h.app.post("/api/job/start", {"kind": "sequence", "live": True, "end": "off",
                                          "steps": [{"ch": 2, "on": True, "wait": 30}]})
            time.sleep(.3)
            if case == "ok":
                off = mock.patch.object(h.app.supply, "all_off", wraps=h.app.supply.all_off)
            elif case == "raises":
                off = mock.patch.object(h.app.supply, "all_off", side_effect=OSError("no answer"))
            else:
                off = mock.patch.object(h.app.supply, "all_off", return_value={"off": False, "still_live": [2]})
            with off, mock.patch("signal.signal"), mock.patch("server.on_console_close"):
                got = server.run(h, ready=lambda: threading.Thread(target=h.shutdown, daemon=True).start())
            self.assertEqual((case, got, h.app.off_failed), (case, status, status == 1))

    def test_all_off_between_gen_check_and_write_still_wins(self):
        app = App("127.0.0.1", self.fake.server_address[1], Path(self.dir.name)); app.sampler.cycle()
        seen = app.state()["gen"]
        orig = app._post
        def slow_post(s, p, r):  # an all-off lands right after the generation check
            app.supply.all_off(); return orig(s, p, r)
        app._post = slow_post
        with self.assertRaisesRegex(Refused, "Cancelled by all-off"):
            app.post("/api/output", {"ch": 1, "on": True, "gen": seen})
        self.assertEqual(self.fake.on, [0, 0, 0])

    def test_power_on_acknowledgement(self):
        self.fake.pon = "RCL0"
        app = App("127.0.0.1", self.fake.server_address[1], Path(self.dir.name)); app.sampler.cycle()
        self.assertIsNone(app.state()["pon_ok"])
        with self.assertRaisesRegex(Refused, "changed"):
            app.post("/api/pon/ok", {"pon": "RCL4"})  # the page saw something else
        app.post("/api/pon/ok", {"pon": "RCL0"})
        self.assertEqual(App("127.0.0.1", self.fake.server_address[1], Path(self.dir.name)).settings.data["pon_ok"], "RCL0")
        self.assertEqual(self.fake.pon, "RCL0")  # the supply itself is not changed

    # -- discovery -------------------------------------------------------------------------
    def portmapper(self, vxi_port=1024):
        """A fake portmapper on localhost that answers VXI-11 GETPORT like the supply does."""
        sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); sk.bind(("127.0.0.1", 0)); sk.settimeout(3)
        def serve():
            try:
                data, addr = sk.recvfrom(1024)
                xid = data[:4]
                sk.sendto(xid + struct.pack(">6I", 1, 0, 0, 0, 0, vxi_port), addr)
            except OSError:
                pass
        threading.Thread(target=serve, daemon=True).start()
        self.addCleanup(sk.close)
        return sk.getsockname()[1]

    def test_discover_finds_the_supply_by_broadcast_and_idn(self):
        pm = self.portmapper()
        found = discover.find(broadcast="127.0.0.1", portmap_port=pm, scpi_port=self.fake.server_address[1], wait=0.5)
        self.assertEqual(found, [("127.0.0.1", self.fake.idn)])
        pm = self.portmapper()
        self.assertEqual(discover.find("OTHER", "127.0.0.1", pm, self.fake.server_address[1], 0.5), [])

    def test_discover_skips_other_instruments(self):
        self.fake.idn = "Keysight Technologies,34465A,MY123,1"
        pm = self.portmapper()
        self.assertEqual(discover.find(broadcast="127.0.0.1", portmap_port=pm, scpi_port=self.fake.server_address[1], wait=0.5), [])

    def test_refuses_a_different_supply_at_the_same_address(self):
        self.s.state()
        self.assertEqual(self.s.serial, "FAKE")
        self.fake.idn = "Keysight Technologies,EDU36311A,SOMEONE-ELSE,1"; self.s._close()
        with self.assertRaisesRegex(OSError, "different supply"):
            self.s.state()

    def test_finds_the_supply_again_after_its_address_changes(self):
        real = self.s.addr
        self.s.state(); self.s._close()
        self.s.addr = ("127.0.0.1", 1)  # nothing there any more
        asked = []
        self.s.finder = lambda serial: asked.append(serial) or real
        self.s.state()
        self.assertEqual((asked, self.s.addr), (["FAKE"], real))
        self.s._close(); self.s.addr = ("127.0.0.1", 1)
        with self.assertRaises(OSError):  # searched less than 30 s ago: no new search
            self.s.state()
        self.assertEqual(asked, ["FAKE"])


if __name__ == "__main__":
    unittest.main()
