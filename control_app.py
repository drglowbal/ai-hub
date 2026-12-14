#!/usr/bin/env python3
"""5090 Control: the page behind the control app, served to this Mac only.

Open the "5090 Control" app, or http://127.0.0.1:5090 in a browser on this Mac. It shows
the GPU live (temperature, power, how busy, memory, fan), who is using it through the Mac
and at the PC itself, the queue and the priority order, history charts, usage per
program and the activity log; and it has the controls: wake, sleep, stop for a while,
reserve, resume, modes and their schedule, the heat guard, and the order of the programs. It also shows the
card's safe zones (gpudata.py), a summary of a night or a day, a security check of both machines and a
guide for connecting a GPU machine (security.py).

`control_app.py --demo` serves the same page with an invented GPU machine on the next port (demo.py):
nothing is read from or sent to a real machine, and the buttons change nothing.

Safety:
  - listens on 127.0.0.1 only, and refuses requests that were not addressed to it by
    that name (so a web page cannot reach it through a made-up domain name)
  - every change needs the token the page was served with, a request that comes from
    the page itself, and a JSON body: another web page open in a browser cannot press
    the buttons
  - changes run the same pc5090.py commands as the menu; what the page sends is checked
    against fixed lists first
  - names shown on the page (programs, models, Windows program names) are treated as
    plain text, never as HTML
"""
import base64
import bisect
import hmac
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import demo
import gpudata
import hub
import modes
import pc5090
import security
from eventlog import EventLog, UNNAMED

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "app")
DEMO = "--demo" in sys.argv
PORT = int(pc5090.CONFIG.get("app_port", 5090)) + (1 if DEMO else 0)
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
TOKEN = secrets.token_urlsafe(32)
STATE = pc5090.STATE
COLORS_FILE = os.path.join(STATE, "app_colors.json")
SPAN_DAYS = 31
RANGES = {"1h": 3600, "6h": 6 * 3600, "24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}
WHEN = re.compile(r"^(\d{1,2}h(\d{1,2}m)?|\d{1,3}m|\d{1,2}:\d{2})$")
RANKS = ("live", "1", "2", "3", "4", "normal", "last", "off")
PERIODS = ("night", "today", "yesterday", "7d")
SECURITY_FILE = os.path.join(STATE, "security_check.json")
TESTED = {}   # (host, user, os) -> (time, network card address) of connection tests that passed, for "save this machine"
AT_PC = "At the PC"  # every program used at the PC itself shares one colour; its own name is in the text


def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def dur(secs):
    secs = max(0, int(round(secs)))
    if secs < 60:
        return f"{secs} s"
    mins = round(secs / 60)
    return f"{mins} min" if mins < 60 else f"{mins // 60} h {mins % 60} min"


def period_bounds(period, now):
    """Start and end of "night" (22:00 to 07:00, the latest one that has begun), "today", "yesterday" or "7d"."""
    day = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "today":
        return day.timestamp(), now
    if period == "yesterday":
        return (day - timedelta(days=1)).timestamp(), day.timestamp()
    if period == "7d":
        return now - 7 * 86400, now
    if datetime.fromtimestamp(now).hour >= 22:
        return day.replace(hour=22).timestamp(), now
    return (day - timedelta(days=1)).replace(hour=22).timestamp(), min(now, day.replace(hour=7).timestamp())


def card_limits(st):
    return gpudata.limits(dict(st.get("card") or {}, power_limit=st.get("power_limit"), gpu_mem_total=st.get("gpu_mem_total")),
                          pc5090.CONFIG)


def named_since():
    try:
        with open(hub.NAMES_SINCE) as f:
            return float(f.read())
    except (OSError, ValueError):
        return 0


# ---------- what the page shows ----------

class Data:
    """Reads the files the proxy and the monitor keep; nothing here talks to the PC."""

    def __init__(self):
        self.lock = threading.Lock()
        self.log = EventLog(pc5090.EVENTS, named_since(), keep_spans_days=SPAN_DAYS)
        self.gpu, self.gpu_ts = [], []       # rows of gpu_history.jsonl, and their times
        self._gpu_offset = 0
        self._cache = {}
        self._services = (0, {})

    def refresh(self):
        with self.lock:
            self.log.refresh()
            path = os.path.join(STATE, "gpu_history.jsonl")
            try:
                size = os.path.getsize(path)
            except OSError:
                return
            if size < self._gpu_offset:  # the monitor trimmed the file: read it again
                self.gpu, self.gpu_ts, self._gpu_offset = [], [], 0
            if size > self._gpu_offset:
                with open(path, "rb") as f:
                    f.seek(self._gpu_offset)
                    data = f.read()
                end = data.rfind(b"\n") + 1
                for line in data[:end].splitlines():
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, list) and len(row) >= 5:
                        self.gpu.append(row)
                        self.gpu_ts.append(row[0])
                self._gpu_offset += end

    def group(self, name):
        return AT_PC if name.startswith("At the PC: ") or name.startswith("AI used ") else name

    def colors(self, names):
        """A fixed colour slot (1-8) for each program; once given, a slot is never passed to another program."""
        saved = read_json(COLORS_FILE, {}) or {}
        changed = False
        for n in names:
            n = self.group(n)
            if n not in saved and n != UNNAMED:
                used = set(saved.values())
                free = [i for i in range(1, 9) if i not in used]
                saved[n] = free[0] if free else 0  # 0: no colour left, drawn as "Other"
                changed = True
        if changed:
            tmp = COLORS_FILE + ".tmp"
            with open(tmp, "w") as f:
                json.dump(saved, f)
            os.replace(tmp, COLORS_FILE)
        return saved

    def services(self):
        t, last = self._services
        if time.time() - t < 20:
            return last

        def listening(port):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.4):
                    return True
            except OSError:
                return False
        st = read_json(pc5090.os.path.join(STATE, "pc_state.json"), {}) or {}
        out = {"controller": listening(11435), "monitor": time.time() - st.get("updated", 0) < 120,
               "webui": listening(int(pc5090.CONFIG.get("webui_port", 8080)))}
        self._services = (time.time(), out)
        return out

    def state(self):
        self.refresh()
        now = time.time()
        st = read_json(os.path.join(STATE, "pc_state.json"), {}) or {}
        live = read_json(hub.HUB_STATE, {}) or {}
        if now - live.get("updated", 0) > 60:
            live = {"stale": True, "working": [], "waiting": []}
        clients = hub.Registry().clients()
        today = time.strftime("%Y-%m-%d")
        with self.lock:
            used_today = dict(self.log.days.get(today, {}))
            last_used = dict(self.log._end)
        programs = []
        for name, c in sorted(clients.items(), key=lambda kv: (kv[1].get("rank", hub.NORMAL), kv[0].lower())):
            u = used_today.get(name, {})
            programs.append({"name": name, "rank": c.get("rank", hub.NORMAL), "what": c.get("what", ""),
                             "new": bool(c.get("new")), "first_seen": c.get("first_seen"), "seen_as": c.get("seen_as", ""),
                             "today_secs": round(u.get("secs", 0)), "today_requests": u.get("requests", 0),
                             "last_used": last_used.get(name)})
        sizes = hub.model_sizes()
        try:
            timeline_at = os.path.getmtime(os.path.join(STATE, "timeline.json"))
        except OSError:
            timeline_at = 0
        keys = ("state", "since", "certain", "ai_ready", "gpu_temp", "gpu_watts", "power_limit", "gpu_util", "gpu_mem_used",
                "gpu_mem_total", "gpu_fan", "driver", "disk_free_gb", "procs", "direct", "loaded", "busy", "updated", "last_seen",
                "disks", "gpu_tlimit")
        settings = pc5090.settings()
        awake = st.get("state") == "awake"
        lim = card_limits(st)
        lo, hi = gpudata.guard_bounds(lim)
        guard = gpudata.guard_temp(lim, settings["heat_guard_temp"])
        card = dict(lim, zones=gpudata.zones(lim), known=bool((st.get("card") or {}).get("name")),
                    tlimit=st.get("gpu_tlimit") if awake else None, events=st.get("gpu_events") if awake else None,
                    counters=st.get("gpu_counters"),
                    guard={"on": settings["heat_guard"], "temp": guard, "min": lo, "max": hi, "default": gpudata.guard_temp(lim),
                           "resume": guard - gpudata.RESUME_BELOW_GUARD},
                    verdict=gpudata.check(lim, st.get("gpu_temp"), st.get("gpu_watts"), st.get("gpu_mem_used"),
                                          st.get("gpu_events")) if awake and st.get("gpu_temp") is not None else None,
                    guidance=gpudata.DATA.get("guidance") or [], checked=gpudata.DATA.get("checked"))
        hold = pc5090.current_hold()
        md = modes.load()
        active = modes.by_name(md, hold.get("why")) if hold and hold.get("kind") == "reserve" else None
        nxt = modes.next_window(md, now)
        models = {n: round(b / 1e9, 1) for n, b in sizes.items()}
        return {"now": now, "pc": {k: st.get(k) for k in keys}, "hub": live, "hold": hold,
                "programs": programs, "settings": settings, "cap_watts": pc5090.cap_watts(), "cap_config": pc5090.CAP_WATTS,
                "card": card, "fit": {n: gpudata.model_fit(gb, lim.get("vram_mb")) for n, gb in models.items()},
                "modes": {"modes": md["modes"], "schedule": md["schedule"], "active": active and active["id"],
                          "next": nxt and {"name": nxt[0]["name"], "icon": nxt[0]["icon"], "at": nxt[1]},
                          "icons": list(modes.ICONS), "max_hours": modes.MAX_HOURS},
                "machine": {"name": pc5090.SSH_HOST, "os": (pc5090.CONFIG.get("os") or "windows")},
                "models": models,
                "temps": read_json(os.path.join(STATE, "gpu_max_temps.json"), {}) or {},
                "services": self.services(), "timeline_at": timeline_at,
                "colors": self.colors([p["name"] for p in programs] + [AT_PC]),
                "webui": {"name": pc5090.CONFIG.get("webui_name", "Open WebUI"), "port": int(pc5090.CONFIG.get("webui_port", 8080))},
                "history_from": self.gpu_ts[0] if self.gpu_ts else None}

    def history(self, key):
        """GPU readings and who used the GPU, cut into at most 240 equal steps for one chart width."""
        self.refresh()
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < (10 if key == "1h" else 30):
            return hit[1]
        span = RANGES[key]
        end = time.time()
        start = end - span
        n = 240 if span > 3600 else 120
        step = span / n
        with self.lock:
            rows = self.gpu[bisect.bisect_left(self.gpu_ts, start):]
            i = bisect.bisect_left(self.log.span_ends, start)
            spans = self.log.spans[i:]
            others = [e for e in self.log.others if e["kind"] in ("stop", "resume") and e["ts"] >= start - 14 * 86400]
        # readings: the highest temperature and the average power and load of each step
        acc = [None] * n
        for r in rows:
            b = min(n - 1, int((r[0] - start) / step))
            a = acc[b]
            if a is None:
                a = acc[b] = [0, 0, 0, 0, 0, 0]  # count, max temp, sum watts, max watts, sum util, max mem
            a[0] += 1
            a[1] = max(a[1], r[1] or 0)
            a[2] += r[2] or 0
            a[3] = max(a[3], r[2] or 0)
            a[4] += r[3] or 0
            a[5] = max(a[5], r[4] or 0)
        out = {"range": key, "start": start, "end": end, "step": step,
               "temp": [a and a[1] for a in acc], "watts": [a and round(a[2] / a[0]) for a in acc],
               "watts_max": [a and a[3] for a in acc], "util": [a and round(a[4] / a[0]) for a in acc],
               "mem": [a and round(a[5] / 1000, 1) for a in acc]}
        # who: the program that used the GPU most in each step, joined into stretches
        use = [None] * n
        for s0, s1, name in spans:
            s0 = max(s0, start)
            b0, b1 = int((s0 - start) / step), min(n - 1, int((s1 - start) / step))
            for b in range(max(0, b0), b1 + 1):
                lo, hi = start + b * step, start + (b + 1) * step
                secs = min(s1, hi) - max(s0, lo)
                if secs > 0:
                    d = use[b] if use[b] is not None else {}
                    use[b] = d
                    d[name] = d.get(name, 0) + secs
        who, cur = [], None
        for b in range(n):
            d = use[b]
            name = None
            if d and sum(d.values()) >= max(3, step * 0.04):
                name = max(d, key=d.get)
            if cur and cur[2] == name:
                cur[1] = b + 1
            else:
                cur = [b, b + 1, name]
                who.append(cur)
        out["who"] = [[w[0], w[1], w[2], self.group(w[2])] for w in who if w[2]]
        # stops and reservations in the range
        holds, open_ = [], None
        for e in others:
            if e["kind"] == "stop":
                open_ = e
            elif open_:
                holds.append([open_["ts"], e["ts"], open_.get("hold", "stop"), open_.get("why", "")])
                open_ = None
        if open_ and pc5090.read_hold():
            holds.append([open_["ts"], end, open_.get("hold", "stop"), open_.get("why", "")])
        out["holds"] = [[max(h[0], start), min(h[1], end), h[2], h[3]] for h in holds if h[1] > start]
        out["colors"] = self.colors([w[2] for w in who if w[2]])
        self._cache[key] = (time.time(), out)
        return out

    def usage(self, days=14):
        self.refresh()
        with self.lock:
            all_days = dict(self.log.days)
        labels = [time.strftime("%Y-%m-%d", time.localtime(time.time() - i * 86400)) for i in range(days - 1, -1, -1)]
        totals = {}
        for d in labels:
            for name, u in all_days.get(d, {}).items():
                g = self.group(name)
                t = totals.setdefault(g, {"hours": [0.0] * days, "requests": [0] * days, "sum": 0})
                i = labels.index(d)
                t["hours"][i] = round(t["hours"][i] + u["secs"] / 3600, 2)
                t["requests"][i] += u["requests"]
                t["sum"] += u["secs"]
        names = sorted(totals, key=lambda k: -totals[k]["sum"])
        return {"days": labels, "programs": [{"name": k, "hours": totals[k]["hours"], "requests": totals[k]["requests"]}
                                             for k in names], "colors": self.colors(names)}

    def timeline(self):
        return read_json(os.path.join(STATE, "timeline.json"), []) or []

    def summary(self, period):
        """What the GPU did in a period: hours awake and working, the hottest moment, time in each zone, the
        energy the GPU used, who used it, and the lines of the log. Read from what is already on file."""
        self.refresh()
        now = time.time()
        start, end = period_bounds(period, now)
        st = read_json(os.path.join(STATE, "pc_state.json"), {}) or {}
        z = gpudata.zones(card_limits(st))
        with self.lock:
            rows = self.gpu[bisect.bisect_left(self.gpu_ts, start):bisect.bisect_right(self.gpu_ts, end)]
            i = bisect.bisect_left(self.log.span_ends, start)
            spans = [x for x in self.log.spans[i:] if x[0] < end]
        awake = busy = joules = busy_joules = wmax = 0
        zone_secs = {"normal": 0, "warm": 0, "hot": 0, "limit": 0}
        top = None
        for k, r in enumerate(rows):
            dt = (rows[k + 1][0] if k + 1 < len(rows) else min(end, r[0] + 45)) - r[0]
            if dt > 180 or dt < 0:   # a gap: the PC slept in between
                dt = 45
            temp, watts, util = r[1] or 0, r[2] or 0, r[3] or 0
            awake += dt
            joules += watts * dt
            if util > 20 or watts > 150:
                busy += dt
                busy_joules += watts * dt
            zone_secs[gpudata.zone_of(temp, z)] += dt
            if top is None or temp > top[0]:
                top = [temp, r[0]]
            wmax = max(wmax, watts)
        progs = {}
        for s0, s1, name in spans:
            secs = min(s1, end) - max(s0, start)
            if secs > 0:
                g = self.group(name)
                progs[g] = progs.get(g, 0) + secs
        events = [l for l in self.timeline() if start <= l[0] <= end][-80:]
        if not rows:
            text = "No readings in this time: the PC was asleep or off." if not progs else "The GPU was used, but no readings were kept for this time."
        else:
            text = f"The PC was awake for {dur(awake)}" + (f" and the GPU worked for {dur(busy)} of that. " if busy >= 60 else ", and the GPU had nothing to do. ")
            zone = gpudata.zone_of(top[0], z)
            text += f"Hottest: {round(top[0])} °C, " + {"normal": "inside its safe zones", "warm": "warm, which is fine for hard work",
                                                         "hot": "in the hot zone", "limit": "at the card's limit"}[zone] + ". "
            text += f"The GPU used about {joules / 3.6e6:.1f} kWh."
        return {"period": period, "start": start, "end": end, "awake_secs": round(awake), "busy_secs": round(busy),
                "energy_kwh": round(joules / 3.6e6, 2), "temp_max": top, "watts_max": round(wmax),
                "watts_busy": round(busy_joules / busy) if busy else None, "zone_secs": {k: round(v) for k, v in zone_secs.items()},
                "programs": [{"name": k, "secs": round(v)} for k, v in sorted(progs.items(), key=lambda kv: -kv[1])],
                "events": events, "text": text, "colors": self.colors(list(progs))}


