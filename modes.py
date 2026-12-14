#!/usr/bin/env python3
"""Modes: named reasons to keep projects off the GPU for a while, by hand or on a schedule.

A mode is a reservation with a name of your own (Gaming mode, Quiet mode, or whatever you call it):
projects wait, the AI models leave the GPU's memory, live questions still work, and everything carries
on by itself when the mode ends. The GPU's power limit is not touched by any mode.

The schedule starts a mode by itself at a time of day (for example a quiet mode every night). The
monitor (pcmonitor.py) looks at it on every pass. A mode that was ended by hand is not started again
for the same time window; a stop or reservation already in force is never replaced.

Kept in state/modes.json. Nothing here talks to the PC.
"""
import json
import os
import re
import time
from datetime import datetime, timedelta

import pc5090

FILE = os.path.join(pc5090.STATE, "modes.json")
ICONS = ("🎮", "🌙", "💼", "🎬", "😴", "🔇", "🧘", "❤️", "🏠", "⭐")
MAX_MODES = 6
MAX_WINDOWS = 12
MAX_HOURS = 16   # the longest one window can be
DEFAULT = {
    "modes": [
        {"id": "gaming", "name": "Gaming mode", "icon": "🎮", "hours": 3},
        {"id": "quiet", "name": "Quiet mode", "icon": "🌙", "hours": 8},
    ],
    "schedule": [
        {"mode": "quiet", "on": False, "from": "23:00", "to": "07:00", "days": [0, 1, 2, 3, 4, 5, 6]},
    ],
}
CLOCK = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def clean_name(text):
    """A mode's name is shown in the log, in notifications and to waiting programs: plain words only."""
    return re.sub(r"[^\w .,'()!&+-]", "", str(text or ""))[:24].strip().lstrip("-").strip()


def validate(obj):
    """Return a cleaned copy of {"modes": [...], "schedule": [...]} or raise ValueError saying what is wrong."""
    if not isinstance(obj, dict):
        raise ValueError("not understood")
    modes, seen = [], set()
    for m in (obj.get("modes") or [])[:MAX_MODES]:
        if not isinstance(m, dict):
            raise ValueError("a mode was not understood")
        mid = re.sub(r"[^a-z0-9]", "", str(m.get("id") or "").lower())[:16]
        name = clean_name(m.get("name"))
        if not mid or not name or mid in seen:
            raise ValueError("every mode needs a name")
        seen.add(mid)
        hours = m.get("hours", 3)
        if isinstance(hours, bool) or not isinstance(hours, (int, float)) or not 0.5 <= hours <= MAX_HOURS:
            raise ValueError(f"a mode lasts from half an hour to {MAX_HOURS} hours")
        modes.append({"id": mid, "name": name, "icon": m.get("icon") if m.get("icon") in ICONS else ICONS[0],
                      "hours": round(float(hours), 1)})
    if not modes:
        raise ValueError("there must be at least one mode")
    names = [m["name"].lower() for m in modes]
    if len(set(names)) != len(names):
        raise ValueError("two modes have the same name")
    schedule = []
    for w in (obj.get("schedule") or [])[:MAX_WINDOWS]:
        if not isinstance(w, dict) or w.get("mode") not in seen:
            raise ValueError("a schedule line names a mode that does not exist")
        if not CLOCK.match(str(w.get("from", ""))) or not CLOCK.match(str(w.get("to", ""))):
            raise ValueError("times are written like 23:00")
        days = sorted({d for d in (w.get("days") or []) if isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 6})
        if not days:
            raise ValueError("a schedule line needs at least one day")
        w2 = {"mode": w["mode"], "on": bool(w.get("on")), "from": _hhmm(w["from"]), "to": _hhmm(w["to"]), "days": days}
        if _length(w2) > MAX_HOURS * 3600 or _length(w2) < 600:
            raise ValueError(f"a schedule line lasts from 10 minutes to {MAX_HOURS} hours")
        schedule.append(w2)
    return {"modes": modes, "schedule": schedule}


def _hhmm(text):
    h, m = CLOCK.match(str(text)).groups()
    return f"{int(h):02d}:{m}"


def _mins(text):
    h, m = text.split(":")
    return int(h) * 60 + int(m)


def _length(w):
    a, b = _mins(w["from"]), _mins(w["to"])
    return ((b - a) % 1440 or 1440) * 60


def load(path=None):
    try:
        with open(path or FILE) as f:
            return validate(json.load(f))
    except (OSError, ValueError):
        return validate(DEFAULT)


def save(obj, path=None):
    clean = validate(obj)
    os.makedirs(pc5090.STATE, exist_ok=True)
    tmp = (path or FILE) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(clean, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path or FILE)
    return clean


def find(data, wanted):
    """A mode by its id or its name (any case)."""
    w = str(wanted or "").strip().lower()
    for m in data["modes"]:
        if w in (m["id"], m["name"].lower()):
            return m
    return None


def by_name(data, name):
    """The mode a reservation was made for, if its reason is a mode's name."""
    return find(data, name) if name else None


def active_window(data, now=None):
    """The schedule line in force at `now`: (line, mode, start, end) or None. A window that crosses midnight
    belongs to the day it starts on. Days are 0 = Monday ... 6 = Sunday."""
    now = time.time() if now is None else now
    today = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    for w in data["schedule"]:
        if not w["on"]:
            continue
        mode = find(data, w["mode"])
        for day in (today, today - timedelta(days=1)):
            if day.weekday() not in w["days"] or mode is None:
                continue
            start = (day + timedelta(minutes=_mins(w["from"]))).timestamp()
            end = start + _length(w)
            if start <= now < end:
                return w, mode, start, end
    return None


def next_window(data, now=None):
    """The next start of any schedule line that is switched on: (mode, start) or None. For the page."""
    now = time.time() if now is None else now
    today = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    best = None
    for w in data["schedule"]:
        mode = find(data, w["mode"])
        if not w["on"] or mode is None:
            continue
        for add in range(8):
            day = today + timedelta(days=add)
            start = (day + timedelta(minutes=_mins(w["from"]))).timestamp()
            if day.weekday() in w["days"] and start > now:
                if best is None or start < best[1]:
                    best = (mode, start)
                break
    return best


def start(mode, until=None):
    """Start a mode now: a reservation under the mode's name, until `until` (epoch) or for the mode's usual length."""
    until = until or time.time() + mode["hours"] * 3600
    return pc5090.stop_tasks(until, mode["name"], kind="reserve")
