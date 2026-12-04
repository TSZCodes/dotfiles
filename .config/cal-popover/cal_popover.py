#!/usr/bin/env python3
"""Interactive Obsidian Glass Calendar popover triggered by hovering Waybar's calendar icon."""

import calendar
import datetime
import os
import signal
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from eds_calendar import load_calendar_events

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")

from gi.repository import Gdk, GLib, Gtk, Gtk4LayerShell, Pango

WAYBAR_HIDDEN_FLAG = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "idle-widgets", "waybar.hidden")
CALENDAR_PATHS = [
    "~/.local/share/evolution/calendar",
    "~/.cache/evolution/calendar",
]

CSS = b"""
window#cal-sensor,
window#cal-popover-win {
  background: transparent;
  background-image: none;
  font-family: "JetBrainsMono Nerd Font Propo", "JetBrainsMono Nerd Font", monospace;
  color: #e6e4f2;
}

.cal-sensor-box {
  background-color: rgba(166, 158, 248, 0.01);
}

button:focus {
  outline: none;
  box-shadow: none;
}

.cal-card {
  background-color: rgba(15, 14, 23, 0.93);
  background-image: none;
  border: 1px solid rgba(255, 255, 255, 0.13);
  border-radius: 16px;
  padding: 16px 18px;
  margin: 0 12px 12px 10px;
  box-shadow: 0 14px 36px rgba(0, 0, 0, 0.52);
}

.cal-month {
  color: #b4befe;
  font-size: 14px;
  font-weight: 700;
}

.cal-year {
  color: #6f6d82;
  font-size: 13px;
  font-weight: 500;
}

.cal-rule {
  background-color: rgba(255, 255, 255, 0.08);
  min-height: 1px;
  margin-left: 8px;
  margin-right: 8px;
}

.cal-sep {
  background-color: rgba(255, 255, 255, 0.08);
  min-height: 1px;
  margin-top: 8px;
  margin-bottom: 8px;
}

button.cal-nav {
  background-color: transparent;
  background-image: none;
  border: none;
  box-shadow: none;
  color: #8f8ca6;
  min-width: 24px;
  min-height: 24px;
  padding: 0 4px;
  border-radius: 6px;
  font-size: 14px;
}

button.cal-nav:hover {
  background-color: rgba(255, 255, 255, 0.09);
  color: #f2f0fa;
}

.cal-wd {
  font-size: 11px;
  font-weight: 600;
  color: #6f6d82;
  margin-top: 6px;
  margin-bottom: 2px;
}

button.cal-day {
  background-color: transparent;
  background-image: none;
  border: 1px solid transparent;
  box-shadow: none;
  min-width: 34px;
  min-height: 30px;
  padding: 2px 0;
  border-radius: 8px;
  color: #dfddf0;
  font-size: 12px;
}

button.cal-day:hover {
  background-color: rgba(255, 255, 255, 0.08);
}

button.cal-day.other,
button.cal-day.other label {
  color: #464457;
}

button.cal-day.today {
  background-color: #b4befe;
  background-image: none;
  border-color: #b4befe;
}

button.cal-day.today,
button.cal-day.today label {
  color: #12111c;
  font-weight: 700;
}

button.cal-day.selected {
  border-color: rgba(180, 190, 254, 0.58);
  background-color: rgba(180, 190, 254, 0.14);
}

.cal-dot {
  font-size: 5px;
  color: #b4befe;
  margin-top: -3px;
}

.cal-dot.today {
  color: #12111c;
}

.cal-agenda-head {
  font-size: 11px;
  font-weight: 600;
  color: #7c7a91;
}

.cal-ev-bar {
  background-color: #a69ef8;
  min-width: 2px;
  border-radius: 2px;
  margin-right: 8px;
}

.cal-ev-title {
  font-size: 12px;
  color: #f2f0fa;
}

.cal-ev-time {
  font-size: 10px;
  color: #7c7a91;
}

.cal-empty {
  font-size: 11px;
  color: #5c5a6e;
}

button.cal-open-btn {
  background-color: rgba(255, 255, 255, 0.05);
  background-image: none;
  border: 1px solid rgba(255, 255, 255, 0.10);
  border-radius: 8px;
  color: #b4befe;
  font-size: 11px;
  padding: 4px 10px;
  min-height: 24px;
  box-shadow: none;
}

button.cal-open-btn:hover {
  background-color: rgba(166, 158, 248, 0.20);
  border-color: rgba(166, 158, 248, 0.50);
  color: #f2f0fa;
}
"""


def parse_ics_events():
    return load_calendar_events(CALENDAR_PATHS)