# ---------- live readings while the page is open ----------

class LiveFeed(threading.Thread):
    """A GPU reading every 2 seconds while somebody is looking at the page and the PC is awake. One SSH session
    runs a loop on the PC that ends by itself after 80 seconds, so nothing is left running there when the page
    is closed; while the page stays open the Mac starts the next one."""
    LOOP = ("for($i=0;$i -lt 40;$i++){ nvidia-smi --query-gpu=temperature.gpu,power.draw,utilization.gpu,memory.used,"
            "fan.speed --format=csv,noheader,nounits; Start-Sleep -Milliseconds 1900 }")

    def __init__(self):
        super().__init__(daemon=True)
        self.samples = deque(maxlen=450)  # 15 minutes
        self.wanted = 0
        self.proc = None

    def want(self):
        self.wanted = time.time()

    def since(self, ts):
        return [s for s in list(self.samples) if s[0] > ts]

    def run(self):
        enc = base64.b64encode(("$ProgressPreference='SilentlyContinue'; " + self.LOOP).encode("utf-16-le")).decode()
        while True:
            try:
                st = read_json(os.path.join(STATE, "pc_state.json"), {}) or {}
                if time.time() - self.wanted > 15 or st.get("state") != "awake":
                    time.sleep(1)
                    continue
                self.proc = subprocess.Popen(
                    ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", pc5090.SSH_HOST,
                     f"powershell -NoProfile -EncodedCommand {enc}"],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True)
                threading.Thread(target=self._watch, args=(self.proc,), daemon=True).start()
                for line in self.proc.stdout:
                    parts = [x.strip() for x in line.split(",")]
                    if len(parts) != 5:
                        continue
                    try:
                        vals = [None if p.startswith("[") else float(p) for p in parts]
                    except ValueError:
                        continue
                    self.samples.append([round(time.time(), 1)] + vals)
                self.proc.wait()
                time.sleep(1 if self.proc.returncode == 0 else 8)
            except Exception as e:
                pc5090.log(f"control app: live readings failed: {e}")
                time.sleep(10)

    def _watch(self, proc):
        """Hang up when nobody is looking any more."""
        while proc.poll() is None:
            if time.time() - self.wanted > 15:
                proc.terminate()
                return
            time.sleep(1)


