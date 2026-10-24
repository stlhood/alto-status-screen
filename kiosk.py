#!/usr/bin/env python3
"""Show the status screen full screen on the 1424x280 display.

A minimal WebKitGTK window. Unlike Firefox, GTK can ask Wayland to go
full screen on a specific monitor, so this lands on the right screen.

When the screen blanks the small display can disconnect, and GNOME moves
the window to the main monitor. The window watches for monitor changes
(plus a periodic check) and moves itself back once the display returns.

Tapping the screen cycles utilization, temperature, and the voice view: a
flowing spectrum of colors with an analyzer of the Television voice agent
while it speaks (Hermes synthesizes with Kokoro; the Television desktop app
plays it). The audio comes from PipeWire: the window watches for the desktop
app's playback stream and taps just that stream with pw-record, so other
sounds on the machine don't drive the analyzer.

    ./kiosk.py              # live data
    ./kiosk.py '?demo'      # demo data and fake speech
"""
import argparse
import base64
import json
import subprocess
import threading
import time

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, GLib, Gtk, WebKit2  # noqa: E402

URL = "http://127.0.0.1:8080/"
SCREEN_SIZE = (1424, 280)
CHECK_SECONDS = 5

APP_NAME = "Television"     # the voice player's PipeWire application.name
RATE = 12000                # capture rate; must match static/voice.js
CHUNK = RATE // 50          # samples per message to the page (20 ms)
POLL_SECONDS = 0.25


def is_target(monitor):
    geo = monitor.get_geometry()
    return (geo.width, geo.height) == SCREEN_SIZE


def find_monitor(display):
    for i in range(display.get_n_monitors()):
        if is_target(display.get_monitor(i)):
            return i
    return None


def place(win):
    """Full-screen the window on the target display, if it's connected."""
    display = Gdk.Display.get_default()
    index = find_monitor(display)
    if index is None:
        return  # display is off/disconnected; wait for it to come back
    current = display.get_monitor_at_window(win.get_window())
    if current is not None and is_target(current):
        return
    win.unfullscreen()
    # let the compositor process the unfullscreen before re-targeting
    GLib.timeout_add(200, lambda: win.fullscreen_on_monitor(win.get_screen(), index) and False)


def find_stream(app_name):
    """object.serial of the app's audio playback stream, or None."""
    try:
        objects = json.loads(subprocess.run(["pw-dump"], capture_output=True, timeout=3).stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    clients = {o["id"] for o in objects if o.get("type", "").endswith(":Client")
               and (o.get("info", {}).get("props") or {}).get("application.name") == app_name}
    for o in objects:
        props = (o.get("info") or {}).get("props") or {}
        if props.get("media.class") != "Stream/Output/Audio":
            continue
        if props.get("application.name") == app_name or props.get("client.id") in clients:
            return props.get("object.serial")
    return None


class Tap:
    """Follows the app's playback stream and forwards its samples to the page."""

    def __init__(self, view, app_name):
        self.view, self.app_name = view, app_name
        self.proc, self.serial = None, None

    def run(self):
        while True:
            serial = find_stream(self.app_name)
            if serial != self.serial or (self.proc and self.proc.poll() is not None):
                self.stop()
                if serial is not None:
                    self.start(serial)
            time.sleep(POLL_SECONDS)

    def start(self, serial):
        self.serial = serial
        # dont-fallback/dont-reconnect: never get linked to the microphone
        # (the default source) when the stream isn't there or goes away
        self.proc = subprocess.Popen(
            ["pw-record", "--target", str(serial), "--rate", str(RATE), "--channels", "1",
             "--format", "s16", "--raw", "--latency", "20ms",
             "-P", "{ node.name=kiosk-voice-tap node.dont-fallback=true node.dont-reconnect=true }", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        threading.Thread(target=self.read, args=(self.proc,), daemon=True).start()
        self.send("voice.connected(true)")

    def stop(self):
        if self.proc:
            self.proc.terminate()
            self.proc = None
            self.send("voice.connected(false)")
        self.serial = None

    def read(self, proc):
        while chunk := proc.stdout.read(CHUNK * 2):
            self.send(f"voice.push('{base64.b64encode(chunk).decode()}')")

    def send(self, script):
        GLib.idle_add(lambda: self.view.evaluate_javascript(script, -1, None, None, None, None, None) and False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("query", nargs="?", default="", help="URL query, e.g. '?demo' or '?mode=voice'")
    ap.add_argument("--app", default=APP_NAME, help="PipeWire application name of the voice player")
    args = ap.parse_args()
    query = args.query
    win = Gtk.Window(title="Spark Status")
    win.connect("destroy", Gtk.main_quit)

    view = WebKit2.WebView()
    # at login the web server may not be up yet; keep retrying until it is
    view.connect("load-failed", lambda v, _ev, uri, _err:
                 GLib.timeout_add_seconds(3, lambda: v.load_uri(uri) and False) and False)
    view.load_uri(URL + query)
    win.add(view)
    win.show_all()

    display = Gdk.Display.get_default()
    index = find_monitor(display)
    if index is None:
        index = display.get_n_monitors() - 1  # fall back to the last monitor
    win.fullscreen_on_monitor(win.get_screen(), index)

    # monitors report their geometry a moment after being added
    display.connect("monitor-added", lambda *_: GLib.timeout_add_seconds(1, lambda: place(win) and False))
    GLib.timeout_add_seconds(CHECK_SECONDS, lambda: place(win) or True)

    if "demo" not in query:  # the page fakes speech in demo mode
        tap = Tap(view, args.app)
        win.connect("destroy", lambda *_: tap.stop())
        threading.Thread(target=tap.run, daemon=True).start()
    Gtk.main()


if __name__ == "__main__":
    main()
