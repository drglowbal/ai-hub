#!/usr/bin/env python3
"""Traffic controller for the GPU PC: who is asking, who goes first, who waits.

Every program that sends AI work through the Mac proxy gets a name and a rank:

  rank 0      live: a person is waiting for the answer (the chat app, questions from Claude or Codex)
  rank 1..4   projects with priority, most important first
  rank 5      normal: projects that share the GPU in turns; a program seen for the first time starts here
  rank 6..9   less important; 9 runs only when nothing else wants the GPU
  rank 99     switched off for now (its requests are refused)

A lower rank waits while a higher rank is working, and for a short while after, so a
conversation is not interrupted between messages. Programs of the same rank that need
different AI models take turns, because the GPU holds one large model at a time and every
switch costs 20-40 seconds. Nothing waits forever: see Scheduler.acquire.

Names and ranks live in clients.json (see clients.example.json); change them with
`pc5090.py priority`. A name is a label for sharing fairly, not a security boundary:
everything here runs on the Mac under one user.
"""
import fcntl
import json
import os
import re
import subprocess
import threading
import time

import pc5090

LIVE, NORMAL, LAST, OFF = 0, 5, 9, 99
CLIENTS_FILE = os.path.join(pc5090.HUB, "clients.json")
HUB_STATE = os.path.join(pc5090.STATE, "hub.json")  # who is working and waiting right now (written by the proxy)
CACHE_FILE = os.path.join(pc5090.STATE, "ollama_cache.json")
NAMES_SINCE = os.path.join(pc5090.STATE, "hub_since")  # when the proxy began logging work under each program's name

SETTINGS = {
    "live_hold_secs": 120,  # after a live answer, lower ranks keep waiting this long: the next message is probably coming
    "swap_hold_secs": 120,  # the same between two projects that need different models
    "turn_secs": 600,       # same rank, different models: how long one model keeps the GPU while another waits
    "turn_idle_secs": 20,   # a model nobody has used for this long gives up its turn at once
    "aging_secs": 240,      # a request that has waited this long goes through anyway, if no model switch is needed
    "max_wait_secs": 1800,  # after this the program is told to come back later (HTTP 503)
    "vram_budget_gb": 24,   # two models whose files add up to less than this are treated as fitting together
    "poll_secs": 1.0,       # how often a waiting request looks again
    "project_slots": 1,     # project requests sent to the PC at once, per model. Ollama answers one at a time
                            # unless OLLAMA_NUM_PARALLEL is raised; keeping the rest queued here (not on the PC)
                            # lets a live question go next instead of behind them. 0 = no limit.
}
SETTINGS.update(pc5090.CONFIG.get("hub", {}))

DEFAULT_CLIENTS = {
    "Open WebUI": {"rank": LIVE, "match": ["open-webui"], "what": "Chats in the home web app"},
    "Claude/Codex": {"rank": LIVE, "match": [], "what": "Questions handed over by Claude, Codex and other paid AI tools"},
}


def rank_label(rank):
    if rank == LIVE:
        return "live (someone is waiting for the answer)"
    if rank == OFF:
        return "switched off"
    if rank == NORMAL:
        return "normal (shares in turns)"
    return "only when nothing else wants the GPU" if rank >= LAST else f"priority {rank}"


# ---------- who is calling ----------

_proc_cache = {}
GENERIC_DIRS = {"documents", "desktop", "downloads", "projects", "code", "src", "dev", "work", "repos"}


def _run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout


def peer_process(client_port, listen_port):
    """(folder, command line) of the program on this Mac at the other end of a connection to the proxy, or None."""
    try:
        pid = found = None
        for line in _run(["/usr/sbin/lsof", "-nP", f"-iTCP@127.0.0.1:{listen_port}", "-sTCP:ESTABLISHED", "-Fpn"]).splitlines():
            if line[:1] == "p":
                pid = line[1:]
            elif line[:1] == "n" and line[1:].startswith(f"127.0.0.1:{client_port}->"):
                found = pid
                break
        if not found:
            return None
        hit = _proc_cache.get(found)
        if hit and time.time() - hit[0] < 600:
            return hit[1]
        cmd = _run(["/bin/ps", "-o", "command=", "-p", found]).strip()
        cwd = next((ln[1:] for ln in _run(["/usr/sbin/lsof", "-a", "-p", found, "-d", "cwd", "-Fn"]).splitlines()
                    if ln[:1] == "n"), "")
        if len(_proc_cache) > 200:
            _proc_cache.clear()
        _proc_cache[found] = (time.time(), (cwd, cmd))
        return cwd, cmd
    except Exception:
        return None


def clean_name(name):
    name = re.sub(r"\s+", " ", "".join(ch for ch in str(name) if ch.isprintable())).strip()
    return name[:60] or "Unnamed program"


def derive_name(cwd, cmd):
    """A readable name for a program nobody has named: its project folder, else its script."""
    home = os.path.expanduser("~")
    if cwd.startswith(home + os.sep):
        parts = cwd[len(home) + 1:].split(os.sep)
        while parts and parts[0].lower() in GENERIC_DIRS:
            parts.pop(0)
        if parts and parts[0] != "Library" and not parts[0].startswith("."):
            return clean_name("/".join(parts[:2]))
    words = cmd.split()
    script = next((w for w in words[1:] if w.endswith((".py", ".js", ".ts", ".sh", ".rb"))), words[0] if words else "")
    return clean_name(os.path.basename(script) or "Unnamed program")


