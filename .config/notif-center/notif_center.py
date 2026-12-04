#!/usr/bin/env python3
"""Floating Obsidian Glass Notification Center (GTK4) synced with SwayNC."""

import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")

from gi.repository import Gdk, GLib, Gtk, Pango

STYLE_PATH = os.path.expanduser("~/.config/notif-center/style.css")
STATE_PATH = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "swaync-recent.json")
ART_CACHE = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "media-art-cache")


def load_recent():
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
    except Exception:
        pass
    return []


def save_recent(items):
    d = os.path.dirname(STATE_PATH)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".swaync-recent-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(items, f)
        os.replace(tmp, STATE_PATH)
    except Exception:
        try:
            os.unlink(tmp)
        except Exception:
            pass


def resolve_art(art_url: str):
    if not art_url:
        return None
    if art_url.startswith("file://"):
        p = urllib.parse.unquote(art_url[7:])
        return p if os.path.isfile(p) else None
    if art_url.startswith(("http://", "https://")):
        os.makedirs(ART_CACHE, exist_ok=True)
        digest = hashlib.sha256(art_url.encode("utf-8")).hexdigest()[:16]
        dst = os.path.join(ART_CACHE, f"{digest}.img")
        if not os.path.isfile(dst):
            try:
                req = urllib.request.Request(art_url, headers={"User-Agent": "notif-center/1.0"})
                with urllib.request.urlopen(req, timeout=3) as resp:
                    data = resp.read()
                if data:
                    with open(dst, "wb") as f:
                        f.write(data)
            except Exception:
                return None
        return dst if os.path.isfile(dst) else None
    return None


