#!/usr/bin/env python3
"""Show the status screen full screen on the 1424x280 display.

A minimal WebKitGTK window. Unlike Firefox, GTK can ask Wayland to go
full screen on a specific monitor, so this lands on the right screen.

When the screen blanks the small display can disconnect, and GNOME moves
the window to the main monitor. The window watches for monitor changes
(plus a periodic check) and moves itself back once the display returns.

    ./kiosk.py              # live data
    ./kiosk.py '?demo'      # demo data
"""
import sys

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, GLib, Gtk, WebKit2  # noqa: E402

URL = "http://127.0.0.1:8080/"
SCREEN_SIZE = (1424, 280)
CHECK_SECONDS = 5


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


def main():
    query = sys.argv[1] if len(sys.argv) > 1 else ""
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
    Gtk.main()


if __name__ == "__main__":
    main()
