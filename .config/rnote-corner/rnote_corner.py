#!/usr/bin/env python3
"""Bottom-right Obsidian Glass Quick Dock (Rnote, LocalSend, Caffeine, Widgets)."""

import os
import signal
import subprocess
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")

from gi.repository import Gdk, GLib, Gtk, Gtk4LayerShell

CAFFEINE_FLAG = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "caffeine.active")

CSS = b"""
window#rnote-sensor,
window#rnote-peek-win {
  background: transparent;
  background-image: none;
  font-family: "JetBrainsMono Nerd Font Propo", "JetBrainsMono Nerd Font", monospace;
}

.rnote-sensor-box {
  /* 1% alpha is visually invisible but ensures Wayland pointer hit-testing works */
  background-color: rgba(166, 158, 248, 0.01);
}

button:focus {
  outline: none;
  box-shadow: none;
}

.dock-shell {
  background-color: rgba(15, 14, 23, 0.92);
  background-image: none;
  border: 1px solid rgba(255, 255, 255, 0.13);
  border-radius: 18px;
  padding: 8px;
  margin: 10px 14px 14px 10px;
  box-shadow: 0 14px 36px rgba(0, 0, 0, 0.52);
}

button.dock-tile {
  background-color: rgba(255, 255, 255, 0.04);
  background-image: none;
  border: 1px solid rgba(255, 255, 255, 0.07);
  border-radius: 12px;
  padding: 9px 10px;
  min-width: 68px;
  min-height: 58px;
  box-shadow: none;
  transition: background-color 140ms ease, border-color 140ms ease;
}

button.dock-tile:hover {
  background-color: rgba(166, 158, 248, 0.16);
  border-color: rgba(166, 158, 248, 0.52);
}

button.dock-tile.active {
  background-color: rgba(166, 158, 248, 0.24);
  border-color: rgba(166, 158, 248, 0.80);
}

.dock-glyph {
  font-size: 22px;
  color: #e6e4f2;
}

.dock-glyph.accent {
  color: #b4befe;
}

.dock-label {
  font-size: 10px;
  font-weight: 600;
  color: #a6a3bd;
  margin-top: 4px;
}

button.dock-tile:hover .dock-label,
button.dock-tile.active .dock-label {
  color: #f2f0fa;
}
"""


