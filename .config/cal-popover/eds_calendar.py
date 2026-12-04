#!/usr/bin/env python3
"""Reads events from GNOME Calendar / Evolution Data Server (.ics + cache.db)."""

import datetime
import glob
import os
import re
import sqlite3
from zoneinfo import ZoneInfo

DEFAULT_PATHS = [
    "~/.local/share/evolution/calendar",
    "~/.cache/evolution/calendar",
]

BYDAY_MAP = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}


def _local_tz():
    return datetime.datetime.now().astimezone().tzinfo


def _parse_dt(prop_line: str):
    """Parse DTSTART/DTEND line -> (date, time_str_or_None, is_allday)."""
    # Example: DTSTART;TZID=Asia/Jakarta:20260209T100000  or DTSTART:20260209T030000Z  or DTSTART;VALUE=DATE:20260217
    if ":" not in prop_line:
        return None, None, False
    params, val = prop_line.split(":", 1)
    val = val.strip()

    m = re.match(r"^(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})?(Z)?)?$", val)
    if not m:
        return None, None, False

    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if m.group(4) is None:
        try:
            return datetime.date(y, mo, d), None, True
        except ValueError:
            return None, None, False

    hh, mm = int(m.group(4)), int(m.group(5))
    ss = int(m.group(6) or 0)
    is_utc = m.group(7) == "Z"

    try:
        dt = datetime.datetime(y, mo, d, hh, mm, ss)
    except ValueError:
        return None, None, False

    local_tz = _local_tz()
    if is_utc:
        dt = dt.replace(tzinfo=datetime.timezone.utc).astimezone(local_tz)
    else:
        tz_m = re.search(r"TZID=([^;:]+)", params)
        if tz_m:
            tz_name = tz_m.group(1).strip().strip('"')
            try:
                dt = dt.replace(tzinfo=ZoneInfo(tz_name)).astimezone(local_tz)
            except Exception:
                pass

    return dt.date(), dt.strftime("%H:%M"), False


def _expand_rrule(start_date: datetime.date, rrule: str, exdates: set, win_start: datetime.date, win_end: datetime.date):
    parts = {}
    for kv in rrule.strip().split(";"):
        if "=" in kv:
            k, v = kv.split("=", 1)
            parts[k.upper()] = v.strip()

    freq = parts.get("FREQ")
    if freq not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY"):
        return [start_date]

    try:
        interval = max(1, int(parts.get("INTERVAL", "1")))
    except ValueError:
        interval = 1

    count = None
    if "COUNT" in parts:
        try:
            count = int(parts["COUNT"])
        except ValueError:
            pass

    until = None
    if "UNTIL" in parts:
        um = re.match(r"^(\d{4})(\d{2})(\d{2})", parts["UNTIL"])
        if um:
            try:
                until = datetime.date(int(um.group(1)), int(um.group(2)), int(um.group(3)))
            except ValueError:
                pass

    end_bound = min(win_end, until) if until else win_end
    if start_date > end_bound:
        return []

    bydays = []
    if "BYDAY" in parts:
        for tok in parts["BYDAY"].split(","):
            code = tok[-2:].upper()
            if code in BYDAY_MAP:
                bydays.append(BYDAY_MAP[code])

    results = []
    seen = 0

    def _record(d: datetime.date) -> bool:
        nonlocal seen
        if d < start_date:
            return True
        if d > end_bound:
            return False
        seen += 1
        if d >= win_start and d not in exdates:
            results.append(d)
        if count is not None and seen >= count:
            return False
        return True

    if freq == "DAILY":
        cur = start_date
        if cur < win_start and count is None:
            steps = (win_start - cur).days // interval
            cur += datetime.timedelta(days=steps * interval)
        while cur <= end_bound:
            if not _record(cur):
                break
            cur += datetime.timedelta(days=interval)

    elif freq == "WEEKLY":
        days = sorted(set(bydays)) if bydays else [start_date.weekday()]
        week_monday = start_date - datetime.timedelta(days=start_date.weekday())
        if week_monday < win_start and count is None:
            weeks_diff = (win_start - week_monday).days // (7 * interval)
            if weeks_diff > 1:
                week_monday += datetime.timedelta(days=(weeks_diff - 1) * 7 * interval)
        while week_monday <= end_bound:
            for wd in days:
                cand = week_monday + datetime.timedelta(days=wd)
                if not _record(cand):
                    return results
            week_monday += datetime.timedelta(days=7 * interval)

    elif freq == "MONTHLY":
        y, m, dom = start_date.year, start_date.month, start_date.day
        for _ in range(600):
            try:
                cand = datetime.date(y, m, dom)
                if not _record(cand):
                    break
            except ValueError:
                pass
            m += interval
            y += (m - 1) // 12
            m = ((m - 1) % 12) + 1
            if datetime.date(y, m, 1) > end_bound:
                break

    elif freq == "YEARLY":
        y, m, dom = start_date.year, start_date.month, start_date.day
        for _ in range(120):
            try:
                cand = datetime.date(y, m, dom)
                if not _record(cand):
                    break
            except ValueError:
                pass
            y += interval
            if datetime.date(y, 1, 1) > end_bound:
                break

    return results