# ---------- the controls ----------

def clean_why(text):
    return re.sub(r"[^\w .,'()!?&+/:-]", "", str(text or ""))[:80].strip().lstrip("-").strip()


def do(body):
    """Run one of the fixed commands. Returns (ok, message) or (ok, message, more for the page)."""
    action = body.get("action")
    cli = [sys.executable, os.path.join(HERE, "pc5090.py")]
    if DEMO:
        if action == "test_connection":
            return True, "Demo", {"result": {"ok": True, "items": demo.security()["items"][3:6], "mac": "0C:9D:92:00:00:01"}}
        if action == "security_check":
            return True, "Demo", {"result": demo.security()}
        return True, "This is the demo: nothing was changed."
    if action in ("wake", "sleep", "shutdown", "resume", "restart", "unload"):
        args = [action]
    elif action == "mode":
        mode = modes.find(modes.load(), str(body.get("id") or ""))
        when = str(body.get("when") or "")
        if not mode:
            return False, "That mode does not exist."
        if when and not WHEN.match(when):
            return False, "That time was not understood."
        args = ["mode", mode["id"]] + ([when] if when else [])
    elif action == "modes_save":
        try:
            modes.save({"modes": body.get("modes"), "schedule": body.get("schedule")})
        except ValueError as e:
            return False, str(e)[:1].upper() + str(e)[1:] + "."
        pc5090.record("setting", name="modes", value=None)
        return True, "Saved"
    elif action == "security_check":
        result = security.run_check()
        tmp = SECURITY_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(result, f)
        os.replace(tmp, SECURITY_FILE)
        return True, "Checked", {"result": result}
    elif action == "make_key":
        return security.make_key()
    elif action == "test_connection":
        host, user = str(body.get("host") or "").strip(), str(body.get("user") or "").strip()
        os_name = "linux" if body.get("os") == "linux" else "windows"
        result = security.test_connection(host, user, os_name)
        if result.get("ok") and result.get("mac"):
            TESTED[(host, user, os_name)] = (time.time(), result["mac"])
        return True, "Tested", {"result": result}
    elif action == "save_device":
        key = (str(body.get("host") or "").strip(), str(body.get("user") or "").strip(), "linux" if body.get("os") == "linux" else "windows")
        t, mac = TESTED.get(key, (0, None))
        if time.time() - t > 900:
            return False, "Test the connection first: a machine is only saved right after it passed every check."
        return security.save_device(key[0], key[1], key[2], mac)
    elif action == "stop":
        when = str(body.get("when") or "")
        if when and not WHEN.match(when):
            return False, "That time was not understood."
        args = ["stop"] + ([when] if when else []) + (["from the control app"] if when else [])
    elif action == "reserve":
        when = str(body.get("when") or "")
        if not WHEN.match(when):
            return False, "That time was not understood."
        args = ["reserve", when, clean_why(body.get("why")) or "reserved from the control app"]
    elif action in ("priority", "forget"):
        name = str(body.get("name") or "")
        if name not in hub.Registry().clients() or name.startswith("-"):
            return False, "That program is not on the list."
        if action == "forget":
            args = ["priority", name, "--forget"]
        else:
            rank = str(body.get("rank") or "")
            if rank not in RANKS:
                return False, "That place in the order does not exist."
            args = ["priority", name, rank]
    elif action == "power_limit":
        watts = body.get("watts")
        if watts is None:
            args = ["power", "reset"]
        else:
            lim = card_limits(read_json(os.path.join(STATE, "pc_state.json"), {}) or {})
            lo, hi = lim.get("power_min"), lim.get("power_max")
            if isinstance(watts, bool) or not isinstance(watts, (int, float)):
                return False, "That is not a number of watts."
            if not lo or not hi:
                return False, "The card has not told its power range yet. Wake the PC and try again."
            if not lo <= watts <= hi:
                return False, f"This card's power limit can be set from {lo} to {hi} W."
            args = ["power", str(int(round(watts)))]
    elif action == "setting":
        name, value = str(body.get("name")), body.get("value")
        if name in pc5090.NUMBER_SETTINGS:
            if name == "heat_guard_temp" and value is not None:
                lo, hi = gpudata.guard_bounds(card_limits(read_json(os.path.join(STATE, "pc_state.json"), {}) or {}))
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= value <= hi:
                    return False, f"For this card the heat guard can be set from {lo} to {hi} °C."
        else:
            value = bool(value)
        try:
            pc5090.set_setting(name, value)
        except ValueError:
            return False, "That switch does not exist."
        return True, "Saved"
    else:
        return False, "Unknown command."
    try:
        r = subprocess.run(cli + args, capture_output=True, text=True, timeout=240)
    except subprocess.TimeoutExpired:
        return False, "The PC did not answer in time."
    lines = [x for x in (r.stdout + "\n" + r.stderr).splitlines() if x.strip()]
    return r.returncode == 0, (lines[-1].strip() if lines else ("Done" if r.returncode == 0 else "It did not work."))


