#!/usr/bin/env python3
"""What is safe for this graphics card: its limits, and the zones the app colours its readings with.

Two sources, in this order:
  1. the card itself. The NVIDIA driver reports how far the GPU is from its own maximum operating
     temperature, the range its power limit can be set in, and whether (and for how long) it has had
     to slow itself down to protect itself. These are read by pcmonitor.py on every look at the PC.
  2. gpu_data.json, a small reference table of GeForce RTX cards (memory, maker's power figure,
     maximum temperature, recommended power supply), each line with the page it was taken from.
     It fills in what the card does not report, and names the card when the PC is asleep.

The maker gives one temperature figure: the maximum, where the card starts to slow itself down.
The zones below that ("warm", "hot") are this tool's own cautious bands, not the maker's; they are
set in ZONES and explained in docs/SAFE-ZONES.md.

Nothing here talks to the PC or the network.
"""
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(HERE, "gpu_data.json")

# Degrees below the card's maximum operating temperature at which each zone starts.
ZONES = {"warm": 15, "hot": 7, "limit": 3}
ASSUMED_MAX_TEMP = 85   # used only when neither the card nor the table gives a maximum: the lowest in the table
GUARD_RANGE = (25, 3)   # the heat guard can be set from 25 °C below the maximum up to 3 °C below it
RESUME_BELOW_GUARD = 12  # projects paused by the heat guard carry on when the GPU is this much cooler again
MEMORY_FULL = 0.97      # of the card's memory: above this, work spills into the PC's normal memory and gets slow
EVENT_FLAGS = ("sw_power_cap", "hw_slowdown", "hw_thermal_slowdown", "hw_power_brake_slowdown", "sw_thermal_slowdown")
COUNTERS = ("sw_power_cap", "sw_thermal_slowdown", "hw_thermal_slowdown", "hw_power_brake_slowdown")


def load(path=None):
    try:
        with open(path or DATA_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"cards": [], "boards": [], "makers": {}, "connectors": {}}


DATA = load()


def card_key(name):
    """'NVIDIA GeForce RTX 4070 Ti SUPER' -> 'rtx 4070 ti super'"""
    s = re.sub(r"\b(nvidia|geforce)\b", " ", str(name or "").lower())
    return re.sub(r"\s+", " ", s).strip()


def lookup(name, vram_mb=None, data=None):
    """The reference line for a card name as the driver prints it. Cards sold with two memory sizes under
    one name (RTX 3080, 4060 Ti, 5060 Ti) are told apart by the memory the card reports."""
    cards = [c for c in (data or DATA).get("cards", []) if card_key(c.get("name")) == card_key(name)]
    if not cards:
        return None
    if vram_mb and len(cards) > 1:
        cards.sort(key=lambda c: abs((c.get("vram_gb") or 0) * 1024 - vram_mb))
    return cards[0]


def maker(sub_device_id, data=None):
    """The board's maker, from the last four hex digits of the PCI subsystem id ('0x416E1458' -> GIGABYTE)."""
    m = re.fullmatch(r"(?:0x)?[0-9a-f]{4}([0-9a-f]{4})", str(sub_device_id or "").strip().lower())
    return (data or DATA).get("makers", {}).get(m.group(1)) if m else None


def board(sub_device_id, data=None):
    """A known board model for this exact subsystem id, if the table has one."""
    want = str(sub_device_id or "").strip().lower().replace("0x", "")
    for b in (data or DATA).get("boards", []):
        if str(b.get("sub_device_id", "")).lower().replace("0x", "") == want and want:
            return b
    return None


def num(x):
    """nvidia-smi prints [N/A] or '[Not Supported]' for what a card cannot report."""
    try:
        return float(str(x).strip())
    except (TypeError, ValueError):
        return None


