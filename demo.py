#!/usr/bin/env python3
"""Made-up data for `control_app.py --demo`: the whole page with an invented GPU machine and invented programs.

For trying the app without a GPU machine, for screenshots that show nothing of your own setup, and for
seeing the states that are rare in real life (a hot card, the heat guard, a mode in force). Nothing is read
from or sent to a real machine, and the buttons change nothing.

Pick a scene with ?scene=NAME in the address: working (default), hot, guard, gaming, quiet, idle, asleep.
"""
import math
import random
import time

import gpudata
import modes
import pc5090

SCENES = ("working", "hot", "guard", "gaming", "quiet", "idle", "asleep")
PROGRAMS = [("Chat page", 0, "Live questions from phones and laptops at home"), ("Document reader", 1, "Reads and sorts long PDFs"),
            ("Code helper", 5, "First drafts of scripts"), ("Photo captions", 6, "Runs when nothing else needs the GPU")]
MODELS = {"qwen3.8:27b": 17.7, "qwen4:35b": 37.0, "bge-m3": 1.2}
CARD = {"name": "NVIDIA GeForce RTX 5090", "sub_device_id": "0x00000000", "vbios": "98.02.2E.00.01", "power_min": 400, "power_max": 600,
        "power_default": 600, "rel_slowdown": -2.0, "rel_shutdown": -5.0, "tmax_samples": [90.0, 90.2, 89.8, 90.1]}
CAP = 450
T0 = time.time()


def wave(now, period, lo, hi, phase=0.0):
    return lo + (hi - lo) * (0.5 + 0.5 * math.sin((now + phase) / period * 2 * math.pi))


def reading(scene, now):
    """[temp, watts, util, mem MB, fan %]"""
    if scene == "asleep":
        return None
    if scene in ("idle", "quiet", "guard"):
        cool = scene == "guard"
        return [round(wave(now, 40, 70, 74) if cool else wave(now, 60, 39, 42)), round(wave(now, 17, 24, 31), 1), round(wave(now, 9, 0, 3)),
                2100 if cool else 1400, 62 if cool else 0]
    if scene == "hot":
        return [round(wave(now, 50, 84, 86)), round(wave(now, 7, 438, 452), 1), round(wave(now, 5, 96, 100)), 30800, 88]
    if scene == "gaming":
        return [round(wave(now, 45, 66, 71)), round(wave(now, 6, 340, 430), 1), round(wave(now, 4, 78, 97)), 14200, 58]
    return [round(wave(now, 70, 63, 67)), round(wave(now, 8, 405, 448), 1), round(wave(now, 6, 90, 99)), 21900, 47]