class Registry:
    """clients.json: {"clients": {name: {"rank", "match": [text found in the program's folder or command], "what"}}}."""

    def __init__(self, path=None):
        self.path = path or CLIENTS_FILE
        self._lock = threading.Lock()
        self._mtime = self._data = None

    def _read(self):
        try:
            with open(self.path) as f:
                return json.load(f).get("clients", {})
        except (OSError, ValueError):
            return None

    def clients(self):
        with self._lock:
            try:
                mtime = os.path.getmtime(self.path)
            except OSError:
                mtime = None
            if self._data is None or mtime != self._mtime:
                data = self._read()
                if data is None and mtime is None:  # first run: _change starts the file with the two live clients
                    data = self._change(lambda c: None, locked=True)
                    mtime = os.path.getmtime(self.path)
                if data is not None:  # an unreadable file (half-edited by hand) keeps the last good copy
                    self._data, self._mtime = data, mtime
            return self._data or dict(DEFAULT_CLIENTS)

    def _change(self, fn, locked=False):
        """Read, change and write clients.json in one step, safe against the proxy and the CLI doing it at once."""
        with open(self.path + ".lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            clients = self._read()
            if clients is None and not os.path.exists(self.path):
                clients = json.loads(json.dumps(DEFAULT_CLIENTS))
            clients = clients or {}
            fn(clients)
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump({"clients": clients}, f, indent=1, ensure_ascii=False)
            os.replace(tmp, self.path)
        if not locked:
            with self._lock:
                self._data = None
        return clients

    def change(self, fn):
        return self._change(fn)

    def resolve(self, declared=None, proc=None):
        """(name, rank, is_new) for a request. `declared` is the name the program gave itself (X-Hub-Client header or
        /as/NAME/ in the address); otherwise `proc` is (folder, command line) of the program that connected."""
        clients = self.clients()
        if declared:
            name = clean_name(declared)
            for key in (name, name.split(" (")[0]):  # "Claude/Codex (some-folder)" ranks as "Claude/Codex"
                if key in clients:
                    return name, clients[key].get("rank", NORMAL), False
            seen = "gave this name itself"
        else:
            cwd, cmd = proc or ("", "")
            hay = f"{cwd} {cmd}".lower()
            for name, c in clients.items():
                if any(m and m.lower() in hay for m in c.get("match", [])):
                    return name, c.get("rank", NORMAL), False
            name = derive_name(cwd, cmd) if proc else "Unknown program"
            if name in clients:
                return name, clients[name].get("rank", NORMAL), False
            seen = f"runs {' '.join(os.path.basename(w) for w in cmd.split()[:4])[:100]} in {cwd}" if proc \
                else "could not be identified"
        added = []

        def add(c):
            if name not in c:
                c[name] = {"rank": NORMAL, "new": True, "first_seen": round(time.time()), "seen_as": seen}
                added.append(name)
        self._change(add)
        return name, NORMAL, bool(added)


def model_sizes(_cache={}):
    """{model name: file size in bytes} from the proxy's copy of the model list."""
    try:
        mtime = os.path.getmtime(CACHE_FILE)
        if _cache.get("mtime") != mtime:
            with open(CACHE_FILE) as f:
                models = json.load(f).get("/api/tags", {}).get("models", [])
            _cache.update(mtime=mtime, sizes={m["name"]: m.get("size", 0) for m in models})
        return _cache["sizes"]
    except (OSError, ValueError, KeyError):
        return _cache.get("sizes", {})


# ---------- who goes first ----------

SLOT = "the GPU is finishing this program's previous request"  # queued behind its own work, not held back by anyone


class Busy(Exception):
    """The request cannot run for now; the program should come back in `retry_in` seconds."""

    def __init__(self, why, retry_in=60):
        super().__init__(why)
        self.retry_in = retry_in


class Gone(Exception):
    """The program that was waiting has hung up."""


class Ticket:
    def __init__(self, client, rank, model, now, virtual=False):
        self.client, self.rank, self.model = client, rank, model or ""
        self.since = self.seen = now
        self.started = None
        self.why = ""
        self.virtual = virtual  # a program that asked "may I?" (/hub/turn) and holds its place without a connection
        self.aged = False
        self.held = 0.0  # seconds spent waiting for someone else (not counting the queue behind its own work)


class Scheduler:
    def __init__(self, settings=None, sizes=model_sizes, clock=time.time):
        self.s = dict(SETTINGS, **(settings or {}))
        self.sizes = sizes
        self.clock = clock
        self.cv = threading.Condition()
        self.inflight, self.waiting = [], []
        self.last_done = {}  # rank -> (when, model, client)
        self.turn = None     # among projects: {"model", "client", "started", "activity": {rank: when last used}}
        self.recent_model = ""
        self.changed = 0

    def compatible(self, a, b):
        """Can these two models be in GPU memory together (so no switch is needed)?"""
        if a == b or not a or not b:
            return True
        sizes = self.sizes()
        return a in sizes and b in sizes and sizes[a] + sizes[b] <= self.s["vram_budget_gb"] * 1e9

    def _blocked(self, t, now):
        """Why ticket t has to wait, in plain English, or None when it may go."""
        why = self._held_back(t, now)
        slots = self.s["project_slots"]
        if why or t.rank == LIVE or not slots:
            return why
        if sum(1 for x in self.inflight if x.rank != LIVE and x.model == t.model) >= slots:
            return SLOT
        for y in self.waiting:  # first come, first served among the requests that could go now
            if y is not t and not y.virtual and y.model == t.model and (y.rank, y.since) < (t.rank, t.since) \
                    and self._held_back(y, now) is None:
                return SLOT
        return None

    def _held_back(self, t, now):
        """Why ticket t must give way to another program, or None."""
        s = self.s
        for x in self.inflight + self.waiting:  # anyone more important working or waiting
            if x.rank < t.rank:
                return f"{x.client} goes first"
        for rank, (when, model, client) in self.last_done.items():
            if rank < t.rank:
                hold = s["live_hold_secs"] if rank == LIVE else \
                    5 if self.compatible(model, t.model) else s["swap_hold_secs"]
                if now - when < hold:
                    return f"{client} was using it a moment ago"
        if t.rank == LIVE:
            return None  # live never waits here; the PC finishes the page it is on and answers
        for x in self.inflight:
            if not self.compatible(x.model, t.model):
                return f"{x.client} is using another AI model ({x.model})"
        turn = self.turn
        if turn is None:
            return None
        if self.compatible(turn["model"], t.model):
            # our model has the GPU; step aside once the turn is used up and an equal or more important program waits
            if now - turn["started"] >= s["turn_secs"]:
                for y in self.waiting:
                    if y is not t and y.rank <= t.rank and not self.compatible(turn["model"], y.model):
                        return f"it is {y.client}'s turn"
            return None
        idle = all(now - when >= s["turn_idle_secs"] for rank, when in turn["activity"].items() if rank <= t.rank)
        if not idle and now - turn["started"] < s["turn_secs"]:
            return f"{turn['client']} has the GPU for now with another AI model ({turn['model']})"
        rivals = [y for y in self.waiting if not self.compatible(turn["model"], y.model)]
        best = min(rivals + ([] if t in rivals else [t]), key=lambda y: (y.rank, y.since))
        if best is t or self.compatible(best.model, t.model):
            return None
        return f"{best.client} is next"

    def _needs_switch(self, t):
        return not self.compatible(self.recent_model, t.model) or \
            any(not self.compatible(x.model, t.model) for x in self.inflight)

    def _prune(self, now):
        self.waiting = [w for w in self.waiting if not (w.virtual and now - w.seen > 30)]

    def _touch(self):
        self.changed = self.clock()

    def acquire(self, client, rank, model, alive=None, refuse=None):
        """Wait for this request's turn and return its ticket (pass it to release() when the answer is done).

        Rules that stop anything waiting forever:
          - after aging_secs a request goes through anyway, one at a time, if no model switch is needed;
          - after max_wait_secs the program gets Busy (come back later);
          - if the program hangs up while waiting (`alive()` is false) the ticket is dropped (Gone);
          - if `refuse()` gives a reason while it waits (a stop or reservation began), it gets Busy with that reason.
        """
        if rank >= OFF:
            raise Busy("this program is switched off in the 5090 priority list", 600)
        with self.cv:
            now = self.clock()
            t = Ticket(client, rank, model, now)
            # a real request replaces the place this program was holding by asking /hub/turn
            self.waiting = [w for w in self.waiting if not (w.virtual and w.client == client)]
            self.waiting.append(t)
            try:
                last = now
                while True:
                    now = self.clock()
                    if t.why and t.why != SLOT:
                        t.held += now - last
                    last = now
                    self._prune(now)
                    why = self._blocked(t, now)
                    waited = now - t.since
                    if why and why != SLOT and waited >= self.s["aging_secs"] and not self._needs_switch(t) \
                            and not any(x.aged for x in self.inflight):
                        t.aged, why = True, None
                    if why is None:
                        break
                    if waited >= self.s["max_wait_secs"]:
                        raise Busy(why)
                    if alive is not None and not alive():
                        raise Gone()
                    stop = refuse() if refuse is not None else None
                    if stop:
                        raise Busy(stop, 300)
                    if t.why != why:
                        t.why = why
                        self._touch()
                    self.cv.wait(self.s["poll_secs"])
            finally:
                if t in self.waiting:
                    self.waiting.remove(t)
                self._touch()
                self.cv.notify_all()
            t.started = now
            self.inflight.append(t)
            self.recent_model = t.model or self.recent_model
            if t.rank != LIVE and not t.aged:
                if self.turn is None or not self.compatible(self.turn["model"], t.model):
                    self.turn = {"model": t.model, "client": t.client, "started": now, "activity": {}}
                self.turn["activity"][t.rank] = now
            return t

    def release(self, t):
        with self.cv:
            now = self.clock()
            if t in self.inflight:
                self.inflight.remove(t)
            self.last_done[t.rank] = (now, t.model, t.client)
            if t.rank != LIVE and self.turn and self.compatible(self.turn["model"], t.model):
                self.turn["activity"][t.rank] = now
            self._touch()
            self.cv.notify_all()

    def ask_turn(self, client, rank, model):
        """For programs that ask before sending work: (go, why not). While the answer is no the program counts as
        waiting, so it keeps its place in the order; it should ask again every 10-15 seconds."""
        if rank >= OFF:
            return False, "this program is switched off in the 5090 priority list"
        with self.cv:
            now = self.clock()
            self._prune(now)
            t = next((w for w in self.waiting if w.virtual and w.client == client and w.model == (model or "")), None)
            if t is None:
                t = Ticket(client, rank, model, now, virtual=True)
                self.waiting.append(t)
            t.seen, t.rank = now, rank
            why = self._held_back(t, now)
            t.why = why or "about to start"
            self._touch()
            return why is None, why

    def snapshot(self):
        with self.cv:
            now = self.clock()
            return {
                "updated": now,
                "working": [{"client": x.client, "rank": x.rank, "model": x.model, "secs": round(now - x.started)}
                            for x in self.inflight],
                "waiting": [{"client": w.client, "rank": w.rank, "model": w.model, "secs": round(now - w.since),
                             "why": w.why} for w in self.waiting if w.why not in ("about to start", SLOT, "")],
                "queued": sum(1 for w in self.waiting if w.why == SLOT),
                "turn": {"model": self.turn["model"], "client": self.turn["client"],
                         "started": self.turn["started"]} if self.turn else None,
            }


# ---------- the board: what is going on, in plain English ----------

def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def recent_events(since, tail_bytes=8_000_000):
    out = []
    try:
        with open(pc5090.EVENTS, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - tail_bytes))
            if size > tail_bytes:
                f.readline()
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("ts", 0) >= since:
                    out.append(e)
    except OSError:
        pass
    return out


