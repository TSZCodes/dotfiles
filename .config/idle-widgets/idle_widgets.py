#!/usr/bin/env python3
"""Idle Widgets — hyprwidgets/zunder-inspired fullscreen layer-shell widget screen for Niri."""

import atexit
import calendar
import datetime
import glob
import json
import math
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")

from gi.repository import Gdk, GLib, Gtk, Gtk4LayerShell, Pango

CONFIG_DIR = os.path.expanduser("~/.config/idle-widgets")
CACHE_DIR = os.path.expanduser("~/.cache/idle-widgets")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
STYLE_PATH = os.path.join(CONFIG_DIR, "style.css")
WEATHER_CACHE_PATH = os.path.join(CACHE_DIR, "weather.json")


def load_config():
    defaults = {
        "location": "",
        "latitude": None,
        "longitude": None,
        "temp_unit": "C",
        "cava_bars": 32,
        "calendar_paths": [
            "~/.local/share/evolution/calendar",
            "~/.cache/evolution/calendar",
        ],
    }
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            defaults.update(data)
    except Exception:
        pass
    return defaults


# ---------------------------------------------------------------------------
# Weather (Open-Meteo + IP Geolocation, no API key required)
# ---------------------------------------------------------------------------

WMO_CODES = {
    0: ("󰖙", "Clear"),
    1: ("󰖕", "Mostly Clear"),
    2: ("󰖕", "Partly Cloudy"),
    3: ("󰖐", "Cloudy"),
    45: ("󰖑", "Foggy"),
    48: ("󰖑", "Rime Fog"),
    51: ("󰖗", "Light Drizzle"),
    53: ("󰖗", "Drizzle"),
    55: ("󰖗", "Heavy Drizzle"),
    56: ("󰙿", "Freezing Drizzle"),
    57: ("󰙿", "Freezing Drizzle"),
    61: ("󰖗", "Light Rain"),
    63: ("󰖖", "Rain"),
    65: ("󰖖", "Heavy Rain"),
    66: ("󰙿", "Freezing Rain"),
    67: ("󰙿", "Freezing Rain"),
    71: ("󰖘", "Light Snow"),
    73: ("󰖘", "Snow"),
    75: ("󰼶", "Heavy Snow"),
    77: ("󰖘", "Snow Grains"),
    80: ("󰖗", "Showers"),
    81: ("󰖖", "Rain Showers"),
    82: ("󰖖", "Heavy Showers"),
    85: ("󰖘", "Snow Showers"),
    86: ("󰼶", "Heavy Snow"),
    95: ("󰖓", "Thunderstorm"),
    96: ("󰙾", "T-Storm Hail"),
    99: ("󰙾", "Heavy T-Storm"),
}