def is_caffeine_on() -> bool:
    if not os.path.exists(CAFFEINE_FLAG):
        return False
    res = subprocess.run(["pgrep", "-x", "swayidle"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return res.returncode != 0


class QuickDockApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="dev.tsz.rnote_corner")
        self._in_sensor = False
        self._in_peek = False
        self._show_timer = None
        self._hide_timer = None
        self._unmap_timer = None
        self._peek_win = None
        self._revealer = None
        self._caffeine_btn = None
        self._caffeine_icon = None
        self._caffeine_lbl = None

    def do_activate(self):
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            css,
            Gtk.STYLE_PROVIDER_PRIORITY_USER,
        )

        # 1. Invisible 24x24 sensor anchored to bottom-right corner
        sensor = Gtk.ApplicationWindow(application=self)
        sensor.set_name("rnote-sensor")
        sensor.set_decorated(False)
        sensor.set_default_size(24, 24)

        Gtk4LayerShell.init_for_window(sensor)
        Gtk4LayerShell.set_layer(sensor, Gtk4LayerShell.Layer.OVERLAY)
        Gtk4LayerShell.set_namespace(sensor, "rnote-corner")
        Gtk4LayerShell.set_exclusive_zone(sensor, 0)
        Gtk4LayerShell.set_keyboard_mode(sensor, Gtk4LayerShell.KeyboardMode.NONE)
        Gtk4LayerShell.set_anchor(sensor, Gtk4LayerShell.Edge.BOTTOM, True)
        Gtk4LayerShell.set_anchor(sensor, Gtk4LayerShell.Edge.RIGHT, True)

        sbox = Gtk.Box()
        sbox.add_css_class("rnote-sensor-box")
        sbox.set_size_request(24, 24)
        sbox.set_can_target(True)

        smotion = Gtk.EventControllerMotion()
        smotion.connect("enter", self._on_sensor_enter)
        smotion.connect("leave", self._on_sensor_leave)
        sensor.add_controller(smotion)

        sensor.set_child(sbox)
        sensor.present()

    def _make_tile(self, label_text, on_click, icon_name=None, glyph=None):
        btn = Gtk.Button()
        btn.add_css_class("dock-tile")
        btn.connect("clicked", on_click)

        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        col.set_halign(Gtk.Align.CENTER)
        col.set_valign(Gtk.Align.CENTER)

        icon_widget = None
        if icon_name:
            icon_widget = Gtk.Image.new_from_icon_name(icon_name)
            icon_widget.set_pixel_size(26)
            col.append(icon_widget)
        elif glyph:
            icon_widget = Gtk.Label(label=glyph)
            icon_widget.add_css_class("dock-glyph")
            col.append(icon_widget)

        lbl = Gtk.Label(label=label_text)
        lbl.add_css_class("dock-label")
        col.append(lbl)

        btn.set_child(col)
        return btn, icon_widget, lbl

    def _build_peek_window(self):
        peek = Gtk.ApplicationWindow(application=self)
        peek.set_name("rnote-peek-win")
        peek.set_decorated(False)
        peek.set_default_size(120, 344)

        Gtk4LayerShell.init_for_window(peek)
        Gtk4LayerShell.set_layer(peek, Gtk4LayerShell.Layer.OVERLAY)
        Gtk4LayerShell.set_namespace(peek, "rnote-peek")
        Gtk4LayerShell.set_exclusive_zone(peek, 0)
        Gtk4LayerShell.set_keyboard_mode(peek, Gtk4LayerShell.KeyboardMode.NONE)
        Gtk4LayerShell.set_anchor(peek, Gtk4LayerShell.Edge.BOTTOM, True)
        Gtk4LayerShell.set_anchor(peek, Gtk4LayerShell.Edge.RIGHT, True)

        revealer = Gtk.Revealer()
        revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_LEFT)
        revealer.set_transition_duration(180)
        revealer.set_reveal_child(False)

        shell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        shell.add_css_class("dock-shell")
        shell.set_homogeneous(True)

        # 1. Rnote
        b_rnote, _, _ = self._make_tile("Rnote", self._on_rnote, icon_name="com.github.flxzt.rnote")
        shell.append(b_rnote)

        # 2. LocalSend
        b_ls, _, _ = self._make_tile("LocalSend", self._on_localsend, icon_name="localsend")
        shell.append(b_ls)

        # 3. Caffeine
        b_caf, ic_caf, lbl_caf = self._make_tile("Caffeine", self._on_caffeine, glyph="󰾪")
        self._caffeine_btn = b_caf
        self._caffeine_icon = ic_caf
        self._caffeine_lbl = lbl_caf
        self._sync_caffeine_ui()
        shell.append(b_caf)

        # 4. Widget Screen
        b_wid, ic_wid, _ = self._make_tile("Widgets", self._on_widgets, glyph="󰕮")
        ic_wid.add_css_class("accent")
        shell.append(b_wid)

        revealer.set_child(shell)

        pmotion = Gtk.EventControllerMotion()
        pmotion.connect("enter", self._on_peek_enter)
        pmotion.connect("leave", self._on_peek_leave)
        peek.add_controller(pmotion)

        peek.set_child(revealer)
        self._peek_win = peek
        self._revealer = revealer

    def _sync_caffeine_ui(self):
        if not self._caffeine_btn:
            return
        active = is_caffeine_on()
        if active:
            self._caffeine_btn.add_css_class("active")
            self._caffeine_icon.set_text("󰅶")
            self._caffeine_icon.add_css_class("accent")
            self._caffeine_lbl.set_text("Awake")
        else:
            self._caffeine_btn.remove_css_class("active")
            self._caffeine_icon.set_text("󰾪")
            self._caffeine_icon.remove_css_class("accent")
            self._caffeine_lbl.set_text("Caffeine")

    def _cancel_timers(self):
        for attr in ("_show_timer", "_hide_timer", "_unmap_timer"):
            tid = getattr(self, attr)
            if tid is not None:
                GLib.source_remove(tid)
                setattr(self, attr, None)

    def _on_sensor_enter(self, *_args):
        self._in_sensor = True
        self._cancel_timers()
        self._show_timer = GLib.timeout_add(80, self._show_peek)

    def _on_sensor_leave(self, *_args):
        self._in_sensor = False
        self._schedule_hide()

    def _on_peek_enter(self, *_args):
        self._in_peek = True
        self._cancel_timers()

    def _on_peek_leave(self, *_args):
        self._in_peek = False
        self._schedule_hide()

    def _show_peek(self):
        self._show_timer = None
        if not (self._in_sensor or self._in_peek):
            return GLib.SOURCE_REMOVE
        if self._peek_win is None:
            self._build_peek_window()
        else:
            self._sync_caffeine_ui()
        self._peek_win.present()
        GLib.idle_add(self._reveal_true)
        return GLib.SOURCE_REMOVE

    def _reveal_true(self):
        if self._revealer is not None:
            self._revealer.set_reveal_child(True)
        return GLib.SOURCE_REMOVE

    def _schedule_hide(self):
        if self._hide_timer is not None:
            GLib.source_remove(self._hide_timer)
        self._hide_timer = GLib.timeout_add(300, self._do_hide)

    def _do_hide(self):
        self._hide_timer = None
        if self._in_sensor or self._in_peek:
            return GLib.SOURCE_REMOVE
        if self._revealer is not None:
            self._revealer.set_reveal_child(False)
        self._unmap_timer = GLib.timeout_add(200, self._destroy_peek)
        return GLib.SOURCE_REMOVE

    def _destroy_peek(self):
        self._unmap_timer = None
        if not (self._in_sensor or self._in_peek) and self._peek_win is not None:
            self._peek_win.close()
            self._peek_win = None
            self._revealer = None
            self._caffeine_btn = None
        return GLib.SOURCE_REMOVE

    def _tuck_now(self):
        self._in_sensor = False
        self._in_peek = False
        self._cancel_timers()
        if self._revealer is not None:
            self._revealer.set_reveal_child(False)
        self._unmap_timer = GLib.timeout_add(200, self._destroy_peek)

    def _on_rnote(self, *_args):
        subprocess.Popen(["niri", "msg", "action", "spawn", "--", "rnote"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._tuck_now()

    def _on_localsend(self, *_args):
        subprocess.Popen(["niri", "msg", "action", "spawn", "--", "localsend"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._tuck_now()

    def _on_caffeine(self, *_args):
        subprocess.run(["/home/tsz/.local/bin/caffeine-toggle", "toggle"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._sync_caffeine_ui()

    def _on_widgets(self, *_args):
        self._tuck_now()
        subprocess.Popen(["/home/tsz/.local/bin/idle-widgets", "start"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def demo_peek(self):
        self._in_peek = True
        self._show_peek()
        GLib.timeout_add(1600, self._end_demo)
        return GLib.SOURCE_CONTINUE

    def _end_demo(self):
        self._in_peek = False
        self._do_hide()
        return GLib.SOURCE_REMOVE


def main():
    app = QuickDockApp()

    def _sig(*_args):
        app.quit()
        return GLib.SOURCE_REMOVE

    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM, _sig)
    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGINT, _sig)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, app.demo_peek)
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