def usage(events):
    """Per program: requests, time the GPU was really working for it (overlapping requests counted once), models."""
    by = {}
    try:
        with open(NAMES_SINCE) as f:
            named_since = float(f.read())
    except (OSError, ValueError):
        named_since = 0
    for e in events:
        if e.get("kind") == "ai":
            # before the controller existed, everything that came through the proxy was logged as "Open WebUI"
            name = "All programs together (before names were kept)" if e["ts"] < named_since and \
                e.get("source") == "Open WebUI" else e.get("source", "?")
            u = by.setdefault(name, {"requests": 0, "spans": [], "models": set(), "waited": 0})
            u["requests"] += 1
            u["spans"].append((e["ts"] - e.get("secs", 0), e["ts"]))
            u["waited"] += e.get("waited", 0)
            if e.get("model"):
                u["models"].add(e["model"])
    for u in by.values():
        total, end = 0, 0
        for a, b in sorted(u.pop("spans")):
            if b > end:
                total += b - max(a, end)
                end = b
        u["secs"] = round(total)
        u["models"] = sorted(u["models"])
    return by


def board():
    now = time.time()
    live = read_json(HUB_STATE, {}) or {}
    fresh = now - live.get("updated", 0) < 60
    events = recent_events(now - 86400)
    clients = Registry().clients()
    pc = read_json(os.path.join(pc5090.STATE, "pc_state.json"), {}) or {}
    return {
        "time": now,
        "pc": {k: pc.get(k) for k in ("state", "gpu_temp", "gpu_watts", "power_limit", "loaded", "busy")},
        "controller_running": fresh,
        "hold": pc5090.current_hold(),
        "working": live.get("working", []) if fresh else [],
        "waiting": live.get("waiting", []) if fresh else [],
        "order": sorted(({"name": n, **c} for n, c in clients.items()),
                        key=lambda c: (c.get("rank", NORMAL), c["name"].lower())),
        "last_24h": usage(events),
        "new_programs": [n for n, c in clients.items() if c.get("new")],
    }