class NotifCenterApp(Gtk.Application):
    def __init__(self, from_corner: bool = False):
        super().__init__(application_id="dev.tsz.notif_center")
        self.win = None
        self.from_corner = from_corner
        self._last_mtime = -1.0
        self._dnd_syncing = False
        self._last_art_path = None
        self._pointer_inside = False
        self._leave_timer = None
        self._initial_timer = None
        self._closing = False
        self._revealer = None

    def do_activate(self):
        if self.win:
            self.win.present()
            return

        css = Gtk.CssProvider()
        css.load_from_path(STYLE_PATH)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            css,
            Gtk.STYLE_PROVIDER_PRIORITY_USER,
        )

        win = Gtk.ApplicationWindow(application=self)
        win.set_name("notif-center-window")
        win.set_title("Notifications")
        win.set_decorated(False)
        win.set_default_size(400, 640)
        self.win = win

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key)
        win.add_controller(key_ctrl)

        motion_ctrl = Gtk.EventControllerMotion()
        motion_ctrl.connect("enter", self._on_pointer_enter)
        motion_ctrl.connect("leave", self._on_pointer_leave)
        win.add_controller(motion_ctrl)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        root.add_css_class("nc-panel")
        root.add_css_class("nc-root")
        root.set_size_request(400, 640)
        root.set_vexpand(True)

        # Draggable Header via Gtk.WindowHandle
        handle = Gtk.WindowHandle()
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        hdr.add_css_class("nc-header")
        hdr.set_valign(Gtk.Align.CENTER)

        title = Gtk.Label(label="Notifications")
        title.add_css_class("nc-title")
        hdr.append(title)

        self.badge_lbl = Gtk.Label(label="0")
        self.badge_lbl.add_css_class("nc-badge")
        self.badge_lbl.set_visible(False)
        hdr.append(self.badge_lbl)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        hdr.append(spacer)

        btn_clear = Gtk.Button(label="Clear")
        btn_clear.add_css_class("nc-pill-btn")
        btn_clear.connect("clicked", self._on_clear_all)
        hdr.append(btn_clear)

        btn_close = Gtk.Button(label="󰅖")
        btn_close.add_css_class("nc-icon-btn")
        btn_close.connect("clicked", lambda *_: self.close_animated())
        hdr.append(btn_close)

        handle.set_child(hdr)
        root.append(handle)

        rule = Gtk.Box()
        rule.add_css_class("nc-rule")
        root.append(rule)

        # Do Not Disturb Row
        dnd_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        dnd_row.add_css_class("nc-dnd-row")
        dnd_lbl = Gtk.Label(label="󰂛  Do Not Disturb")
        dnd_lbl.add_css_class("nc-dnd-label")
        dnd_lbl.set_halign(Gtk.Align.START)
        dnd_lbl.set_hexpand(True)
        self.dnd_switch = Gtk.Switch()
        self.dnd_switch.add_css_class("nc-switch")
        self.dnd_switch.set_valign(Gtk.Align.CENTER)
        self.dnd_switch.connect("state-set", self._on_dnd_toggled)
        dnd_row.append(dnd_lbl)
        dnd_row.append(self.dnd_switch)
        root.append(dnd_row)

        # MPRIS Now Playing Card
        self.mpris_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.mpris_box.add_css_class("nc-mpris")
        self.mpris_box.set_visible(False)

        self.mpris_art = Gtk.Image()
        self.mpris_art.set_pixel_size(46)
        self.mpris_art.add_css_class("nc-mpris-art")
        self.mpris_box.append(self.mpris_art)

        m_meta = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        m_meta.set_hexpand(True)
        m_meta.set_valign(Gtk.Align.CENTER)
        self.mpris_title = Gtk.Label(label="")
        self.mpris_title.add_css_class("nc-mpris-title")
        self.mpris_title.set_halign(Gtk.Align.START)
        self.mpris_title.set_ellipsize(Pango.EllipsizeMode.END)
        self.mpris_title.set_max_width_chars(20)
        self.mpris_artist = Gtk.Label(label="")
        self.mpris_artist.add_css_class("nc-mpris-artist")
        self.mpris_artist.set_halign(Gtk.Align.START)
        self.mpris_artist.set_ellipsize(Pango.EllipsizeMode.END)
        self.mpris_artist.set_max_width_chars(22)
        m_meta.append(self.mpris_title)
        m_meta.append(self.mpris_artist)
        self.mpris_box.append(m_meta)

        m_ctrls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        m_ctrls.set_valign(Gtk.Align.CENTER)
        b_prev = Gtk.Button(label="󰒮")
        b_prev.add_css_class("nc-media-btn")
        b_prev.connect("clicked", lambda *_: self._playerctl("previous"))
        self.b_play = Gtk.Button(label="󰐊")
        self.b_play.add_css_class("nc-media-btn")
        self.b_play.add_css_class("nc-media-play")
        self.b_play.connect("clicked", lambda *_: self._playerctl("play-pause"))
        b_next = Gtk.Button(label="󰒭")
        b_next.add_css_class("nc-media-btn")
        b_next.connect("clicked", lambda *_: self._playerctl("next"))
        m_ctrls.append(b_prev)
        m_ctrls.append(self.b_play)
        m_ctrls.append(b_next)
        self.mpris_box.append(m_ctrls)
        root.append(self.mpris_box)

        # Scrollable Notification List
        scroll = Gtk.ScrolledWindow()
        scroll.add_css_class("nc-scroll")
        scroll.set_vexpand(True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        self.list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        scroll.set_child(self.list_box)
        root.append(scroll)

        revealer = Gtk.Revealer()
        revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_LEFT)
        revealer.set_transition_duration(220)
        revealer.set_reveal_child(False)
        revealer.set_halign(Gtk.Align.END)
        revealer.set_hexpand(True)
        revealer.set_vexpand(True)
        revealer.set_child(root)
        self._revealer = revealer

        win.set_child(revealer)

        self._sync_dnd_async()
        self._refresh_list(force=True)
        self._sync_media_async()

        GLib.timeout_add(700, self._poll_updates)
        GLib.timeout_add(2000, self._sync_media_async)

        if self.from_corner:
            self._initial_timer = GLib.timeout_add(1400, self._on_initial_timeout)

        win.present()
        GLib.idle_add(self._reveal_in)

    def _reveal_in(self):
        if self._revealer is not None and not self._closing:
            self._revealer.set_reveal_child(True)
        return GLib.SOURCE_REMOVE

    def close_animated(self):
        if self._closing:
            return
        self._closing = True
        self._cancel_leave_timer()
        if self._initial_timer is not None:
            GLib.source_remove(self._initial_timer)
            self._initial_timer = None
        if self._revealer is not None:
            self._revealer.set_reveal_child(False)
            GLib.timeout_add(230, self._finish_quit)
        else:
            self.quit()

    def _finish_quit(self):
        self.quit()
        return GLib.SOURCE_REMOVE

    def _cancel_leave_timer(self):
        if self._leave_timer is not None:
            GLib.source_remove(self._leave_timer)
            self._leave_timer = None

    def _on_pointer_enter(self, *_args):
        self._pointer_inside = True
        self._cancel_leave_timer()
        if self._initial_timer is not None:
            GLib.source_remove(self._initial_timer)
            self._initial_timer = None

    def _on_pointer_leave(self, *_args):
        self._pointer_inside = False
        self._cancel_leave_timer()
        self._leave_timer = GLib.timeout_add(280, self._on_leave_timeout)

    def _on_leave_timeout(self):
        self._leave_timer = None
        if not self._pointer_inside:
            self.close_animated()
        return GLib.SOURCE_REMOVE

    def _on_initial_timeout(self):
        self._initial_timer = None
        if not self._pointer_inside:
            self.close_animated()
        return GLib.SOURCE_REMOVE

    def _on_key(self, _ctrl, keyval, _keycode, _state):
        if keyval == Gdk.KEY_Escape:
            self.close_animated()
            return True
        return False

    def _sync_dnd_async(self):
        def worker():
            try:
                out = subprocess.check_output(["swaync-client", "-D"], stderr=subprocess.DEVNULL, text=True, timeout=1).strip().lower()
                GLib.idle_add(self._set_dnd_ui, out == "true")
            except Exception:
                pass
        threading.Thread(target=worker, daemon=True).start()

    def _set_dnd_ui(self, state: bool):
        self._dnd_syncing = True
        self.dnd_switch.set_active(state)
        self._dnd_syncing = False
        return False

    def _on_dnd_toggled(self, switch, state):
        if self._dnd_syncing:
            return False
        flag = "-dn" if state else "-df"
        subprocess.Popen(["swaync-client", flag, "-sw"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return False

    def _on_clear_all(self, *_args):
        save_recent([])
        subprocess.Popen(["swaync-client", "-C"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._refresh_list(force=True)

    def _on_dismiss_one(self, item_id: str, idx: int):
        items = load_recent()
        if item_id:
            items = [x for x in items if str(x.get("id", "")) != item_id]
            if item_id.isdigit():
                subprocess.Popen(
                    [
                        "busctl", "--user", "call",
                        "org.erikreider.swaync.cc",
                        "/org/erikreider/swaync/cc",
                        "org.erikreider.swaync.cc",
                        "CloseNotification", "u", item_id,
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        elif 0 <= idx < len(items):
            items.pop(idx)
        save_recent(items)
        self._refresh_list(force=True)

    def _poll_updates(self):
        self._refresh_list(force=False)
        return True

    def _refresh_list(self, force=False):
        try:
            mtime = os.path.getmtime(STATE_PATH) if os.path.exists(STATE_PATH) else 0.0
        except Exception:
            mtime = 0.0
        if not force and mtime == self._last_mtime:
            return
        self._last_mtime = mtime

        items = load_recent()
        if len(items) > 0:
            self.badge_lbl.set_text(str(len(items)))
            self.badge_lbl.set_visible(True)
        else:
            self.badge_lbl.set_visible(False)

        c = self.list_box.get_first_child()
        while c:
            nxt = c.get_next_sibling()
            self.list_box.remove(c)
            c = nxt

        if not items:
            empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            empty.set_vexpand(True)
            empty.set_valign(Gtk.Align.CENTER)
            empty.set_halign(Gtk.Align.CENTER)
            empty.set_margin_top(60)
            ic = Gtk.Label(label="󰂚")
            ic.add_css_class("nc-empty-icon")
            lb = Gtk.Label(label="No Notifications")
            lb.add_css_class("nc-empty-text")
            empty.append(ic)
            empty.append(lb)
            self.list_box.append(empty)
            return

        for idx, item in enumerate(items):
            urg = item.get("urgency", "Normal")
            is_crit = urg == "Critical"
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            card.add_css_class("nc-card")
            if is_crit:
                card.add_css_class("critical")

            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            dot = Gtk.Label(label="●")
            dot.add_css_class("nc-card-dot")
            if is_crit:
                dot.add_css_class("critical")
            app_lbl = Gtk.Label(label=item.get("app") or "Notification")
            app_lbl.add_css_class("nc-card-app")
            app_lbl.set_ellipsize(Pango.EllipsizeMode.END)
            t_lbl = Gtk.Label(label=item.get("time") or "")
            t_lbl.add_css_class("nc-card-time")

            sp = Gtk.Box()
            sp.set_hexpand(True)

            nid = str(item.get("id", ""))
            btn_x = Gtk.Button(label="󰅖")
            btn_x.add_css_class("nc-card-close")
            btn_x.connect("clicked", lambda _b, i=nid, k=idx: self._on_dismiss_one(i, k))

            top.append(dot)
            top.append(app_lbl)
            top.append(t_lbl)
            top.append(sp)
            top.append(btn_x)
            card.append(top)

            summary = (item.get("summary") or "").strip()
            if summary:
                s_lbl = Gtk.Label(label=summary)
                s_lbl.add_css_class("nc-card-summary")
                s_lbl.set_halign(Gtk.Align.START)
                s_lbl.set_wrap(True)
                s_lbl.set_xalign(0)
                card.append(s_lbl)

            body = (item.get("body") or "").strip()
            if body:
                b_lbl = Gtk.Label(label=body)
                b_lbl.add_css_class("nc-card-body")
                b_lbl.set_halign(Gtk.Align.START)
                b_lbl.set_wrap(True)
                b_lbl.set_xalign(0)
                card.append(b_lbl)

            self.list_box.append(card)

    def _playerctl(self, cmd):
        subprocess.Popen(["playerctl", cmd], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        GLib.timeout_add(250, self._sync_media_async)

    def _sync_media_async(self):
        def worker():
            try:
                out = subprocess.check_output(
                    ["playerctl", "metadata", "--format", "{{status}}\t{{title}}\t{{artist}}\t{{mpris:artUrl}}"],
                    stderr=subprocess.DEVNULL,
                    text=True,
                    timeout=1.5,
                ).strip()
                parts = (out.split("\t") + ["", "", "", ""])[:4]
                art_path = resolve_art(parts[3].strip())
                GLib.idle_add(self._apply_media, parts[0].strip(), parts[1].strip(), parts[2].strip(), art_path)
            except Exception:
                GLib.idle_add(self._apply_media, "", "", "", None)
        threading.Thread(target=worker, daemon=True).start()
        return True

    def _apply_media(self, status, title, artist, art_path):
        if not title:
            self.mpris_box.set_visible(False)
            return False
        self.mpris_box.set_visible(True)
        self.mpris_title.set_text(title)
        self.mpris_artist.set_text(artist or status)
        self.b_play.set_label("󰏤" if status == "Playing" else "󰐊")
        if art_path and art_path != self._last_art_path:
            self._last_art_path = art_path
            self.mpris_art.set_from_file(art_path)
        elif not art_path:
            self.mpris_art.set_from_icon_name("audio-x-generic-symbolic")
        return False


def main():
    from_corner = "--from-corner" in sys.argv
    gtk_args = [a for a in sys.argv if a != "--from-corner"]
    app = NotifCenterApp(from_corner=from_corner)

    def _sig(*_args):
        app.close_animated()
        return GLib.SOURCE_REMOVE

    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM, _sig)
    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGINT, _sig)
    return app.run(gtk_args)


if __name__ == "__main__":
    sys.exit(main())