def state(scene="working", now=None):
    now = now or time.time()
    scene = scene if scene in SCENES else "working"
    r = reading(scene, now)
    awake = r is not None
    lim = gpudata.limits(dict(CARD, power_limit=CAP, gpu_mem_total=32607), {"cap_watts": CAP})
    z = gpudata.zones(lim)
    lo, hi = gpudata.guard_bounds(lim)
    guard = gpudata.guard_temp(lim)
    md = modes.validate({"modes": [{"id": "gaming", "name": "Gaming mode", "icon": "🎮", "hours": 3},
                                   {"id": "quiet", "name": "Quiet mode", "icon": "🌙", "hours": 8},
                                   {"id": "movie", "name": "Movie night", "icon": "🎬", "hours": 2}],
                         "schedule": [{"mode": "quiet", "on": True, "from": "23:00", "to": "07:00", "days": [0, 1, 2, 3, 4, 5, 6]},
                                      {"mode": "movie", "on": True, "from": "20:00", "to": "22:00", "days": [4, 5]}]})
    hold = None
    if scene == "guard":
        hold = {"kind": "heat", "since": now - 95, "until": None, "why": f"the GPU reached {guard + 1} °C (heat guard at {guard} °C)"}
    elif scene == "gaming":
        hold = {"kind": "reserve", "since": now - 1500, "until": now + 9300, "why": "Gaming mode"}
    elif scene == "quiet":
        hold = {"kind": "reserve", "since": now - 3600, "until": now + 6 * 3600, "why": "Quiet mode"}
    working = scene in ("working", "hot")
    events = {k: False for k in gpudata.EVENT_FLAGS}
    events["sw_power_cap"] = working
    pc = {"state": "awake" if awake else "asleep", "since": now - (5400 if awake else 7200), "certain": True, "ai_ready": awake,
          "gpu_temp": r and r[0], "gpu_watts": r and r[1], "power_limit": CAP if awake else None, "gpu_util": r and r[2],
          "gpu_mem_used": r and r[3], "gpu_mem_total": 32607, "gpu_fan": r and r[4], "driver": "621.40", "disk_free_gb": 412,
          "procs": [], "direct": {}, "loaded": ["qwen3.8:27b"] if working else [], "busy": working, "updated": now - 8, "last_seen": now - 8,
          "disks": [{"d": "C:", "free": 412, "size": 930}, {"d": "D:", "free": 21, "size": 931}], "gpu_tlimit": r and lim["temp_max"] - r[0]}
    if working:
        pc["procs"] = [{"name": "ollama.exe", "kind": "ai", "util": r[2], "vram": 20300}, {"name": "Desktop", "kind": "desktop", "util": 1, "vram": 1400}]
    if scene == "gaming":
        pc["direct"] = {"Racing game": {"since": now - 1500, "util": r[2], "vram": 12800, "ai": False}}
        pc["procs"] = [{"name": "Racing game", "kind": "app", "util": r[2], "vram": 12800}, {"name": "Desktop", "kind": "desktop", "util": 1, "vram": 1400}]
    hub_live = {"updated": now, "working": [], "waiting": [], "queued": 0}
    if working:
        hub_live["working"] = [{"client": "Document reader", "model": "qwen3.8:27b", "secs": 41}]
        hub_live["waiting"] = [{"client": "Photo captions", "why": "Document reader goes first", "secs": 380}]
        hub_live["queued"] = 3
    elif hold:
        hub_live["waiting"] = [{"client": "Document reader", "why": "projects are paused", "secs": now - hold["since"]}]
    programs = [{"name": n, "rank": rank, "what": what, "new": False, "first_seen": now - 40 * 86400, "seen_as": "",
                 "today_secs": s, "today_requests": q, "last_used": now - ago}
                for (n, rank, what), s, q, ago in zip(PROGRAMS, (840, 9200, 1500, 0), (61, 1904, 212, 0), (600, 20, 7200, 90000))]
    active = modes.by_name(md, hold["why"]) if hold and hold["kind"] == "reserve" else None
    nxt = modes.next_window(md, now)
    card = dict(lim, zones=z, known=True, tlimit=pc["gpu_tlimit"], events=events if awake else None,
                counters={"sw_power_cap": 15200, "sw_thermal_slowdown": 0, "hw_thermal_slowdown": 0, "hw_power_brake_slowdown": 0},
                guard={"on": True, "temp": guard, "min": lo, "max": hi, "default": guard, "resume": guard - gpudata.RESUME_BELOW_GUARD},
                verdict=gpudata.check(lim, r[0], r[1], r[3], events) if awake else None,
                guidance=gpudata.DATA.get("guidance") or [], checked=gpudata.DATA.get("checked"))
    return {"now": now, "demo": scene, "pc": pc, "hub": hub_live, "hold": hold, "programs": programs,
            "settings": dict(pc5090.DEFAULT_SETTINGS, auto_yield=True, heat_guard=True, heat_guard_temp=None, notify_alerts=True),
            "cap_watts": CAP, "cap_config": CAP, "models": MODELS, "fit": {n: gpudata.model_fit(g, 32607) for n, g in MODELS.items()},
            "temps": {time.strftime("%Y-%m-%d", time.localtime(now - i * 86400)): t for i, t in enumerate((67, 71, 69, 74, 66, 70, 72))},
            "services": {"controller": True, "monitor": True, "webui": True}, "timeline_at": 1,
            "colors": {"Chat page": 1, "Document reader": 2, "Code helper": 3, "Photo captions": 4, "At the PC": 5},
            "webui": {"name": "Chat page", "port": 8080}, "history_from": now - 20 * 86400, "card": card,
            "modes": {"modes": md["modes"], "schedule": md["schedule"], "active": active and active["id"],
                      "next": nxt and {"name": nxt[0]["name"], "icon": nxt[0]["icon"], "at": nxt[1]},
                      "icons": list(modes.ICONS), "max_hours": modes.MAX_HOURS},
            "machine": {"name": "gpu-pc", "os": "windows"}}


