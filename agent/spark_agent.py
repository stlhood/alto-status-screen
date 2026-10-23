#!/usr/bin/env python3
"""Tiny metrics agent for a DGX Spark. Serves GET /metrics as JSON.

Stdlib only. Run on each Spark:  python3 spark_agent.py [--port 9877]

Install as a service (from the deskpi-status-screen directory on the
status-screen machine; repeat with spark2):

    # 1. Copy the agent and its systemd unit to the Spark
    scp agent/spark_agent.py agent/spark-agent.service spark1:

    # 2. Move them into place, then enable and start the service
    ssh -t spark1 'sudo mkdir -p /opt/spark-agent \
      && sudo mv spark_agent.py /opt/spark-agent/ \
      && sudo mv spark-agent.service /etc/systemd/system/ \
      && sudo systemctl daemon-reload \
      && sudo systemctl enable --now spark-agent'

    # 3. Check it responds (should print JSON with gpu/memory/cpu)
    curl http://spark1:9877/metrics

To update after editing this file, repeat step 1, then:

    ssh -t spark1 'sudo mv spark_agent.py /opt/spark-agent/ \
      && sudo systemctl restart spark-agent'

Troubleshooting on the Spark:

    systemctl status spark-agent      # is it running?
    journalctl -u spark-agent -e      # recent logs
    timeout 20 nvidia-smi             # a hang here means a GPU/driver
                                      # problem; reboot the Spark

The service starts on boot. Remove it with:

    sudo systemctl disable --now spark-agent
    sudo rm -r /opt/spark-agent /etc/systemd/system/spark-agent.service
"""
import argparse
import glob
import json
import socket
import subprocess
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CACHE_SECONDS = 1.0
_cache = {"at": 0.0, "data": None}


def _num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None  # nvidia-smi reports "[N/A]" for some fields on GB10


def read_gpu():
    out = subprocess.run(
        ["nvidia-smi",
         "--query-gpu=utilization.gpu,temperature.gpu,power.draw",
         "--format=csv,noheader,nounits"],
        capture_output=True, text=True, timeout=5, check=True,
    ).stdout.strip().splitlines()[0]
    util, temp, power = (f.strip() for f in out.split(","))
    return {"util_pct": _num(util), "temp_c": _num(temp), "power_w": _num(power)}


def read_memory():
    # The Spark's 128 GB is unified CPU/GPU memory, so system memory is the
    # meaningful figure (nvidia-smi's memory.used is N/A on GB10).
    info = {}
    with open("/proc/meminfo") as f:
        for line in f:
            key, val = line.split(":", 1)
            info[key] = int(val.split()[0]) * 1024
    total = info["MemTotal"]
    used = total - info["MemAvailable"]
    return {"used_bytes": used, "total_bytes": total, "used_pct": 100.0 * used / total}


def read_cpu_temp():
    temps = []
    for zone in glob.glob("/sys/class/thermal/thermal_zone*"):
        try:
            with open(f"{zone}/type") as f:
                kind = f.read().strip().lower()
            if "gpu" in kind:
                continue
            with open(f"{zone}/temp") as f:
                temps.append(int(f.read().strip()) / 1000.0)
        except (OSError, ValueError):
            continue
    return max(temps) if temps else None


def collect():
    now = time.monotonic()
    if _cache["data"] is not None and now - _cache["at"] < CACHE_SECONDS:
        return _cache["data"]
    data = {"host": socket.gethostname(), "time": time.time(), "errors": []}
    try:
        data["gpu"] = read_gpu()
    except Exception as e:  # keep serving other metrics if nvidia-smi hiccups
        data["gpu"] = None
        data["errors"].append(f"gpu: {e}")
    try:
        data["memory"] = read_memory()
    except Exception as e:
        data["memory"] = None
        data["errors"].append(f"memory: {e}")
    data["cpu"] = {"temp_c": read_cpu_temp()}
    _cache.update(at=now, data=data)
    return data


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/metrics":
            self.send_error(404)
            return
        body = json.dumps(collect()).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=9877)
    args = ap.parse_args()
    ThreadingHTTPServer((args.bind, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
