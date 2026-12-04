#!/usr/bin/env python3
"""Interactive Obsidian Glass Clock, Timer & Stopwatch popover beside Waybar's clock."""

import datetime
import math
import os
import signal
import subprocess
import sys
import time

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")

from gi.repository import Gdk, GLib, Gtk, Gtk4LayerShell

WAYBAR_HIDDEN_FLAG = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "idle-widgets", "waybar.hidden")

CSS = b"""
window#clock-sensor,
window#clock-popover-win {
  background: transparent;
  background-image: none;
  font-family: "JetBrainsMono Nerd Font Propo", "JetBrainsMono Nerd Font", monospace;
  color: #e6e4f2;
}

.clock-sensor-box {
  background-color: rgba(166, 158, 248, 0.01);
}

button:focus {
  outline: none;
  box-shadow: none;
}

.clk-card {
  background-color: rgba(15, 14, 23, 0.93);
  background-image: none;
  border: 1px solid rgba(255, 255, 255, 0.13);
  border-radius: 16px;
  padding: 16px 18px;
  margin: 0 12px 12px 10px;
  box-shadow: 0 14px 36px rgba(0, 0, 0, 0.52);
}

.clk-day {
  color: #b4befe;
  font-size: 13px;
  font-weight: 700;
}

.clk-meta {
  color: #6f6d82;
  font-size: 12px;
  font-weight: 500;
}

.clk-rule {
  background-color: rgba(255, 255, 255, 0.08);
  min-height: 1px;
  margin-left: 8px;
  margin-right: 8px;
}

.clk-sep {
  background-color: rgba(255, 255, 255, 0.08);
  min-height: 1px;
  margin-top: 10px;
  margin-bottom: 10px;
}

.clk-time {
  font-size: 36px;
  font-weight: 400;
  color: #f2f0fa;
  letter-spacing: 0.5px;
  margin-top: 6px;
}

.clk-date-row {
  margin-top: 2px;
  margin-bottom: 8px;
}

.clk-date {
  font-size: 12px;
  color: #8f8ca6;
}

.clk-pct {
  font-size: 11px;
  color: #6f6d82;
}

/* Mode tabs */
button.clk-tab {
  background-color: transparent;
  background-image: none;
  border: 1px solid transparent;
  border-radius: 8px;
  color: #7c7a91;
  font-size: 11px;
  font-weight: 600;
  padding: 4px 10px;
  min-height: 24px;
  box-shadow: none;
}

button.clk-tab:hover {
  color: #e6e4f2;
  background-color: rgba(255, 255, 255, 0.06);
}

button.clk-tab.active {
  background-color: rgba(166, 158, 248, 0.18);
  border-color: rgba(166, 158, 248, 0.45);
  color: #b4befe;
}

button.clk-open-btn {
  background-color: rgba(255, 255, 255, 0.05);
  background-image: none;
  border: 1px solid rgba(255, 255, 255, 0.10);
  border-radius: 8px;
  color: #b4befe;
  font-size: 11px;
  padding: 4px 9px;
  min-height: 24px;
  box-shadow: none;
}

button.clk-open-btn:hover {
  background-color: rgba(166, 158, 248, 0.20);
  border-color: rgba(166, 158, 248, 0.50);
  color: #f2f0fa;
}

/* Timer & Stopwatch box */
.clk-tool-box {
  background-color: rgba(255, 255, 255, 0.035);
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 12px;
  padding: 12px;
  margin-top: 8px;
}

.clk-counter {
  font-size: 26px;
  font-weight: 600;
  color: #f2f0fa;
  margin-bottom: 8px;
}

.clk-counter.running {
  color: #b4befe;
}

button.clk-chip {
  background-color: rgba(255, 255, 255, 0.05);
  background-image: none;
  border: 1px solid rgba(255, 255, 255, 0.09);
  border-radius: 8px;
  color: #c9c6dc;
  font-size: 11px;
  padding: 4px 8px;
  min-height: 24px;
  box-shadow: none;
}

button.clk-chip:hover {
  background-color: rgba(166, 158, 248, 0.18);
  border-color: rgba(166, 158, 248, 0.45);
  color: #f2f0fa;
}

button.clk-primary {
  background-color: rgba(166, 158, 248, 0.24);
  background-image: none;
  border: 1px solid rgba(166, 158, 248, 0.60);
  border-radius: 8px;
  color: #f2f0fa;
  font-size: 11px;
  font-weight: 700;
  padding: 5px 14px;
  min-height: 26px;
  box-shadow: none;
}

button.clk-primary:hover {
  background-color: rgba(166, 158, 248, 0.36);
}
"""


