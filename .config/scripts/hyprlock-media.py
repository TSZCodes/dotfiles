#!/usr/bin/env python3
"""Width-aware media metadata truncator for hyprlock (handles CJK/wide glyphs)."""

import html
import subprocess
import sys
import unicodedata


def char_width(ch: str) -> int:
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def truncate_width(text: str, max_cols: int) -> str:
    total = sum(char_width(ch) for ch in text)
    if total <= max_cols:
        return text
    out = []
    cols = 0
    limit = max_cols - 1  # reserve 1 col for ellipsis
    for ch in text:
        w = char_width(ch)
        if cols + w > limit:
            break
        out.append(ch)
        cols += w
    return "".join(out).rstrip() + "…"


def main() -> None:
    field = sys.argv[1] if len(sys.argv) > 1 else "title"
    max_cols = int(sys.argv[2]) if len(sys.argv) > 2 else 17
    fallback = sys.argv[3] if len(sys.argv) > 3 else ""

    try:
        raw = subprocess.check_output(
            ["playerctl", "metadata", f"xesam:{field}"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=1,
        ).strip()
    except Exception:
        raw = ""

    if not raw:
        print(html.escape(fallback))
        return

    print(html.escape(truncate_width(raw, max_cols)))


if __name__ == "__main__":
    main()
