#!/usr/bin/env python3
"""Interactive Obsidian Glass CPU (per-core) & Memory (breakdown + top apps) popovers for Waybar."""

import glob
import math
import os
import signal
import subprocess
import sys

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")

from gi.repository import Gdk, GLib, Gtk, Gtk4LayerShell, Pango

WAYBAR_HIDDEN_FLAG = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "idle-widgets", "waybar.hidden")

CSS = b"""
window#cpu-sensor,
window#mem-sensor,
window#sys-popover-win {
  background: transparent;
  background-image: none;
  font-family: "JetBrainsMono Nerd Font Propo", "JetBrainsMono Nerd Font", monospace;
  color: #e6e4f2;
}

.sys-sensor-box {
  background-color: rgba(166, 158, 248, 0.01);
}

button:focus {
  outline: none;
  box-shadow: none;
}

.sys-card {
  background-color: rgba(15, 14, 23, 0.93);
  background-image: none;
  border: 1px solid rgba(255, 255, 255, 0.13);
  border-radius: 16px;
  padding: 16px 18px;
  margin: 0 12px 12px 10px;
  box-shadow: 0 14px 36px rgba(0, 0, 0, 0.52);
}

.sys-title {
  color: #b4befe;
  font-size: 13px;
  font-weight: 700;
}

.sys-meta {
  color: #8f8ca6;
  font-size: 11px;
  font-weight: 500;
}

.sys-rule {
  background-color: rgba(255, 255, 255, 0.08);
  min-height: 1px;
  margin-left: 8px;
  margin-right: 8px;
}

.sys-sep {
  background-color: rgba(255, 255, 255, 0.08);
  min-height: 1px;
  margin-top: 10px;
  margin-bottom: 8px;
}

.sys-sec-head {
  font-size: 11px;
  font-weight: 600;
  color: #7c7a91;
}

.sys-proc-name {
  font-size: 12px;
  color: #e6e4f2;
}

.sys-proc-val {
  font-size: 11px;
  font-weight: 600;
  color: #b4befe;
}

.sys-legend {
  font-size: 11px;
  color: #9e9bb5;
  margin-top: 6px;
}

.sys-swap-lbl {
  font-size: 11px;
  color: #7c7a91;
  margin-top: 8px;
  margin-bottom: 4px;
}

button.sys-open-btn {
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

button.sys-open-btn:hover {
  background-color: rgba(166, 158, 248, 0.20);
  border-color: rgba(166, 158, 248, 0.50);
  color: #f2f0fa;
}
"""


# ---------------------------------------------------------------------------
# System Readers
# ---------------------------------------------------------------------------

def _find_temp_path():
    preferred = ("x86_pkg_temp", "TCPU", "k10temp", "coretemp")
    zones = sorted(glob.glob("/sys/class/thermal/thermal_zone*"))
    for want in preferred:
        for z in zones:
            try:
                if open(os.path.join(z, "type")).read().strip() == want:
                    return os.path.join(z, "temp")
            except Exception:
                pass
    return os.path.join(zones[0], "temp") if zones else None


class CpuReader:
    def __init__(self):
        self._prev = {}
        self._temp_path = _find_temp_path()
        self.total_pct = 0.0
        self.core_pcts = []
        self.avg_ghz = 0.0
        self.temp_c = 0
        self.sample()

    def sample(self):
        cur = {}
        try:
            with open("/proc/stat") as f:
                for line in f:
                    if not line.startswith("cpu"):
                        break
                    parts = line.split()
                    name = parts[0]
                    vals = [int(x) for x in parts[1:]]
                    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
                    total = sum(vals)
                    cur[name] = (total, idle)
        except Exception:
            pass

        if "cpu" in cur and "cpu" in self._prev:
            dt = cur["cpu"][0] - self._prev["cpu"][0]
            di = cur["cpu"][1] - self._prev["cpu"][1]
            if dt > 0:
                self.total_pct = max(0.0, min(100.0, 100.0 * (dt - di) / dt))

        core_names = sorted(
            [k for k in cur if k != "cpu" and k[3:].isdigit()],
            key=lambda k: int(k[3:]),
        )
        pcts = []
        for k in core_names:
            if k in self._prev:
                dt = cur[k][0] - self._prev[k][0]
                di = cur[k][1] - self._prev[k][1]
                pcts.append(max(0.0, min(100.0, 100.0 * (dt - di) / dt)) if dt > 0 else 0.0)
            else:
                pcts.append(0.0)
        self.core_pcts = pcts
        self._prev = cur

        # Freq
        try:
            freqs = [
                int(open(p).read().strip())
                for p in glob.glob("/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq")
            ]
            if freqs:
                self.avg_ghz = (sum(freqs) / len(freqs)) / 1_000_000.0
        except Exception:
            pass

        # Temp
        if self._temp_path:
            try:
                self.temp_c = int(open(self._temp_path).read().strip()) // 1000
            except Exception:
                pass


