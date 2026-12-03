import json, re, socketserver, tempfile, threading, time, unittest
from pathlib import Path
from runner import Runner, Sampler, Store, ovp_for, preset_changes, preset_of
from server import App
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
        self.modes = [None] * 3  # force an ISUM condition value
        self.ctrip = [0] * 3
        self.log = []            # every command received, in order
        self.delay = {}          # command -> seconds to wait before handling it
        self.writes, self.errors = [], []
        self.drop_on = None      # close the connection when this command arrives
        self.gate = None         # hold a matching query until released
        self.ignore_set = False  # accept a setting but do not change it
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def reply(self, cmd):
        fmt = lambda xs: ",".join(f"{x:+.8E}" for x in xs)
        table = {"*IDN?": lambda: "Keysight Technologies,EDU36311A,FAKE,1",
                 "OUTP? (@1:3)": lambda: ",".join(map(str, self.on)),
                 "VOLT? (@1:3)": lambda: fmt(self.v), "CURR? (@1:3)": lambda: fmt(self.i),
                 "VOLT? MIN,(@1:3)": lambda: fmt([0, 0, 0]),
                 "VOLT? MAX,(@1:3)": lambda: fmt([6.18, 30.9, 30.9]),
                 "CURR? MIN,(@1:3)": lambda: fmt([.002, .001, .001]),
                 "CURR? MAX,(@1:3)": lambda: fmt([5.15, 1.03, 1.03]),
                 "MEAS:VOLT? (@1:3)": lambda: fmt([v * o for v, o in zip(self.v, self.on)]),
                 "MEAS:CURR? (@1:3)": lambda: fmt([0, 0, 0]),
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
                 **{f"STAT:QUES:INST:ISUM{c}:COND?": (lambda c=c: f"+{self.modes[c - 1]}" if self.modes[c - 1] is not None else "+2" if self.on[c - 1] else "+0") for c in (1, 2, 3)},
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
        s.ALL_EVERY = 0  # measure every output every cycle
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
        r = self.s.all_off()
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
        self.assertEqual([e["kind"] for e in s.view()["events"]], ["trip"])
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

    def test_stale_measurements_show_not_responding(self):
        s = self.sampler(); s.cycle(); s.view()
        s.latest["v"] = {**s.latest["v"], "t": time.time() - 10}
        with self.assertRaisesRegex(OSError, "measurement"):
            s.view()

    def test_events_rate_limited(self):
        s = self.sampler(); s.cycle()
        self.fake.on[0] = 1
        for m in (1, 2, 1, 2, 1):
            self.fake.modes[0] = m; s.step("status")
        self.assertEqual([e["kind"] for e in s.view()["events"]], ["cc", "info"])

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


if __name__ == "__main__":
    unittest.main()
