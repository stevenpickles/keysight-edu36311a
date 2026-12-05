"""Run the web UI against the simulated supply from test_server.py.

Usage: python tests/fake_app.py [ui_port] [control_port]
The control port takes POST {"attr": value, ...} to change the fake supply's state.
"""
import json, sys, tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server, test_server  # noqa: E402

ui_port, ctl_port = (int(a) for a in (sys.argv[1:3] or (8399, 8398)))
fake = test_server.Fake()


class Control(BaseHTTPRequestHandler):
    def do_POST(self):
        for k, v in json.loads(self.rfile.read(int(self.headers["Content-Length"]))).items():
            setattr(fake, k, v)
        self.send_response(204); self.end_headers()

    def log_message(self, *a):
        pass


threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", ctl_port), Control).serve_forever, daemon=True).start()
h = ThreadingHTTPServer(("127.0.0.1", ui_port), server.Handler)
h.app = server.App("127.0.0.1", fake.server_address[1], Path(tempfile.mkdtemp()))
h.app.sampler.start()
sys.exit(server.run(h, ready=lambda: print("ready", flush=True)))