def live(scene, since, now=None):
    now = now or time.time()
    out, t = [], max(since, now - 300)
    t = math.floor(t / 2) * 2 + 2
    while t <= now:
        r = reading(scene, t)
        if r:
            out.append([t] + r)
        t += 2
    return out


def _busy_at(ts):
    """A made-up day: the Document reader works through the night, a game in the evening, quiet around midday."""
    h = time.localtime(ts).tm_hour + time.localtime(ts).tm_min / 60
    if 0 <= h < 6.5:
        return "Document reader"
    if 9 <= h < 10.5 or 14 <= h < 15:
        return "Code helper"
    if 20 <= h < 22:
        return "At the PC: Racing game"
    if 11 <= h < 11.3 or 16 <= h < 16.4:
        return "Chat page"
    return None


def history(key, ranges):
    span = ranges[key]
    end = time.time()
    start = end - span
    n = 240 if span > 3600 else 120
    step = span / n
    rnd = random.Random(7)
    out = {"range": key, "start": start, "end": end, "step": step, "temp": [], "watts": [], "watts_max": [], "util": [], "mem": []}
    who, cur = [], None
    for b in range(n):
        ts = start + (b + 0.5) * step
        name = _busy_at(ts)
        hour = time.localtime(ts).tm_hour
        if name is None and (2 <= hour < 3 or 12 <= hour < 14 or 17 <= hour < 19):  # asleep: no readings
            for k in ("temp", "watts", "watts_max", "util", "mem"):
                out[k].append(None)
        else:
            busy = name is not None
            w = rnd.uniform(395, 445) if busy else rnd.uniform(22, 34)
            out["temp"].append(round(rnd.uniform(62, 70) if busy else rnd.uniform(38, 44)))
            out["watts"].append(round(w))
            out["watts_max"].append(round(w + rnd.uniform(4, 22)))
            out["util"].append(round(rnd.uniform(88, 99) if busy else rnd.uniform(0, 4)))
            out["mem"].append(round(rnd.uniform(19, 22) if busy else 1.4, 1))
        if cur and cur[2] == name:
            cur[1] = b + 1
        else:
            cur = [b, b + 1, name]
            who.append(cur)
    out["who"] = [[w[0], w[1], w[2], "At the PC" if w[2].startswith("At the PC") else w[2]] for w in who if w[2]]
    out["holds"] = [[end - span * 0.22, end - span * 0.16, "reserve", "Gaming mode"]] if span >= 6 * 3600 else []
    out["colors"] = state()["colors"]
    return out


def usage(days=14):
    rnd = random.Random(11)
    labels = [time.strftime("%Y-%m-%d", time.localtime(time.time() - i * 86400)) for i in range(days - 1, -1, -1)]
    progs = []
    for name, top in (("Document reader", 7.5), ("Code helper", 2.2), ("Chat page", 0.6), ("At the PC", 2.0), ("Photo captions", 1.4)):
        hours = [round(max(0, rnd.uniform(-0.3, 1) * top), 2) for _ in labels]
        progs.append({"name": name, "hours": hours, "requests": [int(x * 210) for x in hours]})
    return {"days": labels, "programs": progs, "colors": state()["colors"]}


def timeline():
    now = time.time()
    lines = [(86400 + 3600 * 9, "☀️", "PC woke up (woken from the Mac)"), (86400 + 3600 * 8, "🤖", "AI used: 212 requests from Code helper (qwen3.8:27b), about 25 min of work"),
             (3600 * 22, "🎮", "Gaming mode until 23:30: projects wait"), (3600 * 21.9, "🎮", "At the PC: Racing game used the GPU for 1 h 28 min"),
             (3600 * 20.4, "▶️", "AI tasks resumed"), (3600 * 20.3, "🌙", "Quiet mode until 07:00: projects wait"),
             (3600 * 13, "▶️", "Projects carried on by themselves (the time was up)"),
             (3600 * 12.9, "🤖", "AI used: 1904 requests from Document reader (qwen3.8:27b), about 2 h 33 min of work"),
             (3600 * 3, "🌡️", "Heat guard paused projects: the GPU reached 84 °C (heat guard at 83 °C)"),
             (3600 * 2.8, "▶️", "Projects carried on by themselves (the GPU has cooled down)"), (1500, "🤖", "AI used: 61 requests from Chat page (qwen3.8:27b), about 14 min of work")]
    return [[round(now - ago), icon, text] for ago, icon, text in sorted(lines, reverse=True)]