def parse_extra(raw):
    """Turn the extra fields pcmonitor asks the card for into plain numbers and yes/no flags.
    `raw` is {"id": [name, sub_device_id, vbios], "limits": [min, max, default], "tlimit": [temperature, degrees left],
    "events": [5 x 'Active'/'Not Active'], "counters": [4 x microseconds], "q": [lines of nvidia-smi -q]};
    any part can be missing (an older driver does not know every field)."""
    out = {}
    raw = {k: ([v] if isinstance(v, str) else v) for k, v in (raw or {}).items()}  # PowerShell sends a list of one as a bare value
    ident = raw.get("id") or []
    if ident:
        out["name"] = str(ident[0]).strip()
        if len(ident) > 1:
            out["sub_device_id"] = str(ident[1]).strip()
        if len(ident) > 2:
            out["vbios"] = str(ident[2]).strip()
    lim = [num(x) for x in (raw.get("limits") or [])]
    if len(lim) == 3:
        out["power_min"], out["power_max"], out["power_default"] = [None if v is None else round(v) for v in lim]
    t = [num(x) for x in (raw.get("tlimit") or [])]
    if len(t) == 2 and None not in t:
        out["tlimit"] = t[1]              # degrees left before the maximum operating temperature
        out["tmax_sample"] = t[0] + t[1]  # so the maximum itself is about here (both are rounded by the driver)
    ev = raw.get("events") or []
    if len(ev) == len(EVENT_FLAGS):
        out["events"] = {k: str(v).strip().lower() == "active" for k, v in zip(EVENT_FLAGS, ev)}
    cn = raw.get("counters") or []
    if len(cn) == len(COUNTERS):
        out["counters"] = {k: (None if num(v) is None else round(num(v) / 1e6)) for k, v in zip(COUNTERS, cn)}  # seconds
    # Older drivers print absolute thresholds in nvidia-smi -q; newer ones print them relative to the maximum.
    for line in raw.get("q") or []:
        m = re.match(r"\s*GPU (Shutdown|Slowdown|Max Operating)( T\.Limit)? Temp[^:]*:\s*(-?\d+(?:\.\d+)?)\s*C", line)
        if m:
            key = {"Shutdown": "shutdown", "Slowdown": "slowdown", "Max Operating": "max"}[m.group(1)]
            out[("rel_" if m.group(2) else "abs_") + key] = float(m.group(3))
    return out