def _parse_vevent_blocks(raw_text: str, events: dict, win_start: datetime.date, win_end: datetime.date):
    unfolded = re.sub(r"\r?\n[ \t]", "", raw_text)
    for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", unfolded, flags=re.S):
        # Skip cancelled events
        if re.search(r"^STATUS:CANCELLED\b", block, flags=re.M | re.I):
            continue
        sm = re.search(r"^SUMMARY(?:;[^:]*)?:(.*)$", block, flags=re.M)
        dm = re.search(r"^(DTSTART(?:;[^:]*)?:.*)$", block, flags=re.M)
        em = re.search(r"^(DTEND(?:;[^:]*)?:.*)$", block, flags=re.M)
        rm = re.search(r"^RRULE:(.*)$", block, flags=re.M)
        if not sm or not dm:
            continue

        summary = sm.group(1).strip().replace("\\,", ",").replace("\\;", ";").replace("\\n", " ")
        if not summary:
            continue

        s_date, s_time, s_allday = _parse_dt(dm.group(1))
        if s_date is None:
            continue

        e_date, e_time, _ = _parse_dt(em.group(1)) if em else (None, None, False)

        exdates = set()
        for ex_m in re.finditer(r"^EXDATE(?:;[^:]*)?:(.*)$", block, flags=re.M):
            for tok in ex_m.group(1).split(","):
                m_ex = re.match(r"^\s*(\d{4})(\d{2})(\d{2})", tok)
                if m_ex:
                    try:
                        exdates.add(datetime.date(int(m_ex.group(1)), int(m_ex.group(2)), int(m_ex.group(3))))
                    except ValueError:
                        pass

        if s_allday:
            time_str = "All day"
        elif e_time and (e_date is None or e_date == s_date):
            time_str = f"{s_time} - {e_time}"
        else:
            time_str = s_time

        if rm:
            occ_dates = _expand_rrule(s_date, rm.group(1), exdates, win_start, win_end)
            for od in occ_dates:
                events.setdefault(od, []).append((time_str, summary))
        else:
            # Handle multi-day all-day spans cleanly (DTEND in iCal is exclusive for VALUE=DATE)
            if s_allday and e_date and e_date > s_date:
                span_end = min(e_date - datetime.timedelta(days=1), win_end)
                cur = max(s_date, win_start)
                while cur <= span_end:
                    events.setdefault(cur, []).append((time_str, summary))
                    cur += datetime.timedelta(days=1)
            elif win_start <= s_date <= win_end:
                events.setdefault(s_date, []).append((time_str, summary))


def load_calendar_events(paths=None, years_around=1):
    """Return dict[datetime.date, list[(time_str, summary)]] from .ics and EDS cache.db."""
    today = datetime.date.today()
    win_start = datetime.date(today.year - years_around, 1, 1)
    win_end = datetime.date(today.year + years_around, 12, 31)

    events = {}
    search_paths = paths or DEFAULT_PATHS
    ics_files = set()
    db_files = set()

    for base in search_paths:
        expanded = os.path.expanduser(base)
        if os.path.isdir(expanded):
            for p in glob.glob(os.path.join(expanded, "**", "*.ics"), recursive=True):
                if "/trash/" not in p:
                    ics_files.add(p)
            for p in glob.glob(os.path.join(expanded, "**", "cache.db"), recursive=True):
                if "/trash/" not in p:
                    db_files.add(p)
        elif os.path.isfile(expanded):
            if expanded.endswith(".db"):
                db_files.add(expanded)
            else:
                ics_files.add(expanded)

    for path in ics_files:
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                _parse_vevent_blocks(f.read(), events, win_start, win_end)
        except Exception:
            continue

    for db_path in db_files:
        try:
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1.0)
            try:
                cur = con.execute("SELECT ECacheOBJ FROM ECacheObjects WHERE ECacheOBJ IS NOT NULL")
                for (obj,) in cur:
                    if obj:
                        _parse_vevent_blocks(obj, events, win_start, win_end)
            finally:
                con.close()
        except Exception:
            continue

    # Deduplicate and sort each day
    for d in list(events.keys()):
        dedup = list(dict.fromkeys(events[d]))
        dedup.sort(key=lambda x: ("00:00" if x[0] == "All day" else x[0], x[1]))
        events[d] = dedup

    return events