# ---------- the web server ----------

TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png"}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
DATA = Data()
FEED = LiveFeed()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "5090Control"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        self.wfile.write(body)

    def _for_us(self):
        if self.headers.get("Host", "") in ALLOWED_HOSTS:
            return True
        self._send(403, {"error": "This page only answers on this Mac."})
        return False

    def do_GET(self):
        if not self._for_us():
            return
        url = urlparse(self.path)
        q = parse_qs(url.query)
        try:
            scene = q.get("scene", ["working"])[0]
            if DEMO and url.path.startswith("/api/"):
                since = float(q.get("since", ["0"])[0] or 0) if re.fullmatch(r"[\d.]*", q.get("since", ["0"])[0]) else 0
                out = {"/api/state": lambda: dict(demo.state(scene), live=demo.live(scene, since)),
                       "/api/history": lambda: demo.history(q.get("range", ["6h"])[0] if q.get("range", ["6h"])[0] in RANGES else "6h", RANGES),
                       "/api/usage": demo.usage, "/api/timeline": demo.timeline, "/api/security": demo.security,
                       "/api/summary": lambda: demo.summary(q.get("period", ["night"])[0]),
                       "/api/guide": lambda: demo.guide(q.get("os", ["windows"])[0], q.get("host", [""])[0][:60], q.get("user", [""])[0][:32])}.get(url.path)
                if out:
                    return self._send(200, out())
            if url.path == "/api/state":
                out = DATA.state()
                if q.get("live", ["0"])[0] == "1":
                    FEED.want()
                    try:
                        since = float(q.get("since", ["0"])[0])
                    except ValueError:
                        since = 0
                    out["live"] = FEED.since(max(since, time.time() - 900))
                return self._send(200, out)
            if url.path == "/api/history":
                key = q.get("range", ["6h"])[0]
                return self._send(200, DATA.history(key if key in RANGES else "6h"))
            if url.path == "/api/usage":
                return self._send(200, DATA.usage())
            if url.path == "/api/timeline":
                return self._send(200, DATA.timeline())
            if url.path == "/api/summary":
                period = q.get("period", ["night"])[0]
                return self._send(200, DATA.summary(period if period in PERIODS else "night"))
            if url.path == "/api/security":
                return self._send(200, read_json(SECURITY_FILE, None))
            if url.path == "/api/guide":
                return self._send(200, security.guide(q.get("os", ["windows"])[0], q.get("host", [""])[0], q.get("user", [""])[0]))
        except Exception as e:
            pc5090.log(f"control app: {url.path} failed: {e!r}")
            return self._send(500, {"error": "The app could not read its data. See logs/pc5090.log."})
        name = "index.html" if url.path == "/" else url.path.lstrip("/")
        path = os.path.join(WEB, name)
        ext = os.path.splitext(name)[1]
        if "/" in name or ".." in name or ext not in TYPES or not os.path.isfile(path):
            return self._send(404, {"error": "Not found"})
        with open(path, "rb") as f:
            body = f.read()
        if name == "index.html":
            body = body.replace(b"__TOKEN__", TOKEN.encode())
        self._send(200, body, TYPES[ext])

    def do_POST(self):
        if not self._for_us():
            return
        origin = self.headers.get("Origin")
        if origin is not None and origin not in {"http://" + h for h in ALLOWED_HOSTS}:
            return self._send(403, {"error": "Not from this page."})
        if not hmac.compare_digest(self.headers.get("X-Hub-Token", ""), TOKEN):
            return self._send(403, {"error": "reload", "message": "The page is out of date. It reloads now."})
        if urlparse(self.path).path != "/api/do" or "application/json" not in self.headers.get("Content-Type", ""):
            return self._send(404, {"error": "Not found"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length)) if 0 < length <= 16384 else None
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return self._send(400, {"ok": False, "message": "That request was not understood."})
        try:
            ok, message, *more = do(body)
        except Exception as e:
            pc5090.log(f"control app: {body.get('action')} failed: {e!r}")
            ok, message, more = False, "It did not work. See logs/pc5090.log.", []
        if not DEMO:
            pc5090.log(f"control app: {body.get('action')} -> {'ok' if ok else 'failed'}: {message}")
        self._send(200, dict(more[0] if more else {}, ok=ok, message=message))


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32


def main():
    if DEMO:
        print(f"Demo with made-up data: http://127.0.0.1:{PORT}  (scenes: {', '.join('?scene=' + x for x in demo.SCENES)})")
    else:
        FEED.start()
        DATA.refresh()
        pc5090.log(f"control app: serving on http://127.0.0.1:{PORT}")
    Server(("127.0.0.1", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