def measured_max(samples):
    """The card's maximum operating temperature as the card itself reports it: the middle one of the last
    samples (each wobbles by a degree, because the driver rounds both numbers it is the sum of)."""
    s = sorted(samples or [])
    return round(s[len(s) // 2]) if len(s) >= 3 else None


def limits(reported, config=None, data=None):
    """Everything known about the card's limits, each with where the figure came from ("card", "table" or
    "assumed"). `reported` is what pcmonitor kept from its looks at the card (see parse_extra) plus
    power_limit and gpu_mem_total."""
    reported = reported or {}
    config = config or {}
    ref = lookup(reported.get("name") or config.get("card_name"), reported.get("gpu_mem_total"), data) or {}
    brd = board(reported.get("sub_device_id"), data) or {}
    out = {"name": reported.get("name") or ref.get("name"), "maker": maker(reported.get("sub_device_id"), data),
           "board": config.get("card_name") or brd.get("name"), "vbios": reported.get("vbios"),
           "vram_mb": reported.get("gpu_mem_total") or (ref.get("vram_gb") and ref["vram_gb"] * 1024),
           "tgp": ref.get("tgp_w"), "psu": brd.get("psu_w") or ref.get("psu_w"), "connector": ref.get("connector"),
           "source": ref.get("source"), "board_source": brd.get("source")}
    conn = (data or DATA).get("connectors", {}).get(ref.get("connector") or "", {})
    out["connector_watts"] = conn.get("watts")
    # maximum operating temperature
    seen, listed = measured_max(reported.get("tmax_samples")), ref.get("max_temp_c")
    if seen and listed and abs(seen - listed) <= 1:
        out["temp_max"], out["temp_max_from"] = listed, "card and table"
    elif seen:
        out["temp_max"], out["temp_max_from"] = seen, "card"
    elif reported.get("abs_max"):
        out["temp_max"], out["temp_max_from"] = round(reported["abs_max"]), "card"
    elif ref.get("max_temp_c"):
        out["temp_max"], out["temp_max_from"] = ref["max_temp_c"], "table"
    else:
        out["temp_max"], out["temp_max_from"] = ASSUMED_MAX_TEMP, "assumed"
    tmax = out["temp_max"]
    for key in ("slowdown", "shutdown"):
        out["temp_" + key] = None
        if reported.get("abs_" + key):
            out["temp_" + key] = round(reported["abs_" + key])
        elif reported.get("rel_" + key) is not None and out["temp_max_from"] != "assumed":
            # the driver counts down from the maximum: -2 means 2 °C past it. Known as soon as the maximum is,
            # whether that came from the card or (on the first looks) from the maker's page.
            out["temp_" + key] = round(tmax - reported["rel_" + key])
    for key in ("power_min", "power_max", "power_default"):
        out[key] = reported.get(key)
    out["power_set"] = reported.get("power_limit")
    return out


def zones(lim):
    """Where each temperature zone starts for this card."""
    tmax = lim["temp_max"]
    return {"warm": tmax - ZONES["warm"], "hot": tmax - ZONES["hot"], "limit": tmax - ZONES["limit"], "max": tmax,
            "slowdown": lim.get("temp_slowdown"), "shutdown": lim.get("temp_shutdown")}


def zone_of(temp, z):
    if temp is None:
        return None
    return "limit" if temp >= z["limit"] else "hot" if temp >= z["hot"] else "warm" if temp >= z["warm"] else "normal"


def guard_bounds(lim):
    tmax = lim["temp_max"]
    return tmax - GUARD_RANGE[0], tmax - GUARD_RANGE[1]


def guard_temp(lim, wanted=None):
    """The heat guard's temperature: what was chosen, kept inside the allowed range; by default where "hot" starts."""
    lo, hi = guard_bounds(lim)
    if wanted is None:
        return lim["temp_max"] - ZONES["hot"]
    return max(lo, min(hi, int(round(float(wanted)))))


def protecting(events):
    """The flags that mean the card is slowing itself down to protect itself (a power limit you set is not one)."""
    events = events or {}
    return [k for k in ("hw_thermal_slowdown", "sw_thermal_slowdown", "hw_power_brake_slowdown", "hw_slowdown") if events.get(k)]


def model_fit(size_gb, vram_mb, other_mb=1500):
    """Rough guess whether an AI model of this size on disk fits in the card's memory: the file, plus about
    2 GB of working memory, next to what Windows itself keeps on the card."""
    if not size_gb or not vram_mb:
        return None
    need, room = size_gb * 1000 + 2000, vram_mb - other_mb
    return "fits" if need <= room * 0.92 else "tight" if need <= room else "too_big"


def check(lim, temp=None, watts=None, mem_used=None, events=None):
    """One verdict for the readings of this moment: {"level": good|warning|serious|critical, "zone", "text"}."""
    z = zones(lim)
    zone = zone_of(temp, z)
    prot = protecting(events)
    if prot:
        heat = any("thermal" in p for p in prot)
        return {"level": "critical", "zone": zone, "text": "The card is slowing itself down to protect itself"
                + (" from heat" if heat else " (power)") + "."}
    if zone == "limit":
        return {"level": "critical", "zone": zone, "text": f"At its limit: the card slows itself down at {z['max']} °C."}
    if zone == "hot":
        return {"level": "serious", "zone": zone, "text": f"Hot: still inside the maker's limit of {z['max']} °C, but with little room left."}
    notes = []
    level = "good"
    if zone == "warm":
        notes.append("warm, which is fine for hard work")
    if lim.get("power_set") and watts is not None and watts > lim["power_set"] * 1.12:
        level = "warning"
        notes.append("drawing more than the power limit that was set")
    if lim.get("vram_mb") and mem_used is not None and mem_used / lim["vram_mb"] >= MEMORY_FULL:
        level = "warning"
        notes.append("its memory is full, so work gets slow")
    if level == "good":
        return {"level": "good", "zone": zone, "text": "Inside its safe zones" + (f" ({notes[0]})." if notes else ".")}
    return {"level": level, "zone": zone, "text": cap1("; ".join(notes)) + "."}


def cap1(s):
    return s[:1].upper() + s[1:]