class DayProgress(Gtk.DrawingArea):
    def __init__(self):
        super().__init__()
        self.fraction = 0.0
        self.set_size_request(-1, 5)
        self.set_draw_func(self._draw)

    def set_fraction(self, val):
        self.fraction = max(0.0, min(1.0, val))
        self.queue_draw()

    def _draw(self, _area, cr, width, height):
        r = height / 2.0
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.10)
        self._rrect(cr, 0, 0, width, height, r)
        cr.fill()

        fw = max(height, width * self.fraction)
        grad = cairo.LinearGradient(0, 0, fw, 0)
        grad.add_color_stop_rgba(0.0, 0.510, 0.322, 0.961, 0.92)
        grad.add_color_stop_rgba(1.0, 0.706, 0.745, 0.996, 0.98)
        cr.set_source(grad)
        self._rrect(cr, 0, 0, fw, height, r)
        cr.fill()

    @staticmethod
    def _rrect(cr, x, y, w, h, r):
        r = min(r, w / 2.0, h / 2.0)
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()


class ClockPopoverApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="dev.tsz.clock_popover")
        self._in_sensor = False
        self._in_pop = False
        self._show_timer = None
        self._hide_timer = None
        self._unmap_timer = None
        self._pop_win = None
        self._revealer = None

        # Persistent Timer / Stopwatch state (keeps ticking even when popover is closed)
        self._mode = "timer"  # "timer" | "stopwatch"
        self._timer_total = 15 * 60.0
        self._timer_rem = 15 * 60.0
        self._timer_running = False
        self._timer_end_ts = 0.0

        self._sw_elapsed = 0.0
        self._sw_running = False
        self._sw_start_ts = 0.0

        # UI refs when popover is open
        self._day_lbl = None
        self._meta_lbl = None
        self._time_lbl = None
        self._date_lbl = None
        self._pct_lbl = None
        self._progress = None
        self._tab_timer = None
        self._tab_sw = None
        self._counter_lbl = None
        self._presets_row = None
        self._start_btn = None

    def do_activate(self):
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            css,
            Gtk.STYLE_PROVIDER_PRIORITY_USER,
        )

        # Invisible sensor overlaid directly on Waybar's clock (x=0..40, y=134..214)
        sensor = Gtk.ApplicationWindow(application=self)
        sensor.set_name("clock-sensor")
        sensor.set_decorated(False)
        sensor.set_default_size(40, 80)

        Gtk4LayerShell.init_for_window(sensor)
        Gtk4LayerShell.set_layer(sensor, Gtk4LayerShell.Layer.OVERLAY)
        Gtk4LayerShell.set_namespace(sensor, "clock-sensor")
        Gtk4LayerShell.set_exclusive_zone(sensor, -1)
        Gtk4LayerShell.set_keyboard_mode(sensor, Gtk4LayerShell.KeyboardMode.NONE)
        Gtk4LayerShell.set_anchor(sensor, Gtk4LayerShell.Edge.TOP, True)
        Gtk4LayerShell.set_anchor(sensor, Gtk4LayerShell.Edge.LEFT, True)
        Gtk4LayerShell.set_margin(sensor, Gtk4LayerShell.Edge.TOP, 134)

        sbox = Gtk.Box()
        sbox.add_css_class("clock-sensor-box")
        sbox.set_size_request(40, 80)
        sbox.set_can_target(True)

        smotion = Gtk.EventControllerMotion()
        smotion.connect("enter", self._on_sensor_enter)
        smotion.connect("leave", self._on_sensor_leave)
        sensor.add_controller(smotion)

        click = Gtk.GestureClick()
        click.set_button(1)
        click.connect("released", self._on_sensor_click)
        sensor.add_controller(click)

        sensor.set_child(sbox)
        sensor.present()

        GLib.timeout_add(100, self._tick)

    def _build_popover(self):
        pop = Gtk.ApplicationWindow(application=self)
        pop.set_name("clock-popover-win")
        pop.set_decorated(False)
        pop.set_default_size(340, 368)

        Gtk4LayerShell.init_for_window(pop)
        Gtk4LayerShell.set_layer(pop, Gtk4LayerShell.Layer.OVERLAY)
        Gtk4LayerShell.set_namespace(pop, "clock-popover")
        Gtk4LayerShell.set_exclusive_zone(pop, -1)
        Gtk4LayerShell.set_keyboard_mode(pop, Gtk4LayerShell.KeyboardMode.NONE)
        Gtk4LayerShell.set_anchor(pop, Gtk4LayerShell.Edge.TOP, True)
        Gtk4LayerShell.set_anchor(pop, Gtk4LayerShell.Edge.LEFT, True)
        Gtk4LayerShell.set_margin(pop, Gtk4LayerShell.Edge.TOP, 132)
        Gtk4LayerShell.set_margin(pop, Gtk4LayerShell.Edge.LEFT, 40)

        revealer = Gtk.Revealer()
        revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_RIGHT)
        revealer.set_transition_duration(180)
        revealer.set_reveal_child(False)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        card.add_css_class("clk-card")
        card.set_size_request(316, -1)

        # Header
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        hdr.set_valign(Gtk.Align.CENTER)
        self._day_lbl = Gtk.Label()
        self._day_lbl.add_css_class("clk-day")
        rule = Gtk.Box()
        rule.add_css_class("clk-rule")
        rule.set_hexpand(True)
        rule.set_valign(Gtk.Align.CENTER)
        self._meta_lbl = Gtk.Label()
        self._meta_lbl.add_css_class("clk-meta")
        hdr.append(self._day_lbl)
        hdr.append(rule)
        hdr.append(self._meta_lbl)
        card.append(hdr)

        # Live Clock
        self._time_lbl = Gtk.Label()
        self._time_lbl.add_css_class("clk-time")
        self._time_lbl.set_halign(Gtk.Align.START)
        card.append(self._time_lbl)

        drow = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        drow.add_css_class("clk-date-row")
        self._date_lbl = Gtk.Label()
        self._date_lbl.add_css_class("clk-date")
        self._date_lbl.set_hexpand(True)
        self._date_lbl.set_halign(Gtk.Align.START)
        self._pct_lbl = Gtk.Label()
        self._pct_lbl.add_css_class("clk-pct")
        drow.append(self._date_lbl)
        drow.append(self._pct_lbl)
        card.append(drow)

        self._progress = DayProgress()
        card.append(self._progress)

        sep = Gtk.Box()
        sep.add_css_class("clk-sep")
        card.append(sep)

        # Mode bar + Open App
        mbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self._tab_timer = Gtk.Button(label="󱎫 Timer")
        self._tab_timer.add_css_class("clk-tab")
        self._tab_timer.connect("clicked", lambda *_: self._set_mode("timer"))
        self._tab_sw = Gtk.Button(label="󰔛 Stopwatch")
        self._tab_sw.add_css_class("clk-tab")
        self._tab_sw.connect("clicked", lambda *_: self._set_mode("stopwatch"))

        sp = Gtk.Box()
        sp.set_hexpand(True)

        open_btn = Gtk.Button(label="Clocks 󰏌")
        open_btn.add_css_class("clk-open-btn")
        open_btn.connect("clicked", self._on_open_app)

        mbar.append(self._tab_timer)
        mbar.append(self._tab_sw)
        mbar.append(sp)
        mbar.append(open_btn)
        card.append(mbar)

        # Tool box (Timer / Stopwatch)
        tbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        tbox.add_css_class("clk-tool-box")

        self._counter_lbl = Gtk.Label(label="15:00")
        self._counter_lbl.add_css_class("clk-counter")
        self._counter_lbl.set_halign(Gtk.Align.CENTER)
        tbox.append(self._counter_lbl)

        self._presets_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._presets_row.set_halign(Gtk.Align.CENTER)
        for label, secs in [("5m", 300), ("15m", 900), ("25m", 1500), ("+1m", -60)]:
            b = Gtk.Button(label=label)
            b.add_css_class("clk-chip")
            if secs > 0:
                b.connect("clicked", lambda _b, s=secs: self._set_timer(s))
            else:
                b.connect("clicked", lambda _b: self._add_timer(60))
            self._presets_row.append(b)
        tbox.append(self._presets_row)

        ctrl_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        ctrl_row.set_halign(Gtk.Align.CENTER)
        ctrl_row.set_margin_top(2)
        self._start_btn = Gtk.Button(label="Start")
        self._start_btn.add_css_class("clk-primary")
        self._start_btn.connect("clicked", self._on_toggle_run)
        reset_btn = Gtk.Button(label="Reset")
        reset_btn.add_css_class("clk-chip")
        reset_btn.connect("clicked", self._on_reset)
        ctrl_row.append(self._start_btn)
        ctrl_row.append(reset_btn)
        tbox.append(ctrl_row)

        card.append(tbox)
        revealer.set_child(card)

        pmotion = Gtk.EventControllerMotion()
        pmotion.connect("enter", self._on_pop_enter)
        pmotion.connect("leave", self._on_pop_leave)
        pop.add_controller(pmotion)

        pop.set_child(revealer)
        self._pop_win = pop
        self._revealer = revealer
        self._sync_ui()

    def _set_mode(self, mode):
        self._mode = mode
        self._sync_ui()

    def _set_timer(self, secs):
        self._timer_running = False
        self._timer_total = float(secs)
        self._timer_rem = float(secs)
        self._sync_ui()

    def _add_timer(self, delta):
        if self._timer_running:
            self._timer_end_ts += delta
            self._timer_rem = max(0.0, self._timer_end_ts - time.monotonic())
        else:
            self._timer_rem += delta
            self._timer_total = max(self._timer_total, self._timer_rem)
        self._sync_ui()

    def _on_toggle_run(self, *_args):
        now = time.monotonic()
        if self._mode == "timer":
            if self._timer_running:
                self._timer_rem = max(0.0, self._timer_end_ts - now)
                self._timer_running = False
            else:
                if self._timer_rem <= 0.5:
                    self._timer_rem = self._timer_total
                self._timer_end_ts = now + self._timer_rem
                self._timer_running = True
        else:
            if self._sw_running:
                self._sw_elapsed += now - self._sw_start_ts
                self._sw_running = False
            else:
                self._sw_start_ts = now
                self._sw_running = True
        self._sync_ui()

    def _on_reset(self, *_args):
        if self._mode == "timer":
            self._timer_running = False
            self._timer_rem = self._timer_total
        else:
            self._sw_running = False
            self._sw_elapsed = 0.0
        self._sync_ui()

    def _tick(self):
        now_m = time.monotonic()
        if self._timer_running:
            rem = self._timer_end_ts - now_m
            if rem <= 0:
                self._timer_running = False
                self._timer_rem = 0.0
                subprocess.Popen(
                    [
                        "notify-send",
                        "--app-name=Clock",
                        "--urgency=critical",
                        "--icon=alarm-symbolic",
                        "Timer Complete",
                        f"{int(self._timer_total // 60)}m timer finished",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                self._timer_rem = rem

        if self._pop_win is not None:
            self._sync_ui()
        return True

    def _sync_ui(self):
        if self._pop_win is None:
            return
        now = datetime.datetime.now().astimezone()
        self._day_lbl.set_text(now.strftime("%A"))
        tz_name = now.tzname() or ""
        self._meta_lbl.set_text(f"w{now.isocalendar()[1]:02d} · {tz_name}".strip(" ·"))
        self._time_lbl.set_text(now.strftime("%H:%M:%S"))
        self._date_lbl.set_text(f"{now.day} {now.strftime('%B %Y')}")
        frac = (now.hour * 3600 + now.minute * 60 + now.second) / 86400.0
        self._pct_lbl.set_text(f"{round(frac * 100)}%")
        self._progress.set_fraction(frac)

        if self._mode == "timer":
            self._tab_timer.add_css_class("active")
            self._tab_sw.remove_css_class("active")
            self._presets_row.set_visible(True)
            rem = int(math.ceil(self._timer_rem))
            hrs, rem_s = divmod(rem, 3600)
            mins, secs = divmod(rem_s, 60)
            txt = f"{hrs:d}:{mins:02d}:{secs:02d}" if hrs > 0 else f"{mins:02d}:{secs:02d}"
            self._counter_lbl.set_text(txt)
            self._start_btn.set_label("Pause" if self._timer_running else "Start")
            if self._timer_running:
                self._counter_lbl.add_css_class("running")
            else:
                self._counter_lbl.remove_css_class("running")
        else:
            self._tab_sw.add_css_class("active")
            self._tab_timer.remove_css_class("active")
            self._presets_row.set_visible(False)
            el = self._sw_elapsed + (time.monotonic() - self._sw_start_ts if self._sw_running else 0.0)
            mins = int(el // 60)
            secs = el % 60
            self._counter_lbl.set_text(f"{mins:02d}:{secs:04.1f}")
            self._start_btn.set_label("Pause" if self._sw_running else "Start")
            if self._sw_running:
                self._counter_lbl.add_css_class("running")
            else:
                self._counter_lbl.remove_css_class("running")

    def _cancel_timers(self):
        for attr in ("_show_timer", "_hide_timer", "_unmap_timer"):
            tid = getattr(self, attr)
            if tid is not None:
                GLib.source_remove(tid)
                setattr(self, attr, None)

    def _on_sensor_enter(self, *_args):
        if os.path.exists(WAYBAR_HIDDEN_FLAG):
            return
        self._in_sensor = True
        self._cancel_timers()
        self._show_timer = GLib.timeout_add(90, self._show_pop)

    def _on_sensor_leave(self, *_args):
        self._in_sensor = False
        self._schedule_hide()

    def _on_sensor_click(self, *_args):
        if os.path.exists(WAYBAR_HIDDEN_FLAG):
            return
        self._on_open_app()

    def _on_pop_enter(self, *_args):
        self._in_pop = True
        self._cancel_timers()

    def _on_pop_leave(self, *_args):
        self._in_pop = False
        self._schedule_hide()

    def _show_pop(self):
        self._show_timer = None
        if not (self._in_sensor or self._in_pop):
            return GLib.SOURCE_REMOVE
        if self._pop_win is None:
            self._build_popover()
        self._pop_win.present()
        GLib.idle_add(self._reveal_true)
        return GLib.SOURCE_REMOVE

    def _reveal_true(self):
        if self._revealer is not None:
            self._revealer.set_reveal_child(True)
        return GLib.SOURCE_REMOVE

    def _schedule_hide(self):
        if self._hide_timer is not None:
            GLib.source_remove(self._hide_timer)
        self._hide_timer = GLib.timeout_add(280, self._do_hide)

    def _do_hide(self):
        self._hide_timer = None
        if self._in_sensor or self._in_pop:
            return GLib.SOURCE_REMOVE
        if self._revealer is not None:
            self._revealer.set_reveal_child(False)
        self._unmap_timer = GLib.timeout_add(200, self._destroy_pop)
        return GLib.SOURCE_REMOVE

    def _destroy_pop(self):
        self._unmap_timer = None
        if not (self._in_sensor or self._in_pop) and self._pop_win is not None:
            self._pop_win.close()
            self._pop_win = None
            self._revealer = None
        return GLib.SOURCE_REMOVE

    def _on_open_app(self, *_args):
        subprocess.Popen(["niri", "msg", "action", "spawn", "--", "gnome-clocks"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._in_sensor = False
        self._in_pop = False
        self._cancel_timers()
        if self._revealer is not None:
            self._revealer.set_reveal_child(False)
        self._unmap_timer = GLib.timeout_add(200, self._destroy_pop)

    def demo_peek(self):
        self._in_pop = True
        self._show_pop()
        GLib.timeout_add(1600, self._end_demo)
        return GLib.SOURCE_CONTINUE

    def _end_demo(self):
        self._in_pop = False
        self._do_hide()
        return GLib.SOURCE_REMOVE


def main():
    app = ClockPopoverApp()

    def _sig(*_args):
        app.quit()
        return GLib.SOURCE_REMOVE

    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM, _sig)
    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGINT, _sig)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, app.demo_peek)
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
