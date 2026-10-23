#!/usr/bin/env python3
"""Ambient voice screen for the 1424x280 display.

Shows a flowing spectrum of colors. While the Television voice agent is
speaking (Hermes synthesizes with Kokoro; the Television desktop app plays
it), it shows a live waveform of that voice instead.

The audio comes from PipeWire: the window watches for the desktop app's
playback stream and taps just that stream with pw-record, so other sounds
on the machine don't drive the waveform. An alternative to kiosk.py; run
one or the other.

    ./voice-kiosk.py           # live
    ./voice-kiosk.py --demo    # fake speech bursts, for a preview
"""
import argparse
import base64
import json
import subprocess
import threading
import time
from pathlib import Path

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, GLib, Gtk, WebKit2  # noqa: E402

import kiosk  # noqa: E402

PAGE = Path(__file__).resolve().parent / "static" / "voice.html"
APP_NAME = "Television"     # the desktop app's PipeWire application.name
RATE = 12000                # capture rate; plenty for a waveform
CHUNK = RATE // 50          # samples per message to the page (20 ms)
POLL_SECONDS = 0.25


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
             "-P", "{ node.name=voice-kiosk-tap node.dont-fallback=true node.dont-reconnect=true }", "-"],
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
    ap.add_argument("--demo", action="store_true", help="fake speech bursts instead of live audio")
    ap.add_argument("--app", default=APP_NAME, help="PipeWire application name of the voice player")
    args = ap.parse_args()

    win = Gtk.Window(title="Voice Screen")
    win.connect("destroy", Gtk.main_quit)
    view = WebKit2.WebView()
    view.load_uri(PAGE.as_uri() + f"?rate={RATE}" + ("&demo" if args.demo else ""))
    win.add(view)
    win.show_all()

    display = Gdk.Display.get_default()
    index = kiosk.find_monitor(display)
    if index is None:
        index = display.get_n_monitors() - 1
    win.fullscreen_on_monitor(win.get_screen(), index)
    display.connect("monitor-added", lambda *_: GLib.timeout_add_seconds(1, lambda: kiosk.place(win) and False))
    GLib.timeout_add_seconds(kiosk.CHECK_SECONDS, lambda: kiosk.place(win) or True)

    if not args.demo:
        tap = Tap(view, args.app)
        win.connect("destroy", lambda *_: tap.stop())
        threading.Thread(target=tap.run, daemon=True).start()
    Gtk.main()


if __name__ == "__main__":
    main()
