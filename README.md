# dotfiles

Personal Arch Linux / **Niri** Wayland dotfiles managed as a bare Git repository (`~/.dotfiles.git`), styled with a translucent **Obsidian Glass** + **Wallust** dynamic palette.

---

## Stack

| Component | Tool |
| --- | --- |
| **Compositor** | [Niri](https://github.com/YaLTeR/niri) |
| **Sidebar** | [Waybar](https://github.com/Alexays/Waybar) (40px vertical left bar) |
| **Notifications** | [SwayNC](https://github.com/ErikReider/SwayNotificationCenter) (Obsidian Glass toasts, 5-stack cap, DND bypass for OSD & screenshots) |
| **Launcher & Clipboard** | [Vicinae](https://vicinae.com/) (transparent, dynamically themed via `wallust`) |
| **Lock Screen & Logout** | `hyprlock` + `wlogout` |
| **Idle & Sleep** | `swayidle` (4m dim → 5m `idle-widgets` → 30m suspend) |
| **Theming** | `wallust` + `JetBrainsMono Nerd Font Propo` |
| **Terminal** | `ghostty` |

---

## Custom GTK4 Widgets & Popovers

All custom overlays and popovers live under `~/.config/` with launchers in `~/.local/bin/`, built with Python + GTK4 + `gtk4-layer-shell`:

- **Idle Widget Screen** (`~/.config/idle-widgets`, `~/.local/bin/idle-widgets`)
  - Opens automatically after **5 minutes** of idle (instead of `hyprlock`) with Niri backdrop blur and automatic Waybar hide/restore; closes on movement/input without inhibiting the 30-minute suspend timeout.
  - **Clock** (weekday, ISO week, day progress bar), **Weather** (Open-Meteo, auto-located, 15m cache), **Calendar** (GNOME Calendar / Evolution Data Server `.ics` + `cache.db` sync), **Audio** (live 60fps `cava` spectrum + MPRIS controls), and **System Rings** (CPU, Memory, Battery + temp/uptime/wattage).
- **Floating Notification Center** (`~/.config/notif-center`, `~/.local/bin/notif-center`)
  - Draggable floating Obsidian Glass window (`SLIDE_LEFT` / right-edge slide-out) synced with SwayNC (`DND`, `Clear`, per-card dismiss, MPRIS Now Playing).
  - Triggered by hovering the **top-right hot corner** (`notif-hotcorner`), clicking the Waybar bell (hovering the bell shows a 3-item preview), or pressing `Super+N`. Auto-closes when the pointer leaves.
- **Bottom-Right Quick Dock** (`~/.config/rnote-corner`, `~/.local/bin/rnote-corner`)
  - Hover the **bottom-right corner** to slide out a vertical 4-tile dock: **Rnote** (opens floating), **LocalSend**, **Caffeine** (`caffeine-toggle`, pauses/resumes `swayidle`), and **Widgets** (`idle-widgets`).
- **Waybar Interactive Popovers**
  - **Calendar (`cal-popover`):** Hover `󰃭` to slide out an interactive monthly calendar with event dots & daily agenda synced from GNOME Calendar (`~/.cache/evolution/calendar/*/cache.db` + `.ics`); click to open GNOME Calendar.
  - **Clock (`clock-popover`):** Hover `󰥔` for live seconds, day progress, and a background-persistent **Timer** (fires a critical notification on finish) & **Stopwatch**; click to open GNOME Clocks.
  - **CPU & Memory (`sys-popover`):** Hover `󰻠` for live per-core bars + top CPU processes, or `󰍛` for a segmented RAM/Cache/Swap breakdown + top apps grouped by memory; click either to open `btop`.
- **OSD & Media Helpers**
  - `osd-notify` — in-place Volume, Mute, Mic, and Brightness progress toasts (passes through DND).
  - `media-notify-daemon` — transient track-change notifications with cached album art.
  - `swaync-log` — logs notifications for the popover/drawer, caps simultaneous stacked popups at 5, skips transient/OSD/NetworkManager items from history, and forwards Niri screenshot notifications through DND.
  - `~/.config/scripts/hyprlock-media.py` — display-width-aware (CJK-safe) media truncation for `hyprlock`.

---

## Keybinds (Highlights)

| Keybind | Action |
| --- | --- |
| `Super + Space` | Open Vicinae launcher |
| `Super + V` | Vicinae Clipboard History |
| `Super + N` | Toggle floating Notification Center |
| `Ctrl + Alt + 2` | Toggle Idle Widget Screen |
| `Ctrl + B` | Open Ghostty terminal |
| `Super + T` | Open Zen Browser |
| `Super + E` | Open Nautilus |
| `Super + S` / `Shift+S` / `Ctrl+S` | Niri Screenshot (region / screen / window) |
| `Super + Shift + Q` | Lock screen (`hyprlock`) |
| `Super + Alt + Q` | Logout menu (`wlogout`) |

---

## Dependencies (Arch / CachyOS)

```bash
sudo pacman -S --needed \
  niri waybar swaync swayidle hyprlock wlogout \
  gtk4 gtk4-layer-shell python-gobject python-cairo \
  cava playerctl brightnessctl libnotify \
  ghostty btop rnote gnome-calendar gnome-clocks \
  ttf-jetbrains-mono-nerd
```

*(Plus AUR/optional packages: `wallust`, `vicinae`, `localsend`, `awww`.)*

---

## Setup / Restore

This repo uses the bare Git repository method with the `config` alias defined in `~/.bash_aliases`:

```bash
git clone --bare https://github.com/TSZCodes/dotfiles.git "$HOME/.dotfiles.git"

alias config='git --git-dir=$HOME/.dotfiles.git/ --work-tree=$HOME'
config config --local status.showUntrackedFiles no
config checkout
```

If `config checkout` warns about existing files, back them up first and re-run `config checkout`.