def fmt_dur(secs):
    secs = int(max(secs, 0))
    if secs < 60:
        return f"{secs} s"
    h, m = divmod(secs // 60, 60)
    return f"{h} h {m} min" if h else f"{m} min"


def hold_text(hold):
    if not hold:
        return ""
    if hold.get("kind") == "auto":
        return f"Projects are paused because {hold.get('why') or 'the PC is using the GPU'}; they carry on by themselves when it stops"
    if hold.get("kind") == "heat":
        return f"Projects are paused by the heat guard ({hold.get('why') or 'the GPU is hot'}); they carry on by themselves when it has cooled down"
    what = "Reserved" if hold.get("kind") == "reserve" else "AI work is stopped"
    why = f" ({hold['why']})" if hold.get("why") else ""
    since = time.strftime("%a %d %b %H:%M", time.localtime(hold.get("since", 0)))
    if hold.get("until"):
        day = "" if time.localtime(hold["until"]).tm_yday == time.localtime().tm_yday else "%a "
        return f"{what}{why} until {time.strftime(day + '%H:%M', time.localtime(hold['until']))}, then it carries on by itself"
    return f"{what}{why} since {since}, until someone presses Resume"


def board_text(b=None):
    b = b or board()
    pc = b["pc"]
    out = [f"5090 board, {time.strftime('%a %d %b %H:%M', time.localtime(b['time']))}", ""]
    state = pc.get("state") or "unknown"
    if state == "awake" and pc.get("gpu_temp") is not None:
        state += f", GPU {pc['gpu_temp']} °C, {pc.get('gpu_watts')} W (limit {pc.get('power_limit')} W)"
        if pc.get("loaded"):
            state += f", model in memory: {', '.join(pc['loaded'])}"
    out.append(f"PC: {state}")
    if not b["controller_running"]:
        out.append("WARNING: the priority controller (proxy) is not running; nothing is being ordered.")
    if b["hold"]:
        out.append(hold_text(b["hold"]) + ". Live questions still work; projects wait.")
    out.append("")
    out.append("Working now:")
    seen = {}
    for w in b["working"]:
        seen.setdefault((w["client"], w["model"]), []).append(w)
    out += [f"  {c} ({m}), {len(ws)} request{'s' if len(ws) > 1 else ''} in progress" for (c, m), ws in seen.items()] \
        or ["  nothing"]
    out.append("Waiting:")
    out += [f"  {w['client']} ({w['model']}), for {fmt_dur(w['secs'])}: {w['why']}" for w in b["waiting"]] or ["  nobody"]
    out += ["", "Priority order:"]
    for c in b["order"]:
        extra = "  [NEW: not ranked yet]" if c.get("new") else ""
        out.append(f"  {rank_label(c.get('rank', NORMAL))}: {c['name']}{extra}"
                   + (f" - {c['what']}" if c.get("what") else ""))
    out += ["", "Last 24 hours:"]
    rows = sorted(b["last_24h"].items(), key=lambda kv: -kv[1]["secs"])
    for name, u in rows:
        waited = f", waited {fmt_dur(u['waited'])} in total" if u.get("waited", 0) >= 60 else ""
        out.append(f"  {name}: {u['requests']} request{'s' if u['requests'] != 1 else ''}, GPU busy for it {fmt_dur(u['secs'])} "
                   f"({', '.join(u['models'])}){waited}")
    if not rows:
        out.append("  no AI work")
    if b["new_programs"]:
        out += ["", "Needs a decision (new programs, sharing in turns as 'normal' until ranked):"]
        clients = {c["name"]: c for c in b["order"]}
        for n in b["new_programs"]:
            c = clients[n]
            first = time.strftime("%a %d %b %H:%M", time.localtime(c.get("first_seen", 0)))
            out.append(f"  {n}: first seen {first}; {c.get('seen_as', '')}")
    return "\n".join(out)
