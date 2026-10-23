#!/usr/bin/env python3
"""Status-screen web server. Polls the Spark agents and serves the dashboard.

Stdlib only.  python3 server.py [--port 8080] [--config config.json]
"""
import argparse
import json
import threading
import time
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
POLL_SECONDS = 1.0

_state = {}
_lock = threading.Lock()


def poll_forever(machine):
    name, url = machine["name"], machine["url"]
    while True:
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                entry = {"name": name, "online": True, "data": json.load(resp)}
        except Exception as e:
            entry = {"name": name, "online": False, "error": str(e)}
        entry["polled_at"] = time.time()
        with _lock:
            _state[name] = entry
        time.sleep(POLL_SECONDS)


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT / "static"), **kwargs)

    def do_GET(self):
        if self.path == "/api/status":
            with _lock:
                machines = [_state.get(m["name"], {"name": m["name"], "online": False, "error": "waiting"})
                            for m in self.server.machines]
            body = json.dumps({"machines": machines}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def log_message(self, *args):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--config", default=str(ROOT / "config.json"))
    args = ap.parse_args()

    machines = json.loads(Path(args.config).read_text())["machines"]
    for m in machines:
        threading.Thread(target=poll_forever, args=(m,), daemon=True).start()

    server = ThreadingHTTPServer((args.bind, args.port), Handler)
    server.machines = machines
    print(f"Serving on http://{args.bind}:{args.port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