def launch_default_calendar():
    subprocess.Popen(
        ["sh", "-c", 'gtk-launch "$(xdg-mime query default text/calendar)"'],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


class CalPopoverApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="dev.tsz.cal_popover")
        self._in_sensor = False
        self._in_pop = False
        self._show_timer = None
        self._hide_timer = None
        self._unmap_timer = None
        self._pop_win = None
        self._revealer = None
        self._events = {}
        today = datetime.date.today()
        self._year = today.year
        self._month = today.month
        self._selected = today

    def do_activate(self):
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            css,
            Gtk.STYLE_PROVIDER_PRIORITY_USER,
        )

        # Invisible sensor overlaid directly on Waybar's clock#calendar (x=0..40, y=46..126)
        sensor = Gtk.ApplicationWindow(application=self)
        sensor.set_name("cal-sensor")
        sensor.set_decorated(False)
        sensor.set_default_size(40, 80)

        Gtk4LayerShell.init_for_window(sensor)
        Gtk4LayerShell.set_layer(sensor, Gtk4LayerShell.Layer.OVERLAY)
        Gtk4LayerShell.set_namespace(sensor, "cal-sensor")
        Gtk4LayerShell.set_exclusive_zone(sensor, -1)
        Gtk4LayerShell.set_keyboard_mode(sensor, Gtk4LayerShell.KeyboardMode.NONE)
        Gtk4LayerShell.set_anchor(sensor, Gtk4LayerShell.Edge.TOP, True)
        Gtk4LayerShell.set_anchor(sensor, Gtk4LayerShell.Edge.LEFT, True)
        Gtk4LayerShell.set_margin(sensor, Gtk4LayerShell.Edge.TOP, 46)

        sbox = Gtk.Box()
        sbox.add_css_class("cal-sensor-box")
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

    def _build_popover(self):
        today = datetime.date.today()
        self._year = today.year
        self._month = today.month
        self._selected = today
        self._events = parse_ics_events()

        pop = Gtk.ApplicationWindow(application=self)
        pop.set_name("cal-popover-win")
        pop.set_decorated(False)
        pop.set_default_size(356, 360)

        Gtk4LayerShell.init_for_window(pop)
        Gtk4LayerShell.set_layer(pop, Gtk4LayerShell.Layer.OVERLAY)
        Gtk4LayerShell.set_namespace(pop, "cal-popover")
        Gtk4LayerShell.set_exclusive_zone(pop, -1)
        Gtk4LayerShell.set_keyboard_mode(pop, Gtk4LayerShell.KeyboardMode.NONE)
        Gtk4LayerShell.set_anchor(pop, Gtk4LayerShell.Edge.TOP, True)
        Gtk4LayerShell.set_anchor(pop, Gtk4LayerShell.Edge.LEFT, True)
        Gtk4LayerShell.set_margin(pop, Gtk4LayerShell.Edge.TOP, 44)
        Gtk4LayerShell.set_margin(pop, Gtk4LayerShell.Edge.LEFT, 40)

        revealer = Gtk.Revealer()
        revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_RIGHT)
        revealer.set_transition_duration(180)
        revealer.set_reveal_child(False)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        card.add_css_class("cal-card")
        card.set_size_request(334, -1)

        # Header
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        hdr.set_valign(Gtk.Align.CENTER)
        self._month_lbl = Gtk.Label()
        self._month_lbl.add_css_class("cal-month")
        self._year_lbl = Gtk.Label()
        self._year_lbl.add_css_class("cal-year")
        rule = Gtk.Box()
        rule.add_css_class("cal-rule")
        rule.set_hexpand(True)
        rule.set_valign(Gtk.Align.CENTER)

        nav = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        b_prev = Gtk.Button(label="‹")
        b_prev.add_css_class("cal-nav")
        b_prev.connect("clicked", lambda *_: self._shift_month(-1))
        b_today = Gtk.Button(label="•")
        b_today.add_css_class("cal-nav")
        b_today.connect("clicked", lambda *_: self._reset_today())
        b_next = Gtk.Button(label="›")
        b_next.add_css_class("cal-nav")
        b_next.connect("clicked", lambda *_: self._shift_month(1))
        nav.append(b_prev)
        nav.append(b_today)
        nav.append(b_next)

        hdr.append(self._month_lbl)
        hdr.append(self._year_lbl)
        hdr.append(rule)
        hdr.append(nav)
        card.append(hdr)

        # Weekdays
        wd = Gtk.Grid()
        wd.set_column_homogeneous(True)
        for i, d in enumerate(["M", "T", "W", "T", "F", "S", "S"]):
            lb = Gtk.Label(label=d)
            lb.add_css_class("cal-wd")
            wd.attach(lb, i, 0, 1, 1)
        card.append(wd)

        # Days grid
        self._days_grid = Gtk.Grid()
        self._days_grid.set_column_homogeneous(True)
        self._days_grid.set_row_spacing(2)
        self._days_grid.set_column_spacing(3)
        card.append(self._days_grid)

        sep = Gtk.Box()
        sep.add_css_class("cal-sep")
        card.append(sep)

        # Agenda header + Open Calendar button
        ag_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        ag_hdr.set_valign(Gtk.Align.CENTER)
        self._agenda_lbl = Gtk.Label(label="Today")
        self._agenda_lbl.add_css_class("cal-agenda-head")
        self._agenda_lbl.set_hexpand(True)
        self._agenda_lbl.set_halign(Gtk.Align.START)

        open_btn = Gtk.Button(label="Open App 󰏌")
        open_btn.add_css_class("cal-open-btn")
        open_btn.connect("clicked", self._on_open_app)

        ag_hdr.append(self._agenda_lbl)
        ag_hdr.append(open_btn)
        card.append(ag_hdr)

        self._agenda_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        self._agenda_box.set_margin_top(4)
        card.append(self._agenda_box)

        revealer.set_child(card)

        pmotion = Gtk.EventControllerMotion()
        pmotion.connect("enter", self._on_pop_enter)
        pmotion.connect("leave", self._on_pop_leave)
        pop.add_controller(pmotion)

        pop.set_child(revealer)
        self._pop_win = pop
        self._revealer = revealer
        self._render_calendar()

    def _shift_month(self, delta):
        m = self._month + delta
        y = self._year
        if m < 1:
            m, y = 12, y - 1
        elif m > 12:
            m, y = 1, y + 1
        self._month, self._year = m, y
        self._render_calendar()

    def _reset_today(self):
        t = datetime.date.today()
        self._year, self._month, self._selected = t.year, t.month, t
        self._render_calendar()

    def _select_day(self, day):
        self._selected = day
        if day.year != self._year or day.month != self._month:
            self._year, self._month = day.year, day.month
        self._render_calendar()

    def _render_calendar(self):
        self._month_lbl.set_text(calendar.month_name[self._month])
        self._year_lbl.set_text(f" {self._year}")

        c = self._days_grid.get_first_child()
        while c:
            nxt = c.get_next_sibling()
            self._days_grid.remove(c)
            c = nxt

        today = datetime.date.today()
        cal = calendar.Calendar(firstweekday=0)
        weeks = cal.monthdatescalendar(self._year, self._month)
        while len(weeks) < 6:
            last = weeks[-1][-1]
            weeks.append([last + datetime.timedelta(days=i + 1) for i in range(7)])

        for r, week in enumerate(weeks[:6]):
            for col, d in enumerate(week):
                box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
                box.set_halign(Gtk.Align.CENTER)
                box.set_valign(Gtk.Align.CENTER)
                box.append(Gtk.Label(label=str(d.day)))

                if d in self._events:
                    dot = Gtk.Label(label="●")
                    dot.add_css_class("cal-dot")
                    if d == today:
                        dot.add_css_class("today")
                    box.append(dot)

                btn = Gtk.Button()
                btn.set_child(box)
                btn.add_css_class("cal-day")
                if d.month != self._month:
                    btn.add_css_class("other")
                if d == today:
                    btn.add_css_class("today")
                elif d == self._selected:
                    btn.add_css_class("selected")
                btn.connect("clicked", lambda _b, day=d: self._select_day(day))
                self._days_grid.attach(btn, col, r, 1, 1)

        # Render agenda
        c = self._agenda_box.get_first_child()
        while c:
            nxt = c.get_next_sibling()
            self._agenda_box.remove(c)
            c = nxt

        self._agenda_lbl.set_text("Today" if self._selected == today else self._selected.strftime("%a, %d %b"))
        evs = self._events.get(self._selected, [])
        if not evs:
            empty = Gtk.Label(label="No scheduled events")
            empty.add_css_class("cal-empty")
            empty.set_halign(Gtk.Align.START)
            self._agenda_box.append(empty)
        else:
            for t_str, summary in evs[:3]:
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
                bar = Gtk.Box()
                bar.add_css_class("cal-ev-bar")
                row.append(bar)
                tc = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
                l1 = Gtk.Label(label=summary)
                l1.add_css_class("cal-ev-title")
                l1.set_halign(Gtk.Align.START)
                l1.set_ellipsize(Pango.EllipsizeMode.END)
                l2 = Gtk.Label(label=t_str)
                l2.add_css_class("cal-ev-time")
                l2.set_halign(Gtk.Align.START)
                tc.append(l1)
                tc.append(l2)
                row.append(tc)
                self._agenda_box.append(row)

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
        launch_default_calendar()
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
    app = CalPopoverApp()

    def _sig(*_args):
        app.quit()
        return GLib.SOURCE_REMOVE

    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM, _sig)
    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGINT, _sig)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, app.demo_peek)
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