def top_cpu_apps(limit=3):
    try:
        out = subprocess.check_output(
            ["ps", "-eo", "comm=,%cpu=", "--sort=-%cpu"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=1.0,
        )
    except Exception:
        return []
    grouped = {}
    for line in out.splitlines():
        parts = line.rsplit(None, 1)
        if len(parts) != 2:
            continue
        name, cpu_s = parts[0].strip(), parts[1].strip()
        if not name or name in ("ps", "sys_popover.py"):
            continue
        try:
            val = float(cpu_s)
        except ValueError:
            continue
        if val <= 0.1:
            continue
        grouped[name] = grouped.get(name, 0.0) + val
    ranked = sorted(grouped.items(), key=lambda x: x[1], reverse=True)
    return ranked[:limit]


def read_memory_info():
    info = {}
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                info[k] = int(v.strip().split()[0])  # kB
    except Exception:
        pass
    total = info.get("MemTotal", 1)
    avail = info.get("MemAvailable", info.get("MemFree", 0))
    free = info.get("MemFree", 0)
    buffers = info.get("Buffers", 0)
    cached = info.get("Cached", 0) + info.get("SReclaimable", 0) - info.get("Shmem", 0)
    cached = max(0, cached)
    used = max(0, total - avail)
    swap_total = info.get("SwapTotal", 0)
    swap_free = info.get("SwapFree", 0)
    swap_used = max(0, swap_total - swap_free)

    gb = 1024.0 * 1024.0
    return {
        "total_gb": total / gb,
        "used_gb": used / gb,
        "cache_gb": (buffers + cached) / gb,
        "free_gb": free / gb,
        "used_pct": 100.0 * used / total,
        "cache_pct": 100.0 * min(total - used, buffers + cached) / total,
        "swap_total_gb": swap_total / gb,
        "swap_used_gb": swap_used / gb,
        "swap_pct": (100.0 * swap_used / swap_total) if swap_total > 0 else 0.0,
    }


def _friendly_comm(comm: str) -> str:
    low = comm.lower()
    if "zen" in low or low in ("isolated web co", "web content", "rdd process"):
        return "Zen Browser"
    if low in ("code", "code-oss"):
        return "VS Code"
    if "discord" in low:
        return "Discord"
    if "spotify" in low:
        return "Spotify"
    if "ghostty" in low:
        return "Ghostty"
    if "steam" in low:
        return "Steam"
    if "antigravity" in low or low == "agy":
        return "Antigravity"
    return comm


def top_memory_apps(limit=5):
    grouped = {}
    for pid_dir in glob.glob("/proc/[0-9]*"):
        try:
            comm = open(os.path.join(pid_dir, "comm")).read().strip()
            rss_kb = 0
            with open(os.path.join(pid_dir, "status")) as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        rss_kb = int(line.split()[1])
                        break
            if rss_kb > 0:
                key = _friendly_comm(comm)
                grouped[key] = grouped.get(key, 0) + rss_kb
        except Exception:
            continue
    ranked = sorted(grouped.items(), key=lambda x: x[1], reverse=True)
    return ranked[:limit]


def fmt_kb(kb: int) -> str:
    mb = kb / 1024.0
    if mb >= 1024.0:
        return f"{mb / 1024.0:.2f} GB"
    return f"{mb:.0f} MB"


# ---------------------------------------------------------------------------
# Cairo Visualizations
# ---------------------------------------------------------------------------

def _rrect(cr, x, y, w, h, r):
    r = min(r, w / 2.0, h / 2.0)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


class CpuCoresCanvas(Gtk.DrawingArea):
    def __init__(self, num_cores=20):
        super().__init__()
        self.core_pcts = [0.0] * num_cores
        rows = math.ceil(max(1, num_cores) / 2)
        self.set_size_request(332, rows * 20 + 4)
        self.set_draw_func(self._draw)

    def update(self, pcts):
        self.core_pcts = list(pcts)
        self.queue_draw()

    def _draw(self, _area, cr, width, height):
        n = len(self.core_pcts)
        if n == 0:
            return
        cols = 2
        rows = math.ceil(n / cols)
        col_gap = 18.0
        col_w = (width - col_gap) / cols
        row_h = 20.0

        cr.select_font_face("JetBrainsMono Nerd Font Propo", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(10.5)

        for idx, pct in enumerate(self.core_pcts):
            c = idx // rows
            r = idx % rows
            x0 = c * (col_w + col_gap)
            y0 = r * row_h + 2.0

            # Label C00
            cr.set_source_rgba(0.56, 0.55, 0.65, 0.95)
            cr.move_to(x0, y0 + 11.0)
            cr.show_text(f"C{idx:02d}")

            # Bar track
            bx = x0 + 28.0
            bw = col_w - 64.0
            by = y0 + 4.0
            bh = 7.0
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.08)
            _rrect(cr, bx, by, bw, bh, 3.5)
            cr.fill()

            # Bar fill
            if pct > 0.5:
                fw = max(bh, bw * (pct / 100.0))
                if pct >= 80.0:
                    cr.set_source_rgba(0.953, 0.545, 0.659, 0.95)  # coral
                elif pct >= 55.0:
                    cr.set_source_rgba(0.980, 0.702, 0.529, 0.95)  # peach
                else:
                    cr.set_source_rgba(0.651, 0.890, 0.631, 0.92)  # mint green
                _rrect(cr, bx, by, fw, bh, 3.5)
                cr.fill()

            # Percentage right-aligned
            ptxt = f"{round(pct):3d}%"
            cr.set_source_rgba(0.84, 0.83, 0.91, 0.92)
            cr.move_to(x0 + col_w - 30.0, y0 + 11.0)
            cr.show_text(ptxt)


class SegmentedBar(Gtk.DrawingArea):
    def __init__(self, height=10):
        super().__init__()
        self.segments = []  # list of (fraction, rgba)
        self.set_size_request(332, height)
        self.set_draw_func(self._draw)

    def set_segments(self, segments):
        self.segments = segments
        self.queue_draw()

    def _draw(self, _area, cr, width, height):
        r = height / 2.0
        cr.save()
        _rrect(cr, 0, 0, width, height, r)
        cr.clip()

        # Track
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.09)
        cr.rectangle(0, 0, width, height)
        cr.fill()

        x = 0.0
        for frac, rgba in self.segments:
            w = max(0.0, min(width - x, width * frac))
            if w > 0.5:
                cr.set_source_rgba(*rgba)
                cr.rectangle(x, 0, w, height)
                cr.fill()
                x += w
        cr.restore()


