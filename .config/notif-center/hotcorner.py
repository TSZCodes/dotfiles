#!/usr/bin/env python3
"""Invisible 12x12 top-right hot-corner trigger that opens notif-center on hover."""

import signal
import subprocess
import sys
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")

from gi.repository import Gdk, GLib, Gtk, Gtk4LayerShell

DWELL_MS = 140
COOLDOWN_SEC = 1.0
TRIGGER_CMD = ["/home/tsz/.local/bin/notif-center", "start", "--from-corner"]

CSS = b"""
window#notif-hotcorner {
  background-color: transparent;
}
.hc-sensor {
  /* 1% alpha is visually invisible but ensures GTK4/Wayland hit-testing works */
  background-color: rgba(166, 158, 248, 0.01);
}
"""


class HotCornerApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="dev.tsz.notif_hotcorner")
        self._dwell_id = None
        self._last_trigger = 0.0

    def do_activate(self):
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            css,
            Gtk.STYLE_PROVIDER_PRIORITY_USER,
        )

        win = Gtk.ApplicationWindow(application=self)
        win.set_name("notif-hotcorner")
        win.set_decorated(False)
        win.set_default_size(12, 12)

        Gtk4LayerShell.init_for_window(win)
        Gtk4LayerShell.set_layer(win, Gtk4LayerShell.Layer.OVERLAY)
        Gtk4LayerShell.set_namespace(win, "notif-hotcorner")
        Gtk4LayerShell.set_exclusive_zone(win, 0)
        Gtk4LayerShell.set_keyboard_mode(win, Gtk4LayerShell.KeyboardMode.NONE)
        Gtk4LayerShell.set_anchor(win, Gtk4LayerShell.Edge.TOP, True)
        Gtk4LayerShell.set_anchor(win, Gtk4LayerShell.Edge.RIGHT, True)

        box = Gtk.Box()
        box.add_css_class("hc-sensor")
        box.set_size_request(12, 12)
        box.set_can_target(True)

        motion = Gtk.EventControllerMotion()
        motion.connect("enter", self._on_enter)
        motion.connect("leave", self._on_leave)
        win.add_controller(motion)

        win.set_child(box)
        win.present()

    def _on_enter(self, *_args):
        self._cancel_dwell()
        self._dwell_id = GLib.timeout_add(DWELL_MS, self._fire)

    def _on_leave(self, *_args):
        self._cancel_dwell()

    def _cancel_dwell(self):
        if self._dwell_id is not None:
            GLib.source_remove(self._dwell_id)
            self._dwell_id = None

    def _fire(self):
        self._dwell_id = None
        now = time.monotonic()
        if now - self._last_trigger >= COOLDOWN_SEC:
            self._last_trigger = now
            subprocess.Popen(TRIGGER_CMD, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return GLib.SOURCE_REMOVE


def main():
    app = HotCornerApp()

    def _sig(*_args):
        app.quit()
        return GLib.SOURCE_REMOVE

    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM, _sig)
    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGINT, _sig)
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