def fetch_json(url, timeout=6):
    req = urllib.request.Request(url, headers={"User-Agent": "idle-widgets/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_weather_data(cfg):
    os.makedirs(CACHE_DIR, exist_ok=True)
    # Use cache if fresher than 15 minutes
    try:
        if os.path.exists(WEATHER_CACHE_PATH):
            with open(WEATHER_CACHE_PATH, "r", encoding="utf-8") as f:
                cached = json.load(f)
            if time.time() - cached.get("ts", 0) < 900:
                return cached
    except Exception:
        pass

    lat = cfg.get("latitude")
    lon = cfg.get("longitude")
    city = cfg.get("location") or ""

    if lat is None or lon is None:
        if city:
            geo = fetch_json(
                f"https://geocoding-api.open-meteo.com/v1/search?name={urllib.parse.quote(city)}&count=1"
            )
            results = geo.get("results") or []
            if results:
                lat = results[0]["latitude"]
                lon = results[0]["longitude"]
                city = results[0].get("name", city)
        if lat is None or lon is None:
            try:
                ipinfo = fetch_json("http://ip-api.com/json/?fields=city,lat,lon")
                lat = ipinfo.get("lat")
                lon = ipinfo.get("lon")
                city = city or ipinfo.get("city", "Local")
            except Exception:
                ipinfo = fetch_json("https://ipwho.is/")
                lat = ipinfo.get("latitude")
                lon = ipinfo.get("longitude")
                city = city or ipinfo.get("city", "Local")

    unit = "fahrenheit" if str(cfg.get("temp_unit", "C")).upper() == "F" else "celsius"
    url = (
        f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
        f"&current=temperature_2m,weather_code"
        f"&hourly=temperature_2m,weather_code"
        f"&daily=temperature_2m_max,temperature_2m_min"
        f"&temperature_unit={unit}&timezone=auto&forecast_days=2"
    )
    data = fetch_json(url)
    cur = data.get("current", {})
    daily = data.get("daily", {})
    hourly = data.get("hourly", {})

    now_dt = datetime.datetime.now()
    now_hour_str = now_dt.strftime("%Y-%m-%dT%H:00")
    h_times = hourly.get("time", [])
    h_temps = hourly.get("temperature_2m", [])

    start_idx = 0
    for idx, t in enumerate(h_times):
        if t >= now_hour_str:
            start_idx = idx + 1
            break

    next_hours = []
    for i in range(start_idx, min(start_idx + 3, len(h_times))):
        hh = h_times[i][11:13]
        next_hours.append((hh, round(h_temps[i])))

    code = int(cur.get("weather_code", 0))
    icon, desc = WMO_CODES.get(code, ("󰖐", "Cloudy"))

    result = {
        "ts": time.time(),
        "city": city or "Local",
        "temp": round(cur.get("temperature_2m", 0)),
        "high": round((daily.get("temperature_2m_max") or [0])[0]),
        "low": round((daily.get("temperature_2m_min") or [0])[0]),
        "icon": icon,
        "desc": desc,
        "hourly": next_hours,
    }
    try:
        with open(WEATHER_CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(result, f)
    except Exception:
        pass
    return result


# ---------------------------------------------------------------------------
# ICS Calendar Parser (reads local GNOME / Evolution calendars)
# ---------------------------------------------------------------------------

def parse_ics_events(calendar_paths):
    """Return dict mapping datetime.date -> list of (time_str, summary) from .ics + EDS cache.db."""
    helper_dir = os.path.expanduser("~/.config/cal-popover")
    if helper_dir not in sys.path:
        sys.path.insert(0, helper_dir)
    from eds_calendar import load_calendar_events
    return load_calendar_events(calendar_paths)


# ---------------------------------------------------------------------------
# System Stats Reader (CPU, Memory, Battery, Temp, Uptime, Power)
# ---------------------------------------------------------------------------

class SystemStats:
    def __init__(self):
        self._prev_total = 0
        self._prev_idle = 0
        self.cpu_pct = 0.0
        self.cpu_ghz = 0.0
        self.mem_pct = 0.0
        self.mem_used_gb = 0.0
        self.mem_total_gb = 0.0
        self.bat_pct = 0.0
        self.bat_status = "Unknown"
        self.bat_sub = ""
        self.power_w = 0.0
        self.temp_c = 0
        self.uptime_str = ""
        self._bat_dir = self._find_battery()
        self._temp_path = self._find_temp()
        self.sample()

    @staticmethod
    def _find_battery():
        for p in sorted(glob.glob("/sys/class/power_supply/BAT*")):
            if os.path.isdir(p):
                return p
        return None

    @staticmethod
    def _find_temp():
        preferred = ("x86_pkg_temp", "TCPU", "k10temp", "coretemp")
        zones = sorted(glob.glob("/sys/class/thermal/thermal_zone*"))
        for want in preferred:
            for z in zones:
                try:
                    t = open(os.path.join(z, "type")).read().strip()
                    if t == want:
                        return os.path.join(z, "temp")
                except Exception:
                    pass
        if zones:
            return os.path.join(zones[0], "temp")
        return None

    def sample(self):
        # CPU %
        try:
            with open("/proc/stat") as f:
                parts = f.readline().split()[1:]
            vals = [int(x) for x in parts]
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
            total = sum(vals)
            dt = total - self._prev_total
            di = idle - self._prev_idle
            if dt > 0 and self._prev_total > 0:
                self.cpu_pct = max(0.0, min(100.0, 100.0 * (dt - di) / dt))
            self._prev_total = total
            self._prev_idle = idle
        except Exception:
            pass

        # CPU avg GHz
        try:
            freqs = []
            for p in glob.glob("/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq"):
                freqs.append(int(open(p).read().strip()))
            if freqs:
                self.cpu_ghz = (sum(freqs) / len(freqs)) / 1_000_000.0
        except Exception:
            pass

        # Memory
        try:
            info = {}
            with open("/proc/meminfo") as f:
                for line in f:
                    k, v = line.split(":", 1)
                    info[k] = int(v.strip().split()[0])
            total_kb = info.get("MemTotal", 1)
            avail_kb = info.get("MemAvailable", info.get("MemFree", 0))
            used_kb = max(0, total_kb - avail_kb)
            self.mem_pct = 100.0 * used_kb / total_kb
            self.mem_used_gb = used_kb / (1024.0 * 1024.0)
            self.mem_total_gb = total_kb / (1024.0 * 1024.0)
        except Exception:
            pass

        # Battery
        if self._bat_dir:
            def _read_int(name):
                p = os.path.join(self._bat_dir, name)
                return int(open(p).read().strip()) if os.path.exists(p) else None

            try:
                self.bat_status = open(os.path.join(self._bat_dir, "status")).read().strip()
            except Exception:
                self.bat_status = "Unknown"
            cap = _read_int("capacity")
            if cap is not None:
                self.bat_pct = float(cap)
            pw = _read_int("power_now")
            en = _read_int("energy_now")
            ef = _read_int("energy_full")
            if pw is not None:
                self.power_w = pw / 1_000_000.0
            if self.bat_status == "Full":
                self.bat_sub = "Full"
            elif self.bat_status == "Charging":
                if pw and pw > 0 and en is not None and ef is not None and ef > en:
                    hrs = (ef - en) / pw
                    h, m = int(hrs), int((hrs - int(hrs)) * 60)
                    self.bat_sub = f"+{h}h{m:02d}m"
                else:
                    self.bat_sub = "Charging"
            elif self.bat_status == "Discharging":
                if pw and pw > 0 and en is not None:
                    hrs = en / pw
                    h, m = int(hrs), int((hrs - int(hrs)) * 60)
                    self.bat_sub = f"{h}h{m:02d}m left"
                else:
                    self.bat_sub = "Discharging"
            else:
                self.bat_sub = self.bat_status

        # Temp
        if self._temp_path:
            try:
                self.temp_c = int(open(self._temp_path).read().strip()) // 1000
            except Exception:
                pass

        # Uptime
        try:
            up_sec = int(float(open("/proc/uptime").read().split()[0]))
            h = up_sec // 3600
            m = (up_sec % 3600) // 60
            self.uptime_str = f"{h}h{m:02d}m" if h > 0 else f"{m}m"
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Cava Reader Thread
# ---------------------------------------------------------------------------

class CavaRunner:
    def __init__(self, num_bars=32):
        self.num_bars = num_bars
        self.target_bars = [0.0] * num_bars
        self.smooth_bars = [0.0] * num_bars
        self.peaks = [0.0] * num_bars
        self._proc = None
        self._cfg_file = None
        self._stop_evt = threading.Event()
        self._lock = threading.Lock()
        self._thread = None

    def start(self):
        cfg_text = f"""[general]
framerate = 60
bars = {self.num_bars}
autosens = 1
sensitivity = 100

[input]
method = pipewire
source = auto

[output]
method = raw
raw_target = /dev/stdout
data_format = ascii
ascii_max_range = 1000
bar_delimiter = 59
frame_delimiter = 10

[smoothing]
monstercat = 1
waves = 0
noise_reduction = 72
"""
        tf = tempfile.NamedTemporaryFile("w", prefix="idle_widgets_cava_", suffix=".conf", delete=False)
        tf.write(cfg_text)
        tf.close()
        self._cfg_file = tf.name

        try:
            self._proc = subprocess.Popen(
                ["cava", "-p", self._cfg_file],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
        except Exception:
            self._proc = None
            return

        self._thread = threading.Thread(target=self._reader_loop, daemon=True)
        self._thread.start()

    def _reader_loop(self):
        if not self._proc or not self._proc.stdout:
            return
        for line in self._proc.stdout:
            if self._stop_evt.is_set():
                break
            parts = line.strip().strip(";").split(";")
            if len(parts) < self.num_bars:
                continue
            vals = []
            for p in parts[: self.num_bars]:
                try:
                    vals.append(min(1.0, max(0.0, int(p) / 1000.0)))
                except ValueError:
                    vals.append(0.0)
            with self._lock:
                self.target_bars = vals

    def step(self):
        with self._lock:
            targets = list(self.target_bars)
        active = False
        for i in range(self.num_bars):
            t = targets[i]
            s = self.smooth_bars[i]
            # Crisp attack, silky decay
            if t > s:
                s = s + (t - s) * 0.45
            else:
                s = s + (t - s) * 0.22
            if s < 0.002:
                s = 0.0
            else:
                active = True
            self.smooth_bars[i] = s
            if s > self.peaks[i]:
                self.peaks[i] = s
            else:
                self.peaks[i] = max(s, self.peaks[i] - 0.012)
        return self.smooth_bars, self.peaks, active

    def stop(self):
        self._stop_evt.set()
        if self._proc:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=0.5)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
        if self._cfg_file and os.path.exists(self._cfg_file):
            try:
                os.unlink(self._cfg_file)
            except Exception:
                pass
            self._cfg_file = None


# ---------------------------------------------------------------------------
# Reusable Cairo Drawing Widgets
# ---------------------------------------------------------------------------

def make_card_header(title_text, right_widget, sub_text=None):
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
    row.set_valign(Gtk.Align.CENTER)

    title = Gtk.Label(label=title_text)
    title.add_css_class("card-header-title")
    row.append(title)

    if sub_text is not None:
        sub = Gtk.Label(label=f" {sub_text}")
        sub.add_css_class("card-header-sub")
        row.append(sub)
    else:
        sub = None

    rule = Gtk.Box()
    rule.add_css_class("header-rule")
    rule.set_hexpand(True)
    rule.set_valign(Gtk.Align.CENTER)
    row.append(rule)

    row.append(right_widget)
    return row, title, sub


class ProgressBarDraw(Gtk.DrawingArea):
    def __init__(self):
        super().__init__()
        self.fraction = 0.0
        self.set_size_request(-1, 6)
        self.set_draw_func(self._draw)

    def set_fraction(self, val):
        self.fraction = max(0.0, min(1.0, val))
        self.queue_draw()

    def _draw(self, area, cr, width, height):
        r = height / 2.0
        # Track
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.10)
        self._rounded_rect(cr, 0, 0, width, height, r)
        cr.fill()

        # Fill
        fw = max(height, width * self.fraction)
        cr.set_source_rgba(0.706, 0.745, 0.996, 0.95)  # #b4befe
        self._rounded_rect(cr, 0, 0, fw, height, r)
        cr.fill()

    @staticmethod
    def _rounded_rect(cr, x, y, w, h, r):
        r = min(r, w / 2.0, h / 2.0)
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()


class RingGauge(Gtk.DrawingArea):
    def __init__(self, color_rgb=(0.651, 0.890, 0.631)):
        super().__init__()
        self.value = 0.0  # 0..100
        self.text = "0%"
        self.color_rgb = color_rgb
        self.set_size_request(90, 90)
        self.set_halign(Gtk.Align.CENTER)
        self.set_draw_func(self._draw)

    def update(self, pct, text=None, color_rgb=None):
        self.value = max(0.0, min(100.0, pct))
        self.text = text if text is not None else f"{round(self.value)}%"
        if color_rgb is not None:
            self.color_rgb = color_rgb
        self.queue_draw()

    def _draw(self, area, cr, width, height):
        cx, cy = width / 2.0, height / 2.0
        line_w = 7.5
        radius = min(width, height) / 2.0 - line_w / 2.0 - 2.0

        # Background track circle
        cr.set_line_width(line_w)
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.09)
        cr.arc(cx, cy, radius, 0, 2 * math.pi)
        cr.stroke()

        # Progress arc starting at 12 o'clock
        if self.value > 0.5:
            start_angle = -math.pi / 2.0
            end_angle = start_angle + (2.0 * math.pi * (self.value / 100.0))
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.set_line_width(line_w)
            r, g, b = self.color_rgb
            cr.set_source_rgba(r, g, b, 0.96)
            cr.arc(cx, cy, radius, start_angle, end_angle)
            cr.stroke()

        # Center text
        cr.select_font_face("JetBrainsMono Nerd Font Propo", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(16.0)
        ext = cr.text_extents(self.text)
        cr.set_source_rgba(0.94, 0.93, 0.98, 0.96)
        cr.move_to(cx - ext.width / 2.0 - ext.x_bearing, cy - ext.height / 2.0 - ext.y_bearing)
        cr.show_text(self.text)


class CavaCanvas(Gtk.DrawingArea):
    def __init__(self, cava_runner):
        super().__init__()
        self.cava = cava_runner
        self._phase = 0.0
        self.set_vexpand(True)
        self.set_hexpand(True)
        self.set_size_request(380, 210)
        self.set_draw_func(self._draw)

    def tick(self):
        self._phase += 0.045
        self.queue_draw()
        return True

    def _draw(self, area, cr, width, height):
        bars, peaks, active = self.cava.step()
        n = len(bars)
        if n == 0 or width <= 10 or height <= 10:
            return

        pad_x = 4.0
        pad_top = 12.0
        pad_bot = 10.0
        usable_w = width - pad_x * 2
        usable_h = height - pad_top - pad_bot
        gap = 5.0
        bar_w = max(3.0, (usable_w - gap * (n - 1)) / n)
        total_w = n * bar_w + (n - 1) * gap
        start_x = (width - total_w) / 2.0
        base_y = height - pad_bot

        # Subtle horizontal guide lines
        cr.set_line_width(1.0)
        for frac in (0.25, 0.5, 0.75):
            gy = base_y - usable_h * frac
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.035)
            cr.move_to(start_x, gy)
            cr.line_to(start_x + total_w, gy)
            cr.stroke()

        # Vertical gradient (violet bottom -> lavender top)
        grad = cairo.LinearGradient(0, base_y, 0, pad_top)
        grad.add_color_stop_rgba(0.0, 0.510, 0.322, 0.961, 0.78)  # #8252f5
        grad.add_color_stop_rgba(0.55, 0.706, 0.745, 0.996, 0.92)  # #b4befe
        grad.add_color_stop_rgba(1.0, 0.855, 0.878, 1.000, 0.98)

        for i in range(n):
            v = bars[i]
            if not active:
                # Subtle calm idle wave so the card feels alive even in silence
                wave = 0.028 + 0.018 * math.sin(self._phase + i * 0.32)
                bh = max(4.0, usable_h * wave)
                x = start_x + i * (bar_w + gap)
                y = base_y - bh
                cr.set_source_rgba(0.706, 0.745, 0.996, 0.24)
                self._rounded_bar(cr, x, y, bar_w, bh, bar_w / 2.0)
                cr.fill()
            else:
                bh = max(4.0, usable_h * v)
                x = start_x + i * (bar_w + gap)
                y = base_y - bh
                cr.set_source(grad)
                self._rounded_bar(cr, x, y, bar_w, bh, min(bar_w / 2.0, 4.0))
                cr.fill()

                # Subtle peak cap dot
                pk = peaks[i]
                if pk > v + 0.03 and pk > 0.08:
                    py = base_y - usable_h * pk - 3.0
                    cr.set_source_rgba(0.86, 0.88, 1.0, 0.55)
                    self._rounded_bar(cr, x, py, bar_w, 2.5, 1.25)
                    cr.fill()

    @staticmethod
    def _rounded_bar(cr, x, y, w, h, r):
        r = min(r, w / 2.0, h / 2.0)
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()


# ---------------------------------------------------------------------------
# Main Widget Application
# ---------------------------------------------------------------------------

class IdleWidgetsApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="dev.tsz.idle_widgets")
        self.cfg = load_config()
        self.stats = SystemStats()
        self.cava = CavaRunner(num_bars=int(self.cfg.get("cava_bars", 32)))
        self.events = parse_ics_events(self.cfg.get("calendar_paths", []))
        today = datetime.date.today()
        self.cal_year = today.year
        self.cal_month = today.month
        self.cal_selected = today
        self.win = None

    def do_activate(self):
        if self.win:
            self.win.present()
            return

        # Load CSS
        css = Gtk.CssProvider()
        css.load_from_path(STYLE_PATH)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            css,
            Gtk.STYLE_PROVIDER_PRIORITY_USER,
        )

        win = Gtk.ApplicationWindow(application=self)
        win.set_name("idle-widgets-window")
        win.set_decorated(False)
        self.win = win

        # Configure GTK4 Layer Shell (fullscreen overlay with Niri background blur)
        Gtk4LayerShell.init_for_window(win)
        Gtk4LayerShell.set_layer(win, Gtk4LayerShell.Layer.OVERLAY)
        Gtk4LayerShell.set_namespace(win, "idle-widgets")
        Gtk4LayerShell.set_exclusive_zone(win, -1)
        Gtk4LayerShell.set_keyboard_mode(win, Gtk4LayerShell.KeyboardMode.EXCLUSIVE)
        for edge in (
            Gtk4LayerShell.Edge.TOP,
            Gtk4LayerShell.Edge.BOTTOM,
            Gtk4LayerShell.Edge.LEFT,
            Gtk4LayerShell.Edge.RIGHT,
        ):
            Gtk4LayerShell.set_anchor(win, edge, True)

        # Escape key closes overlay
        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        win.add_controller(key_ctrl)

        # Centered Bento Grid
        root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=18)
        root.add_css_class("bento-grid")
        root.set_halign(Gtk.Align.CENTER)
        root.set_valign(Gtk.Align.CENTER)

        # Left Column (448px): [Clock | Weather] over [Calendar]
        left_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        left_col.set_size_request(448, -1)

        top_left_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=18)
        top_left_row.set_homogeneous(True)
        top_left_row.append(self._build_clock_card())
        top_left_row.append(self._build_weather_card())
        left_col.append(top_left_row)

        left_col.append(self._build_calendar_card())

        # Right Column (448px): [Cava + Now Playing] over [CPU / Memory / Battery]
        right_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        right_col.set_size_request(448, -1)
        right_col.append(self._build_cava_card())
        right_col.append(self._build_system_card())

        root.append(left_col)
        root.append(right_col)
        win.set_child(root)

        # Start cava and periodic timers
        self.cava.start()
        atexit.register(self.cava.stop)
        win.connect("close-request", self._on_close)

        self._update_clock()
        self._update_system()
        self._fetch_weather_async()
        self._update_media_async()

        GLib.timeout_add(1000, self._update_clock)
        GLib.timeout_add(1500, self._update_system)
        GLib.timeout_add(2000, self._update_media_async)
        GLib.timeout_add(16, self.cava_canvas.tick)

        win.present()

    def _on_key_pressed(self, controller, keyval, keycode, state):
        if keyval == Gdk.KEY_Escape:
            self.shutdown_clean()
            return True
        return False

    def _on_close(self, *_args):
        self.cava.stop()
        return False

    def shutdown_clean(self):
        self.cava.stop()
        if self.win:
            self.win.close()
        self.quit()

    # ------------------------------------------------------------------
    # Card 1: Clock
    # ------------------------------------------------------------------

    def _build_clock_card(self):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        card.add_css_class("card")
        card.set_size_request(215, 215)

        self.clock_week_lbl = Gtk.Label(label="w00")
        self.clock_week_lbl.add_css_class("card-header-meta")
        hdr, self.clock_day_lbl, _ = make_card_header("Monday", self.clock_week_lbl)
        card.append(hdr)

        spacer_top = Gtk.Box()
        spacer_top.set_vexpand(True)
        card.append(spacer_top)

        self.clock_time_lbl = Gtk.Label(label="00:00")
        self.clock_time_lbl.add_css_class("clock-time")
        self.clock_time_lbl.set_halign(Gtk.Align.START)
        card.append(self.clock_time_lbl)

        self.clock_date_lbl = Gtk.Label(label="1 January")
        self.clock_date_lbl.add_css_class("clock-date")
        self.clock_date_lbl.set_halign(Gtk.Align.START)
        card.append(self.clock_date_lbl)

        spacer_bot = Gtk.Box()
        spacer_bot.set_vexpand(True)
        card.append(spacer_bot)

        self.day_progress = ProgressBarDraw()
        card.append(self.day_progress)
        return card

    def _update_clock(self):
        now = datetime.datetime.now()
        self.clock_day_lbl.set_text(now.strftime("%A"))
        self.clock_week_lbl.set_text(f"w{now.isocalendar()[1]:02d}")
        self.clock_time_lbl.set_text(now.strftime("%H:%M"))
        self.clock_date_lbl.set_text(f"{now.day} {now.strftime('%B')}")
        secs = now.hour * 3600 + now.minute * 60 + now.second
        self.day_progress.set_fraction(secs / 86400.0)
        return True

    # ------------------------------------------------------------------
    # Card 2: Weather
    # ------------------------------------------------------------------

    def _build_weather_card(self):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        card.add_css_class("card")
        card.set_size_request(215, 215)

        self.weather_hl_lbl = Gtk.Label(label="↑--° ↓--°")
        self.weather_hl_lbl.add_css_class("card-header-meta")
        hdr, self.weather_city_lbl, _ = make_card_header("Weather", self.weather_hl_lbl)
        card.append(hdr)

        spacer1 = Gtk.Box()
        spacer1.set_vexpand(True)
        card.append(spacer1)

        self.weather_temp_lbl = Gtk.Label(label="--°")
        self.weather_temp_lbl.add_css_class("weather-temp")
        self.weather_temp_lbl.set_halign(Gtk.Align.START)
        card.append(self.weather_temp_lbl)

        cond_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cond_row.set_margin_top(2)
        self.weather_icon_lbl = Gtk.Label(label="󰖐")
        self.weather_icon_lbl.add_css_class("weather-cond-icon")
        self.weather_desc_lbl = Gtk.Label(label="Loading...")
        self.weather_desc_lbl.add_css_class("weather-cond-text")
        self.weather_desc_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        cond_row.append(self.weather_icon_lbl)
        cond_row.append(self.weather_desc_lbl)
        card.append(cond_row)

        spacer2 = Gtk.Box()
        spacer2.set_vexpand(True)
        card.append(spacer2)

        self.weather_hourly_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        self.weather_hour_cols = []
        for _ in range(3):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            hl = Gtk.Label(label="--")
            hl.add_css_class("weather-hour-label")
            hl.set_halign(Gtk.Align.START)
            ht = Gtk.Label(label="--°")
            ht.add_css_class("weather-hour-temp")
            ht.set_halign(Gtk.Align.START)
            col.append(hl)
            col.append(ht)
            self.weather_hourly_box.append(col)
            self.weather_hour_cols.append((hl, ht))
        card.append(self.weather_hourly_box)
        return card

    def _fetch_weather_async(self):
        def worker():
            try:
                data = get_weather_data(self.cfg)
                GLib.idle_add(self._apply_weather, data)
            except Exception:
                GLib.idle_add(self._apply_weather, None)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_weather(self, data):
        if not data:
            self.weather_desc_lbl.set_text("Offline")
            return False
        self.weather_city_lbl.set_text(data["city"][:12])
        self.weather_hl_lbl.set_text(f"↑{data['high']}° ↓{data['low']}°")
        self.weather_temp_lbl.set_text(f"{data['temp']}°")
        self.weather_icon_lbl.set_text(data["icon"])
        self.weather_desc_lbl.set_text(data["desc"])
        for i, (hl, ht) in enumerate(self.weather_hour_cols):
            if i < len(data.get("hourly", [])):
                hr, tmp = data["hourly"][i]
                hl.set_text(hr)
                ht.set_text(f"{tmp}°")
        return False

    # ------------------------------------------------------------------
    # Card 3: Calendar
    # ------------------------------------------------------------------

    def _build_calendar_card(self):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.add_css_class("card")
        card.set_size_request(448, 392)

        nav = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        btn_prev = Gtk.Button(label="‹")
        btn_prev.add_css_class("cal-nav-btn")
        btn_prev.connect("clicked", lambda *_: self._shift_month(-1))
        btn_today = Gtk.Button(label="•")
        btn_today.add_css_class("cal-nav-btn")
        btn_today.connect("clicked", lambda *_: self._reset_month())
        btn_next = Gtk.Button(label="›")
        btn_next.add_css_class("cal-nav-btn")
        btn_next.connect("clicked", lambda *_: self._shift_month(1))
        nav.append(btn_prev)
        nav.append(btn_today)
        nav.append(btn_next)

        hdr, self.cal_month_lbl, self.cal_year_lbl = make_card_header(
            calendar.month_name[self.cal_month], nav, sub_text=str(self.cal_year)
        )
        card.append(hdr)

        # Weekday headers
        wd_grid = Gtk.Grid()
        wd_grid.set_column_homogeneous(True)
        wd_grid.set_margin_top(6)
        for i, d in enumerate(["M", "T", "W", "T", "F", "S", "S"]):
            lbl = Gtk.Label(label=d)
            lbl.add_css_class("cal-weekday")
            wd_grid.attach(lbl, i, 0, 1, 1)
        card.append(wd_grid)

        self.cal_days_grid = Gtk.Grid()
        self.cal_days_grid.set_column_homogeneous(True)
        self.cal_days_grid.set_row_spacing(2)
        self.cal_days_grid.set_column_spacing(4)
        card.append(self.cal_days_grid)

        sep = Gtk.Box()
        sep.add_css_class("section-rule")
        card.append(sep)

        self.cal_events_heading = Gtk.Label(label="Today")
        self.cal_events_heading.add_css_class("cal-events-heading")
        self.cal_events_heading.set_halign(Gtk.Align.START)
        card.append(self.cal_events_heading)

        self.cal_events_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.cal_events_box.set_vexpand(True)
        card.append(self.cal_events_box)

        self._render_calendar()
        return card

    def _shift_month(self, delta):
        m = self.cal_month + delta
        y = self.cal_year
        if m < 1:
            m = 12
            y -= 1
        elif m > 12:
            m = 1
            y += 1
        self.cal_month = m
        self.cal_year = y
        self._render_calendar()

    def _reset_month(self):
        today = datetime.date.today()
        self.cal_year = today.year
        self.cal_month = today.month
        self.cal_selected = today
        self._render_calendar()

    def _select_day(self, d):
        self.cal_selected = d
        if d.year != self.cal_year or d.month != self.cal_month:
            self.cal_year = d.year
            self.cal_month = d.month
        self._render_calendar()

    def _render_calendar(self):
        self.cal_month_lbl.set_text(calendar.month_name[self.cal_month])
        self.cal_year_lbl.set_text(f" {self.cal_year}")

        child = self.cal_days_grid.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.cal_days_grid.remove(child)
            child = nxt

        today = datetime.date.today()
        cal = calendar.Calendar(firstweekday=0)
        weeks = cal.monthdatescalendar(self.cal_year, self.cal_month)
        # Ensure 6 rows for consistent height
        while len(weeks) < 6:
            last = weeks[-1][-1]
            weeks.append([last + datetime.timedelta(days=i + 1) for i in range(7)])

        for r, week in enumerate(weeks[:6]):
            for c, d in enumerate(week):
                box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
                box.set_halign(Gtk.Align.CENTER)
                box.set_valign(Gtk.Align.CENTER)

                num_lbl = Gtk.Label(label=str(d.day))
                box.append(num_lbl)

                if d in self.events:
                    dot = Gtk.Label(label="●")
                    dot.add_css_class("cal-event-dot")
                    if d == today:
                        dot.add_css_class("cal-event-dot-today")
                    box.append(dot)

                btn = Gtk.Button()
                btn.set_child(box)
                btn.add_css_class("cal-day-btn")
                if d.month != self.cal_month:
                    btn.add_css_class("cal-day-other")
                if d == today:
                    btn.add_css_class("cal-day-today")
                elif d == self.cal_selected:
                    btn.add_css_class("cal-day-selected")

                btn.connect("clicked", lambda _b, day=d: self._select_day(day))
                self.cal_days_grid.attach(btn, c, r, 1, 1)

        # Render selected day's events
        c = self.cal_events_box.get_first_child()
        while c:
            nxt = c.get_next_sibling()
            self.cal_events_box.remove(c)
            c = nxt

        if self.cal_selected == today:
            self.cal_events_heading.set_text("Today")
        else:
            self.cal_events_heading.set_text(self.cal_selected.strftime("%A, %d %b"))

        day_evs = self.events.get(self.cal_selected, [])
        if not day_evs:
            empty = Gtk.Label(label="No scheduled events")
            empty.add_css_class("cal-empty-text")
            empty.set_halign(Gtk.Align.START)
            self.cal_events_box.append(empty)
        else:
            for t_str, summary in day_evs[:2]:
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
                bar = Gtk.Box()
                bar.add_css_class("cal-event-bar")
                row.append(bar)

                txt_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
                t1 = Gtk.Label(label=summary)
                t1.add_css_class("cal-event-title")
                t1.set_halign(Gtk.Align.START)
                t1.set_ellipsize(Pango.EllipsizeMode.END)
                t2 = Gtk.Label(label=t_str)
                t2.add_css_class("cal-event-time")
                t2.set_halign(Gtk.Align.START)
                txt_col.append(t1)
                txt_col.append(t2)
                row.append(txt_col)
                self.cal_events_box.append(row)

    # ------------------------------------------------------------------
    # Card 4: Cava Audio Visualizer + Now Playing (replaces Reminders)
    # ------------------------------------------------------------------

    def _build_cava_card(self):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.add_css_class("card")
        card.set_size_request(448, 392)

        self.audio_status_lbl = Gtk.Label(label="Idle")
        self.audio_status_lbl.add_css_class("card-header-meta")
        hdr, _, _ = make_card_header("Audio", self.audio_status_lbl)
        card.append(hdr)

        self.cava_canvas = CavaCanvas(self.cava)
        card.append(self.cava_canvas)

        # Bottom rounded pill: Now Playing + MPRIS controls
        pill = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        pill.add_css_class("now-playing-pill")

        meta_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        meta_col.set_hexpand(True)
        meta_col.set_valign(Gtk.Align.CENTER)

        self.np_title_lbl = Gtk.Label(label="Nothing playing")
        self.np_title_lbl.add_css_class("np-title")
        self.np_title_lbl.set_halign(Gtk.Align.START)
        self.np_title_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self.np_title_lbl.set_max_width_chars(28)

        self.np_artist_lbl = Gtk.Label(label="MPRIS idle")
        self.np_artist_lbl.add_css_class("np-artist")
        self.np_artist_lbl.set_halign(Gtk.Align.START)
        self.np_artist_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self.np_artist_lbl.set_max_width_chars(30)

        meta_col.append(self.np_title_lbl)
        meta_col.append(self.np_artist_lbl)
        pill.append(meta_col)

        ctrls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        ctrls.set_valign(Gtk.Align.CENTER)

        btn_prev = Gtk.Button(label="󰒮")
        btn_prev.add_css_class("np-btn")
        btn_prev.connect("clicked", lambda *_: self._playerctl("previous"))

        self.np_play_btn = Gtk.Button(label="󰐊")
        self.np_play_btn.add_css_class("np-btn")
        self.np_play_btn.add_css_class("np-btn-play")
        self.np_play_btn.connect("clicked", lambda *_: self._playerctl("play-pause"))

        btn_next = Gtk.Button(label="󰒭")
        btn_next.add_css_class("np-btn")
        btn_next.connect("clicked", lambda *_: self._playerctl("next"))

        ctrls.append(btn_prev)
        ctrls.append(self.np_play_btn)
        ctrls.append(btn_next)
        pill.append(ctrls)

        card.append(pill)
        return card

    def _playerctl(self, cmd):
        subprocess.Popen(["playerctl", cmd], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        GLib.timeout_add(250, self._update_media_async)

    def _update_media_async(self):
        def worker():
            try:
                out = subprocess.check_output(
                    ["playerctl", "metadata", "--format", "{{status}}\t{{playerName}}\t{{title}}\t{{artist}}"],
                    stderr=subprocess.DEVNULL,
                    text=True,
                    timeout=1.5,
                ).strip()
                parts = out.split("\t")
                while len(parts) < 4:
                    parts.append("")
                GLib.idle_add(self._apply_media, parts[0], parts[1], parts[2], parts[3])
            except Exception:
                GLib.idle_add(self._apply_media, "", "", "", "")

        threading.Thread(target=worker, daemon=True).start()
        return True

    def _apply_media(self, status, player, title, artist):
        if not title:
            self.audio_status_lbl.set_text("Idle")
            self.np_title_lbl.set_text("Nothing playing")
            self.np_artist_lbl.set_text("Play audio to see spectrum")
            self.np_play_btn.set_label("󰐊")
        else:
            p_nice = player.capitalize() if player else status
            self.audio_status_lbl.set_text(f"{p_nice} · {status}" if status else p_nice)
            self.np_title_lbl.set_text(title)
            self.np_artist_lbl.set_text(artist or p_nice)
            self.np_play_btn.set_label("󰏤" if status == "Playing" else "󰐊")
        return False

    # ------------------------------------------------------------------
    # Card 5: System Rings — CPU, Memory, Battery (replaces Pulse)
    # ------------------------------------------------------------------

    def _build_system_card(self):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        card.add_css_class("card")
        card.set_size_request(448, 215)

        rings_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        rings_row.set_homogeneous(True)
        rings_row.set_vexpand(True)
        rings_row.set_valign(Gtk.Align.CENTER)

        # CPU
        cpu_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        cpu_col.set_halign(Gtk.Align.CENTER)
        self.cpu_ring = RingGauge(color_rgb=(0.651, 0.890, 0.631))  # #a6e3a1
        cpu_lbl = Gtk.Label(label="cpu")
        cpu_lbl.add_css_class("ring-title")
        self.cpu_sub = Gtk.Label(label="0.0 GHz")
        self.cpu_sub.add_css_class("ring-sub")
        cpu_col.append(self.cpu_ring)
        cpu_col.append(cpu_lbl)
        cpu_col.append(self.cpu_sub)

        # Memory
        mem_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        mem_col.set_halign(Gtk.Align.CENTER)
        self.mem_ring = RingGauge(color_rgb=(0.706, 0.745, 0.996))  # #b4befe
        mem_lbl = Gtk.Label(label="memory")
        mem_lbl.add_css_class("ring-title")
        self.mem_sub = Gtk.Label(label="0.0 / 0G")
        self.mem_sub.add_css_class("ring-sub")
        mem_col.append(self.mem_ring)
        mem_col.append(mem_lbl)
        mem_col.append(self.mem_sub)

        # Battery
        bat_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        bat_col.set_halign(Gtk.Align.CENTER)
        self.bat_ring = RingGauge(color_rgb=(0.980, 0.702, 0.529))  # #fab387
        bat_lbl = Gtk.Label(label="battery")
        bat_lbl.add_css_class("ring-title")
        self.bat_sub = Gtk.Label(label="--")
        self.bat_sub.add_css_class("ring-sub")
        bat_col.append(self.bat_ring)
        bat_col.append(bat_lbl)
        bat_col.append(self.bat_sub)

        rings_row.append(cpu_col)
        rings_row.append(mem_col)
        rings_row.append(bat_col)
        card.append(rings_row)

        self.sys_footer = Gtk.Label(label="Temp --°C  ·  Up --  ·  --W")
        self.sys_footer.add_css_class("sys-footer")
        self.sys_footer.set_halign(Gtk.Align.CENTER)
        card.append(self.sys_footer)
        return card

    def _update_system(self):
        self.stats.sample()
        self.cpu_ring.update(self.stats.cpu_pct)
        self.cpu_sub.set_text(f"{self.stats.cpu_ghz:.1f} GHz")

        self.mem_ring.update(self.stats.mem_pct)
        self.mem_sub.set_text(f"{self.stats.mem_used_gb:.1f} / {self.stats.mem_total_gb:.0f}G")

        if self.stats.bat_status == "Charging":
            bat_col = (0.651, 0.890, 0.631)  # green
        elif self.stats.bat_pct <= 15:
            bat_col = (0.953, 0.545, 0.659)  # red/coral
        else:
            bat_col = (0.980, 0.702, 0.529)  # warm peach
        self.bat_ring.update(self.stats.bat_pct, color_rgb=bat_col)
        self.bat_sub.set_text(self.stats.bat_sub)

        parts = []
        if self.stats.temp_c > 0:
            parts.append(f"Temp {self.stats.temp_c}°C")
        if self.stats.uptime_str:
            parts.append(f"Up {self.stats.uptime_str}")
        if self.stats.power_w > 0:
            parts.append(f"{self.stats.power_w:.1f}W")
        self.sys_footer.set_text("  ·  ".join(parts) if parts else "System healthy")
        return True


def main():
    app = IdleWidgetsApp()

    def _sig_handler(*_args):
        app.shutdown_clean()
        return GLib.SOURCE_REMOVE

    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM, _sig_handler)
    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGINT, _sig_handler)

    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