# ---------------------------------------------------------------------------
# Unified Popover Daemon
# ---------------------------------------------------------------------------

class SysPopoverApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="dev.tsz.sys_popover")
        self.cpu_reader = CpuReader()
        self._hover_target = None  # "cpu" | "mem" | None
        self._in_pop = False
        self._active_mode = None  # "cpu" | "mem" | None
        self._show_timer = None
        self._hide_timer = None
        self._unmap_timer = None
        self._poll_id = None
        self._pop_win = None
        self._revealer = None

    def do_activate(self):
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            css,
            Gtk.STYLE_PROVIDER_PRIORITY_USER,
        )

        # CPU sensor (y=220..278) and Memory sensor (y=284..342)
        self._make_sensor("cpu-sensor", "cpu", 220, 58)
        self._make_sensor("mem-sensor", "mem", 284, 58)

    def _make_sensor(self, ns: str, kind: str, top_y: int, height: int):
        win = Gtk.ApplicationWindow(application=self)
        win.set_name(ns)
        win.set_decorated(False)
        win.set_default_size(40, height)

        Gtk4LayerShell.init_for_window(win)
        Gtk4LayerShell.set_layer(win, Gtk4LayerShell.Layer.OVERLAY)
        Gtk4LayerShell.set_namespace(win, ns)
        Gtk4LayerShell.set_exclusive_zone(win, -1)
        Gtk4LayerShell.set_keyboard_mode(win, Gtk4LayerShell.KeyboardMode.NONE)
        Gtk4LayerShell.set_anchor(win, Gtk4LayerShell.Edge.TOP, True)
        Gtk4LayerShell.set_anchor(win, Gtk4LayerShell.Edge.LEFT, True)
        Gtk4LayerShell.set_margin(win, Gtk4LayerShell.Edge.TOP, top_y)

        box = Gtk.Box()
        box.add_css_class("sys-sensor-box")
        box.set_size_request(40, height)
        box.set_can_target(True)

        motion = Gtk.EventControllerMotion()
        motion.connect("enter", lambda *_: self._on_sensor_enter(kind))
        motion.connect("leave", lambda *_: self._on_sensor_leave(kind))
        win.add_controller(motion)

        click = Gtk.GestureClick()
        click.set_button(1)
        click.connect("released", lambda *_: self._on_open_btop())
        win.add_controller(click)

        win.set_child(box)
        win.present()

    def _build_popover(self, mode: str):
        self._active_mode = mode
        top_margin = 216 if mode == "cpu" else 280
        pop_h = 370 if mode == "cpu" else 310

        pop = Gtk.ApplicationWindow(application=self)
        pop.set_name("sys-popover-win")
        pop.set_decorated(False)
        pop.set_default_size(378, pop_h)

        Gtk4LayerShell.init_for_window(pop)
        Gtk4LayerShell.set_layer(pop, Gtk4LayerShell.Layer.OVERLAY)
        Gtk4LayerShell.set_namespace(pop, "sys-popover")
        Gtk4LayerShell.set_exclusive_zone(pop, -1)
        Gtk4LayerShell.set_keyboard_mode(pop, Gtk4LayerShell.KeyboardMode.NONE)
        Gtk4LayerShell.set_anchor(pop, Gtk4LayerShell.Edge.TOP, True)
        Gtk4LayerShell.set_anchor(pop, Gtk4LayerShell.Edge.LEFT, True)
        Gtk4LayerShell.set_margin(pop, Gtk4LayerShell.Edge.TOP, top_margin)
        Gtk4LayerShell.set_margin(pop, Gtk4LayerShell.Edge.LEFT, 40)

        revealer = Gtk.Revealer()
        revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_RIGHT)
        revealer.set_transition_duration(180)
        revealer.set_reveal_child(False)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        card.add_css_class("sys-card")
        card.set_size_request(356, -1)

        # Header
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        hdr.set_valign(Gtk.Align.CENTER)
        t_lbl = Gtk.Label(label="CPU" if mode == "cpu" else "Memory")
        t_lbl.add_css_class("sys-title")
        rule = Gtk.Box()
        rule.add_css_class("sys-rule")
        rule.set_hexpand(True)
        rule.set_valign(Gtk.Align.CENTER)
        self._meta_lbl = Gtk.Label(label="--")
        self._meta_lbl.add_css_class("sys-meta")
        hdr.append(t_lbl)
        hdr.append(rule)
        hdr.append(self._meta_lbl)
        card.append(hdr)

        if mode == "cpu":
            self._cores_canvas = CpuCoresCanvas(max(1, len(self.cpu_reader.core_pcts)))
            self._cores_canvas.set_margin_top(10)
            card.append(self._cores_canvas)
        else:
            self._ram_bar = SegmentedBar(height=10)
            self._ram_bar.set_margin_top(12)
            card.append(self._ram_bar)

            self._ram_legend = Gtk.Label()
            self._ram_legend.add_css_class("sys-legend")
            self._ram_legend.set_halign(Gtk.Align.START)
            card.append(self._ram_legend)

            self._swap_lbl = Gtk.Label()
            self._swap_lbl.add_css_class("sys-swap-lbl")
            self._swap_lbl.set_halign(Gtk.Align.START)
            card.append(self._swap_lbl)

            self._swap_bar = SegmentedBar(height=6)
            card.append(self._swap_bar)

        sep = Gtk.Box()
        sep.add_css_class("sys-sep")
        card.append(sep)

        # Top processes header + btop button
        phdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        phdr.set_valign(Gtk.Align.CENTER)
        phead = Gtk.Label(label="Top Processes" if mode == "cpu" else "Top Apps by RAM")
        phead.add_css_class("sys-sec-head")
        phead.set_hexpand(True)
        phead.set_halign(Gtk.Align.START)

        open_btn = Gtk.Button(label="btop 󰏌")
        open_btn.add_css_class("sys-open-btn")
        open_btn.connect("clicked", lambda *_: self._on_open_btop())

        phdr.append(phead)
        phdr.append(open_btn)
        card.append(phdr)

        self._procs_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self._procs_box.set_margin_top(6)
        card.append(self._procs_box)

        revealer.set_child(card)

        pmotion = Gtk.EventControllerMotion()
        pmotion.connect("enter", self._on_pop_enter)
        pmotion.connect("leave", self._on_pop_leave)
        pop.add_controller(pmotion)

        pop.set_child(revealer)
        self._pop_win = pop
        self._revealer = revealer

        # Initial sample + start 1s refresh while open
        self._refresh_data()
        if self._poll_id is not None:
            GLib.source_remove(self._poll_id)
        self._poll_id = GLib.timeout_add(1000, self._refresh_data)

    def _refresh_data(self):
        if self._pop_win is None:
            self._poll_id = None
            return GLib.SOURCE_REMOVE

        if self._active_mode == "cpu":
            self.cpu_reader.sample()
            self._meta_lbl.set_text(
                f"{round(self.cpu_reader.total_pct)}% · {self.cpu_reader.avg_ghz:.1f} GHz · {self.cpu_reader.temp_c}°C"
            )
            self._cores_canvas.update(self.cpu_reader.core_pcts)
            rows = [(name, f"{val:.1f}%") for name, val in top_cpu_apps(3)]
        else:
            m = read_memory_info()
            self._meta_lbl.set_text(f"{m['used_gb']:.1f} / {m['total_gb']:.1f} GB ({round(m['used_pct'])}%)")
            self._ram_bar.set_segments([
                (m["used_pct"] / 100.0, (0.706, 0.745, 0.996, 0.95)),   # lavender used
                (m["cache_pct"] / 100.0, (0.490, 0.812, 1.000, 0.55)),  # soft blue cache
            ])
            self._ram_legend.set_markup(
                f"<span foreground='#b4befe'>●</span> Used {m['used_gb']:.1f}G   "
                f"<span foreground='#7dcfff'>●</span> Cache {m['cache_gb']:.1f}G   "
                f"<span foreground='#636176'>●</span> Free {m['free_gb']:.1f}G"
            )
            self._swap_lbl.set_text(f"Swap  {m['swap_used_gb']:.1f} / {m['swap_total_gb']:.1f} GB")
            self._swap_bar.set_segments([
                (m["swap_pct"] / 100.0, (0.980, 0.702, 0.529, 0.90)),
            ])
            rows = [(name, fmt_kb(kb)) for name, kb in top_memory_apps(5)]

        c = self._procs_box.get_first_child()
        while c:
            nxt = c.get_next_sibling()
            self._procs_box.remove(c)
            c = nxt

        if not rows:
            empty = Gtk.Label(label="Idle")
            empty.add_css_class("sys-sec-head")
            empty.set_halign(Gtk.Align.START)
            self._procs_box.append(empty)
        else:
            for name, val in rows:
                rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                n_lbl = Gtk.Label(label=name)
                n_lbl.add_css_class("sys-proc-name")
                n_lbl.set_halign(Gtk.Align.START)
                n_lbl.set_hexpand(True)
                n_lbl.set_ellipsize(Pango.EllipsizeMode.END)
                v_lbl = Gtk.Label(label=val)
                v_lbl.add_css_class("sys-proc-val")
                rbox.append(n_lbl)
                rbox.append(v_lbl)
                self._procs_box.append(rbox)

        return GLib.SOURCE_CONTINUE

    def _cancel_timers(self):
        for attr in ("_show_timer", "_hide_timer", "_unmap_timer"):
            tid = getattr(self, attr)
            if tid is not None:
                GLib.source_remove(tid)
                setattr(self, attr, None)

    def _on_sensor_enter(self, kind: str):
        if os.path.exists(WAYBAR_HIDDEN_FLAG):
            return
        self._hover_target = kind
        self._cancel_timers()
        # Prime CPU delta immediately so first displayed reading is fresh
        if kind == "cpu":
            self.cpu_reader.sample()
        self._show_timer = GLib.timeout_add(90, self._show_pop, kind)

    def _on_sensor_leave(self, kind: str):
        if self._hover_target == kind:
            self._hover_target = None
        self._schedule_hide()

    def _on_pop_enter(self, *_args):
        self._in_pop = True
        self._cancel_timers()

    def _on_pop_leave(self, *_args):
        self._in_pop = False
        self._schedule_hide()

    def _show_pop(self, mode: str):
        self._show_timer = None
        if not (self._hover_target == mode or self._in_pop):
            return GLib.SOURCE_REMOVE
        if self._pop_win is not None and self._active_mode != mode:
            self._destroy_pop_now()
        if self._pop_win is None:
            self._build_popover(mode)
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
        if self._hover_target is not None or self._in_pop:
            return GLib.SOURCE_REMOVE
        if self._revealer is not None:
            self._revealer.set_reveal_child(False)
        self._unmap_timer = GLib.timeout_add(200, self._destroy_pop)
        return GLib.SOURCE_REMOVE

    def _destroy_pop_now(self):
        if self._poll_id is not None:
            GLib.source_remove(self._poll_id)
            self._poll_id = None
        if self._pop_win is not None:
            self._pop_win.close()
            self._pop_win = None
            self._revealer = None
            self._active_mode = None

    def _destroy_pop(self):
        self._unmap_timer = None
        if self._hover_target is None and not self._in_pop:
            self._destroy_pop_now()
        return GLib.SOURCE_REMOVE

    def _on_open_btop(self):
        if os.path.exists(WAYBAR_HIDDEN_FLAG):
            return
        subprocess.Popen(["niri", "msg", "action", "spawn", "--", "ghostty", "-e", "btop"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._hover_target = None
        self._in_pop = False
        self._cancel_timers()
        if self._revealer is not None:
            self._revealer.set_reveal_child(False)
        self._unmap_timer = GLib.timeout_add(200, self._destroy_pop)

    def demo_mode(self, mode: str):
        self._in_pop = True
        self._hover_target = mode
        if mode == "cpu":
            self.cpu_reader.sample()
        self._show_pop(mode)
        GLib.timeout_add(1600, self._end_demo)
        return GLib.SOURCE_CONTINUE

    def _end_demo(self):
        self._in_pop = False
        self._hover_target = None
        self._do_hide()
        return GLib.SOURCE_REMOVE


def main():
    app = SysPopoverApp()

    def _sig(*_args):
        app.quit()
        return GLib.SOURCE_REMOVE

    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM, _sig)
    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGINT, _sig)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, lambda: app.demo_mode("cpu"))
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR2, lambda: app.demo_mode("mem"))
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