def summary(period):
    now = time.time()
    span = {"night": 9 * 3600, "today": 14 * 3600, "yesterday": 86400, "7d": 7 * 86400}.get(period, 9 * 3600)
    k = span / (9 * 3600)
    return {"period": period, "start": now - span, "end": now, "awake_secs": round(7.6 * 3600 * k), "busy_secs": round(6.4 * 3600 * k),
            "energy_kwh": round(2.9 * k, 1), "temp_max": [71, now - span * 0.4], "watts_max": 452, "watts_busy": 428,
            "zone_secs": {"normal": round(7.5 * 3600 * k), "warm": round(0.1 * 3600 * k), "hot": 0, "limit": 0},
            "programs": [{"name": "Document reader", "secs": round(5.9 * 3600 * k)}, {"name": "Chat page", "secs": round(0.5 * 3600 * k)}],
            "events": [l for l in timeline() if l[0] >= now - span],
            "text": "The PC was awake for 7 h 36 min and the GPU worked for 6 h 24 min of that. Hottest: 71 °C, inside its safe zones. "
                    "The GPU used about 2.9 kWh."}


def security():
    item = lambda level, where, title, text, fix=None: {"level": level, "where": where, "title": title, "text": text, "fix": fix}
    return {"at": time.time() - 120, "took": 2.4, "level": "warning", "mac_address": "192.168.1.20", "items": [
        item("good", "mac", "Mac firewall is on", "Stealth mode is on too: this Mac does not answer strangers on the network."),
        item("good", "mac", "The control app answers this Mac only", "Port 5090 is not reachable from other devices."),
        item("good", "mac", "Nobody can sign in to this Mac over the network", "Remote Login (SSH) is off."),
        item("good", "pc", "Signed in with this Mac's key", "No password was sent or stored."),
        item("good", "pc", "Passwords are refused over SSH", "Only a trusted key gets in."),
        item("good", "pc", "Windows firewall is on", "For home, work and public networks."),
        item("warning", "pc", "The AI service is open wider than this Mac", "Port 11434 also accepts: Any. Only this Mac (192.168.1.20) needs it.",
             {"title": "Let only this Mac in", "where": "On the PC, in PowerShell as Administrator",
              "script": "Set-NetFirewallRule -Name 'Ollama-In' -RemoteAddress 192.168.1.20"}),
        item("good", "pc", "Graphics card found", "NVIDIA GeForce RTX 5090, 32607 MiB")]}


def guide(os_name="windows", host="", user=""):
    key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExampleKeyForTheDemo gpu-machine"
    host = host or "192.168.1.50"
    if os_name == "linux":
        device = [{"title": "Let this Mac in, and nobody else", "script": f'sudo sh linux/setup-gpu-box.sh 192.168.1.20 "{key}"',
                   "does": "Installs the SSH server if needed, trusts this Mac's key, turns password sign-in off, and sets the firewall to let only this Mac in."}]
    else:
        device = [{"title": "One command does the whole PC side", "script": f'.\\setup.ps1 -MacIP 192.168.1.20 -PublicKey "{key}" -CapWatts 450',
                   "does": "SSH for this Mac only, the AI service for this Mac only, wake-on-LAN, sleep when idle and the power limit."}]
    return {"os": "linux" if os_name == "linux" else "windows", "mac_address": "192.168.1.20", "keys": [{"file": "gpu_machine", "kind": "ssh-ed25519"}],
            "key_file": "~/.ssh/gpu_machine", "has_own_key": True, "device": device,
            "device_where": "On the other machine, as administrator, in this tool's folder.",
            "ssh_config": f"Host gpu-pc\n  HostName {host}\n  User {user or 'me'}\n  IdentityFile ~/.ssh/gpu_machine\n  IdentitiesOnly yes",
            "config_json": "{}", "target": "", "current": "gpu-pc"}
