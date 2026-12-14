#!/usr/bin/env python3
"""Tests for the priority controller, against a pretend GPU PC. Nothing here touches the real one.

Run:  python3 tests/test_hub.py
"""
import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HUB_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HUB_DIR)
TMP = tempfile.mkdtemp(prefix="hubtest-")
if not os.path.exists(os.path.join(HUB_DIR, "config.json")):  # a fresh checkout has only the example
    os.environ.setdefault("AIHUB_CONFIG", os.path.join(HUB_DIR, "config.example.json"))

import pc5090  # noqa: E402
pc5090.STATE = TMP
pc5090.EVENTS = os.path.join(TMP, "events.jsonl")
pc5090.CONTROL = os.path.join(TMP, "control.json")
pc5090.SETTINGS_FILE = os.path.join(TMP, "settings.json")
pc5090.POWER_FILE = os.path.join(TMP, "power.json")
pc5090.LOG = os.path.join(TMP, "test.log")
pc5090.CONFIG = dict(pc5090.CONFIG, stop_hooks=[], resume_hooks=[])
pc5090.ensure_up = lambda timeout=150: 0.0
pc5090.is_up = lambda: True
pc5090.notify = lambda title, text: None
pc5090._http = lambda path, payload=None, timeout=5: {"models": []}  # never the real PC
pc5090.OLLAMA, pc5090.SSH_HOST, pc5090.PC_IP = "http://127.0.0.1:9", "invalid.invalid", "127.0.0.1"

import hub  # noqa: E402
hub.CLIENTS_FILE = os.path.join(TMP, "clients.json")
hub.HUB_STATE = os.path.join(TMP, "hub.json")
hub.CACHE_FILE = os.path.join(TMP, "ollama_cache.json")
with open(hub.CACHE_FILE, "w") as f:
    json.dump({"/api/tags": {"models": [{"name": "big-a", "size": 17e9}, {"name": "big-b", "size": 20e9},
                                         {"name": "small", "size": 2e9}]}}, f)

FAST = {"live_hold_secs": 1.0, "swap_hold_secs": 1.0, "turn_secs": 2.0, "turn_idle_secs": 0.6,
        "aging_secs": 2.5, "max_wait_secs": 6.0, "poll_secs": 0.05, "project_slots": 1}
FAILED = []


def check(name, ok, detail=""):
    print(("  ok   " if ok else "  FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))
    if not ok:
        FAILED.append(name)


class Job(threading.Thread):
    """One request: waits for its turn, 'works' for `secs`, and notes when it started and finished."""

    def __init__(self, sched, log, client, rank, model, secs):
        super().__init__(daemon=True)
        self.sched, self.log, self.args, self.secs = sched, log, (client, rank, model), secs
        self.error = None
        self.start()

    def run(self):
        try:
            t = self.sched.acquire(*self.args)
        except hub.Busy as e:
            self.error = str(e)
            self.log.append(("refused", self.args[0]))
            return
        self.log.append(("start", self.args[0]))
        time.sleep(self.secs)
        self.sched.release(t)
        self.log.append(("end", self.args[0]))


def order(log, what="start"):
    return [c for w, c in log if w == what]


def test_scheduler():
    print("Scheduler")
    # 1. live goes ahead of a waiting project; the project carries on after the live hold
    s, log = hub.Scheduler(FAST), []
    a1 = Job(s, log, "research", 9, "big-a", 0.6)
    time.sleep(0.2)
    live = Job(s, log, "chat", 0, "big-a", 0.3)
    time.sleep(0.1)
    a2 = Job(s, log, "research", 9, "big-a", 0.2)
    t0 = time.time()
    for j in (a1, live, a2):
        j.join(8)
    check("live request runs before the next project request", order(log) == ["research", "chat", "research"], log)
    check("project waits out the live hold (about 1 s after the chat answer)", 1.2 < time.time() - t0 < 3.0,
          round(time.time() - t0, 2))

    # 2. ranked project goes before an unranked one
    s, log = hub.Scheduler(FAST), []
    b1 = Job(s, log, "other", 9, "big-a", 0.5)
    time.sleep(0.1)
    p1 = Job(s, log, "priority", 1, "big-b", 0.3)
    time.sleep(0.1)
    b2 = Job(s, log, "other", 9, "big-a", 0.3)
    for j in (b1, p1, b2):
        j.join(8)
    check("ranked project (another model) runs before the unranked one's next request",
          order(log) == ["other", "priority", "other"], log)
    check("it waited for the request in progress to finish first", log.index(("end", "other")) < log.index(("start", "priority")), log)

    # 3. same rank, different models: no ping-pong; the second waits for a turn, and gets one
    s, log = hub.Scheduler(FAST), []
    stop_at = time.time() + 3.2
    done = {"a": 0, "b": 0}

    def stream(name, model):
        while time.time() < stop_at:
            try:
                t = s.acquire(name, 9, model)
            except hub.Busy:
                continue
            log.append(("start", name))
            time.sleep(0.15)
            s.release(t)
            done[name] += 1
            time.sleep(0.02)
    ta = threading.Thread(target=stream, args=("a", "big-a"), daemon=True)
    ta.start()
    time.sleep(0.3)
    tb = threading.Thread(target=stream, args=("b", "big-b"), daemon=True)
    tb.start()
    ta.join(10)
    tb.join(10)
    seq = order(log)
    switches = sum(1 for x, y in zip(seq, seq[1:]) if x != y)
    check("two projects with different models take turns instead of switching every request", 1 <= switches <= 3,
          f"switches={switches} {seq}")
    check("both got work done", done["a"] >= 3 and done["b"] >= 3, done)

    # 3b. one project request at a time goes to the PC, so a live question waits for one request, not the whole queue
    s, log = hub.Scheduler(FAST), []
    q1 = Job(s, log, "research", 5, "big-a", 0.5)
    time.sleep(0.05)
    q2 = Job(s, log, "research", 5, "big-a", 0.3)
    q3 = Job(s, log, "research", 5, "big-a", 0.3)
    time.sleep(0.1)
    check("a program's extra requests queue here, not on the PC", len(s.inflight) == 1 and len(s.waiting) == 2,
          (len(s.inflight), len(s.waiting)))
    lv = Job(s, log, "chat", 0, "big-a", 0.2)
    for j in (q1, q2, q3, lv):
        j.join(8)
    check("the live question goes right after the request in progress", order(log)[:2] == ["research", "chat"], log)

    # 4. a small model fits beside a big one: no waiting for a turn
    s, log = hub.Scheduler(FAST), []
    x = Job(s, log, "a", 9, "big-a", 0.6)
    time.sleep(0.1)
    y = Job(s, log, "tiny", 9, "small", 0.1)
    y.join(3)
    check("a small model runs beside a big one", ("end", "tiny") in log and ("end", "a") not in log, log)
    x.join(3)

    # 5. aging: a same-model request that has waited long enough goes through even while live keeps talking
    s, log = hub.Scheduler(FAST), []
    talking = time.time() + 4.5

    def chatter():
        while time.time() < talking:
            t = s.acquire("chat", 0, "big-a")
            time.sleep(0.2)
            s.release(t)
            time.sleep(0.3)
    tc = threading.Thread(target=chatter, daemon=True)
    tc.start()
    time.sleep(0.1)
    t0 = time.time()
    w = Job(s, log, "research", 9, "big-a", 0.1)
    w.join(8)
    took = time.time() - t0
    check("a long-waiting request with the same model is let through (nothing waits forever)", 2.3 < took < 4.0, round(took, 2))
    tc.join(8)

    # 6. different model and no end in sight: told to come back later
    s, log = hub.Scheduler(FAST), []
    talking = time.time() + 8

    def chatter2():
        while time.time() < talking:
            t = s.acquire("chat", 0, "big-a")
            time.sleep(0.2)
            s.release(t)
            time.sleep(0.3)
    tc = threading.Thread(target=chatter2, daemon=True)
    tc.start()
    time.sleep(0.1)
    w = Job(s, log, "guides", 9, "big-b", 0.1)
    w.join(10)
    check("a request needing a model switch is told to come back later, not forced in", w.error is not None and "chat" in w.error, w.error)
    talking = 0
    tc.join(3)

    # 7. switched off
    try:
        hub.Scheduler(FAST).acquire("x", hub.OFF, "big-a")
        check("a switched-off program is refused", False)
    except hub.Busy:
        check("a switched-off program is refused", True)

    # 8. asking first (/hub/turn): a higher rank holds its place and the lower rank drains
    s, log = hub.Scheduler(FAST), []
    low = Job(s, log, "low", 9, "big-a", 0.5)
    time.sleep(0.1)
    go, why = s.ask_turn("high", 1, "big-b")
    check("asking first: not yet, while another model is working", go is False and "low" in (why or ""), why)
    low2 = Job(s, log, "low", 9, "big-a", 0.2)
    low.join(3)
    time.sleep(0.1)
    go, why = s.ask_turn("high", 1, "big-b")
    check("asking first: go, once the request in progress has finished", go is True, why)
    check("the lower rank's next request is still waiting behind it", ("start", "low") in log and order(log).count("low") == 1, log)
    h = Job(s, log, "high", 1, "big-b", 0.2)
    h.join(3)
    low2.join(5)
    check("then the order is low, high, low", order(log) == ["low", "high", "low"], log)


class FakeOllama(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    lock = threading.Lock()
    seen = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        with self.lock:  # one request at a time, like the real thing
            FakeOllama.seen.append(body.get("who"))
            time.sleep(body.get("secs", 0.1))
        out = json.dumps({"message": {"content": f"hello {body.get('who')}"}, "done": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self):
        out = json.dumps({"models": []}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


def post(port, path, body, headers=None, timeout=20):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode(),
                                 headers=dict({"Content-Type": "application/json"}, **(headers or {})))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def get(port, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as r:
        raw = r.read()
    try:
        return json.loads(raw)
    except ValueError:
        return raw.decode()


def test_proxy():
    print("Proxy (pretend PC)")
    import ollama_wake_proxy as proxy
    fake = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    proxy.UPSTREAM = fake.server_address
    proxy.hold_awake = proxy.release_awake = lambda: None
    proxy.REGISTRY = hub.Registry(hub.CLIENTS_FILE)
    proxy.SCHEDULER = hub.Scheduler(FAST)
    srv = proxy.Server(("127.0.0.1", 0), proxy.Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    threading.Thread(target=proxy.publish_state, args=(hub.HUB_STATE, 0.2), daemon=True).start()
    proxy.REGISTRY.change(lambda c: c.update({"Research": {"rank": 9, "match": []}, "Top": {"rank": 1, "match": []}}))

    results = {}

    def call(key, who, secs, model="big-a", path="/api/chat"):
        def run():
            results[key] = post(port, path, {"model": model, "who": key, "secs": secs},
                                {"X-Hub-Client": who} if who else None)
        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t

    FakeOllama.seen.clear()
    t1 = call("r1", "Research", 0.6)
    time.sleep(0.2)
    t2 = call("r2", "Research", 0.3)   # same program, same model: queues in the proxy behind r1
    time.sleep(0.1)
    t3 = call("chat", "Open WebUI", 0.2)
    time.sleep(0.1)
    t4 = call("r3", "Research", 0.2)
    time.sleep(0.15)
    snap = get(port, "/hub/status")
    for t in (t1, t2, t3, t4):
        t.join(10)
    check("all four requests answered", all(results[k][0] == 200 for k in ("r1", "r2", "chat", "r3")), results)
    check("the chat was served before the queued and the later research requests",
          FakeOllama.seen.index("chat") < min(FakeOllama.seen.index("r2"), FakeOllama.seen.index("r3")), FakeOllama.seen)
    check("status shows who waits and why", any(w["client"] == "Research" and "Open WebUI" in w["why"] for w in snap["waiting"]), snap)

    # named in the address instead of a header
    code, out = post(port, "/as/Top/api/chat", {"model": "big-a", "who": "top", "secs": 0.05})
    check("a program can name itself in the address (/as/NAME/...)", code == 200 and out["message"]["content"] == "hello top", out)

    # a program nobody has named is recognised by where it runs from, listed as new, ranked last
    code, out = post(port, "/api/chat", {"model": "big-a", "who": "anon", "secs": 0.05})
    clients = proxy.REGISTRY.clients()
    new = [n for n, c in clients.items() if c.get("new")]
    check("an unnamed program is identified and listed as new, ranked normal",
          code == 200 and len(new) == 1 and clients[new[0]]["rank"] == hub.NORMAL, (code, new))
    events = [json.loads(l) for l in open(pc5090.EVENTS)]
    check("usage is logged under each program's own name",
          {"Research", "Open WebUI", "Top"} <= {e.get("source") for e in events if e["kind"] == "ai"},
          {e.get("source") for e in events})
    check("the new program was announced once", sum(1 for e in events if e["kind"] == "new_client") == 1)

    # asking first
    out = get(port, "/hub/turn?model=big-a")
    check("/hub/turn answers and says who it thinks you are", out.get("go") in (True, False) and out.get("you_are") == new[0], out)

    # a stop or reservation: projects are refused with a clear message, live still works
    pc5090._write_hold({"kind": "reserve", "since": time.time(), "until": time.time() + 3600, "why": "game"})
    code, out = post(port, "/api/chat", {"model": "big-a", "who": "r9", "secs": 0.05}, {"X-Hub-Client": "Research"})
    check("during a reservation a project is told to come back later", code == 503 and "Reserved (game)" in out["error"], out)
    code, out = post(port, "/api/chat", {"model": "big-a", "who": "chat2", "secs": 0.05}, {"X-Hub-Client": "Open WebUI"})
    check("during a reservation a live question still works", code == 200, out)
    out = get(port, "/hub/turn?model=big-a")
    check("/hub/turn says no during a reservation", out["go"] is False and "Reserved" in out["why"], out)
    pc5090._write_hold({"kind": "stop", "since": time.time() - 10, "until": time.time() - 1, "why": ""})
    code, out = post(port, "/api/chat", {"model": "big-a", "who": "r10", "secs": 0.05}, {"X-Hub-Client": "Research"})
    check("a stop whose time has run out no longer holds anything back", code == 200, out)
    pc5090._write_hold(None)

    # switched off
    proxy.REGISTRY.change(lambda c: c["Research"].update(rank=hub.OFF))
    code, out = post(port, "/api/chat", {"model": "big-a", "who": "r11", "secs": 0.05}, {"X-Hub-Client": "Research"})
    check("a program switched off in the list is refused", code == 503 and "switched off" in out["error"], out)

    # embeddings are not queued
    code, out = post(port, "/api/embed", {"model": "small", "who": "e1", "secs": 0.05}, {"X-Hub-Client": "Open WebUI"})
    check("embedding requests pass straight through", code == 200, out)

    # metadata still served
    check("model list still served", "models" in get(port, "/api/tags"))

    time.sleep(0.5)
    board = hub.board_text()
    check("the board lists the order and the new program", "Priority order:" in board and "Needs a decision" in board, board)
    print()
    print(board)


def test_cli():
    print("Commands")
    until = pc5090.parse_when("90m")
    check("time parser: 90m", 89 * 60 < until - time.time() <= 90 * 60)
    print("   ", pc5090.stop_tasks(until, "test", kind="reserve"))
    check("reserve writes a hold", (pc5090.current_hold() or {}).get("kind") == "reserve")
    print("   ", pc5090.resume_tasks())
    check("resume clears it", pc5090.current_hold() is None)
    kinds = [json.loads(l)["kind"] for l in open(pc5090.EVENTS)]
    check("both are in the history", kinds[-2:] == ["stop", "resume"], kinds[-4:])


def test_monitor():
    print("Noting what happens at the PC")
    import pcmonitor
    clock = [time.time()]
    pcmonitor.now = lambda: clock[0]
    pcmonitor.GPU_HISTORY = os.path.join(TMP, "gpu_history.jsonl")
    pc5090._write_hold(None)
    st = {}
    ollama = {"n": "llama-server", "d": "", "u": 80.0, "m": 18900, "h": ""}
    desktop = {"n": "dwm", "d": "Desktop Window Manager", "u": 2.0, "m": 1300, "h": ""}
    game = {"n": "Cyberpunk2077", "d": "Cyberpunk 2077", "u": 92.0, "m": 14000, "h": ""}
    paused_game = dict(game, u=1.0)
    comfy = {"n": "python", "d": "Python", "u": 60.0, "m": 11000, "h": "ComfyUI"}

    def look(procs, secs=40):
        clock[0] += secs
        pcmonitor.track_direct(st, procs)
        pcmonitor.step_aside(st)

    with open(hub.HUB_STATE, "w") as f:  # the Mac's controller is sending work: the AI service being busy is normal
        json.dump({"updated": clock[0] + 5, "working": [{"client": "Research"}], "waiting": []}, f)
    look([ollama, desktop])
    check("the AI service and the Windows desktop are not counted as programs at the PC", st["direct"] == {}, st["direct"])
    look([ollama, desktop, game])
    check("a game working the GPU opens a session", list(st["direct"]) == ["Cyberpunk 2077"], st["direct"])
    check("one look is not enough to pause projects", pc5090.current_hold() is None)
    look([desktop, game])
    hold = pc5090.current_hold() or {}
    check("on the second look projects step aside by themselves", hold.get("kind") == "auto" and "Cyberpunk 2077" in hold.get("why", ""), hold)
    look([desktop, paused_game], 600)
    check("a paused game still holding its memory keeps the session open", "Cyberpunk 2077" in st["direct"] and pc5090.current_hold())
    look([desktop], 40)
    check("just after it closes, still waiting (it may come back)", pc5090.current_hold() is not None and st["direct"]["Cyberpunk 2077"].get("gone"))
    look([desktop], 200)
    check("when the game has gone, projects carry on by themselves", pc5090.current_hold() is None and st["direct"] == {})
    events = [json.loads(l) for l in open(pc5090.EVENTS)]
    d = [e for e in events if e["kind"] == "direct"]
    check("the session is written to the history with its length", len(d) == 1 and d[0]["source"] == "Cyberpunk 2077" and 600 <= d[0]["secs"] <= 800, d)
    kinds = [(e["kind"], e.get("hold"), e.get("auto")) for e in events if e["kind"] in ("stop", "resume")][-2:]
    check("pause and resume are both in the history as automatic", kinds == [("stop", "auto", None), ("resume", "auto", True)], kinds)

    # the user says "carry on anyway" during a session: do not step aside again until the PC is free
    look([desktop, comfy], 10); look([desktop], 200)
    check("a program seen only once is a blip, not a session", len([1 for l in open(pc5090.EVENTS) if '"direct"' in l]) == 1)
    look([desktop, comfy]); look([desktop, comfy])
    check("ComfyUI is named from what python is running", "ComfyUI" in st["direct"] and (pc5090.current_hold() or {}).get("kind") == "auto", st["direct"])
    pc5090.resume_tasks()
    look([desktop, comfy]); look([desktop, comfy])
    check("after Resume, projects are not paused again for the same session", pc5090.current_hold() is None)
    look([desktop], 200); look([desktop], 200)
    check("the override is forgotten once the PC's GPU is free", not pc5090.read_control().get("skip_auto"))

    # the switch
    pc5090.set_setting("auto_yield", False)
    look([desktop, game]); look([desktop, game])
    check("with the switch off, the game is noted but projects carry on", "Cyberpunk 2077" in st["direct"] and pc5090.current_hold() is None)
    pc5090.set_setting("auto_yield", True)
    look([desktop], 200); look([desktop], 200)

    # the AI service busy although the Mac sent nothing
    with open(hub.HUB_STATE, "w") as f:
        json.dump({"updated": clock[0] + 45, "working": [], "waiting": [], "queued": 0}, f)
    pcmonitor.LOG.cur = None
    look([ollama, desktop])
    check("the AI service busy without the controller is noted", pcmonitor.AI_DIRECT in st["direct"], st["direct"])
    check("... without pausing projects for it", pc5090.current_hold() is None)
    look([desktop], 200); look([desktop], 200)
    clock[0] += 40
    pcmonitor.track_direct(st, [ollama, desktop], [{"n": "python", "d": "Python", "h": "gen"}])
    check("a program on the PC that calls the PC's AI itself is named", "AI used at the PC by Python (gen)" in st["direct"], st["direct"])
    browser = {"n": "chrome", "d": "Google Chrome", "u": 3.0, "v": 60.0, "m": 900, "h": ""}
    look([desktop, browser]); look([desktop, browser])
    check("a video playing in a browser is not a reason to pause", pc5090.current_hold() is None and "Google Chrome" not in st["direct"])

    # a game left open but idle must not keep projects waiting for ever; nor must a PC that went to sleep
    look([desktop], 200); look([desktop], 200)
    look([desktop, game]); look([desktop, game])
    check("(game running again: projects wait)", (pc5090.current_hold() or {}).get("kind") == "auto")
    for _ in range(4):
        look([desktop, paused_game], 500)
    check("a game left open but idle for half an hour lets projects carry on", pc5090.current_hold() is None and "Cyberpunk 2077" in st["direct"])
    look([desktop, game]); look([desktop, game])
    check("... and they step aside again when it is played again", (pc5090.current_hold() or {}).get("kind") == "auto")
    for label in list(st["direct"]):  # the PC goes to sleep: the monitor closes the sessions
        pcmonitor.close_direct(st["direct"], label)
    pcmonitor.step_aside(st)
    check("when the PC goes to sleep with a game open, projects are not left waiting", pc5090.current_hold() is None)

    # the plain-English log
    pcmonitor.LOG.refresh()
    text = [t for _, _, t in pcmonitor.describe(pcmonitor.LOG.others, pcmonitor.LOG.all_bursts(), 0)]
    check("the log says so in plain English", any(t.startswith("At the PC: Cyberpunk 2077 used the GPU for") for t in text)
          and any(t.startswith("Projects stepped aside by themselves") for t in text)
          and any(t.startswith("Projects carried on by themselves") for t in text), text[-8:])
    st.update(gpu_temp=60, gpu_watts=300, gpu_util=50, gpu_mem_used=1000, gpu_fan=40)
    pcmonitor.note_history(st)
    check("a GPU history line is kept for the charts", json.loads(open(pcmonitor.GPU_HISTORY).readline())[1:] == [60, 300, 50, 1000, 40])


def test_guards():
    print("Heat guard and the schedule")
    import pcmonitor
    import modes
    clock = [time.time() + 50000]
    pcmonitor.now = lambda: clock[0]
    pc5090._write_hold(None)
    card = {"name": "NVIDIA GeForce RTX 5090", "tmax_samples": [90, 90, 90]}
    st = {"state": "awake", "gpu_temp": 70, "gpu_mem_total": 32607, "power_limit": 420, "card": card, "direct": {}}

    def look(temp, fresh=True, secs=40):
        clock[0] += secs
        st["gpu_temp"] = temp
        pcmonitor.heat_guard(st, fresh=fresh)
    look(84)
    check("one hot reading does not pause anything", pc5090.current_hold() is None)
    look(84, fresh=False)
    check("the same reading is not counted twice", pc5090.current_hold() is None)
    look(85)
    hold = pc5090.current_hold() or {}
    check("two hot readings in a row: the heat guard pauses projects", hold.get("kind") == "heat" and "85" in hold.get("why", ""), hold)
    look(78)
    check("still warm: projects stay paused", (pc5090.current_hold() or {}).get("kind") == "heat")
    look(70, secs=200)
    check("cooled down: projects carry on by themselves", pc5090.current_hold() is None)
    kinds = [(e["kind"], e.get("hold"), e.get("auto")) for e in (json.loads(l) for l in open(pc5090.EVENTS)) if e["kind"] in ("stop", "resume")][-2:]
    check("both are in the history as the heat guard's own", kinds == [("stop", "heat", None), ("resume", "heat", True)], kinds)
    look(79); look(79)
    check("warm but below the guard: nothing happens", pc5090.current_hold() is None)
    pc5090.set_setting("heat_guard_temp", 76)
    look(79); look(79)
    check("the guard temperature can be set lower", (pc5090.current_hold() or {}).get("kind") == "heat")
    pc5090.set_setting("heat_guard", False)
    look(79)
    check("switching the guard off lets projects carry on", pc5090.current_hold() is None)
    look(89); look(89)
    check("with the guard off nothing is paused, however hot", pc5090.current_hold() is None)
    pc5090.set_setting("heat_guard", True)
    pc5090.set_setting("heat_guard_temp", None)
    pc5090.stop_tasks(None, "by hand")
    look(86); look(86)
    check("a stop by hand is never replaced by the heat guard", (pc5090.current_hold() or {}).get("kind") == "stop")
    pc5090.resume_tasks()
    try:
        pc5090.set_setting("heat_guard_temp", 500)
        bad = False
    except ValueError:
        bad = True
    check("a guard temperature that makes no sense is refused", bad)
    pcmonitor.LOG.refresh()
    lines = [t for _, _, t in pcmonitor.describe(pcmonitor.LOG.others, pcmonitor.LOG.all_bursts(), 0)]
    check("the log tells it in plain words", any(t.startswith("Heat guard paused projects") for t in lines) and any("cooled down" in t for t in lines), lines[-6:])

    # modes by the clock
    from datetime import datetime, timedelta
    st2 = {}
    t = datetime.fromtimestamp(clock[0])
    win = {"mode": "quiet", "on": True, "from": (t - timedelta(minutes=10)).strftime("%H:%M"), "to": (t + timedelta(hours=2)).strftime("%H:%M"),
           "days": [(t - timedelta(minutes=10)).weekday()]}
    modes.save({"modes": [{"id": "quiet", "name": "Quiet mode", "icon": "🌙", "hours": 8}], "schedule": [dict(win, on=False)]})
    pcmonitor.apply_schedule(st2)
    check("a schedule line that is switched off does nothing", pc5090.current_hold() is None)
    modes.save({"modes": [{"id": "quiet", "name": "Quiet mode", "icon": "🌙", "hours": 8}], "schedule": [win]})
    pcmonitor.apply_schedule(st2)
    hold = pc5090.current_hold() or {}
    check("inside its window the mode starts by itself", hold.get("kind") == "reserve" and hold.get("why") == "Quiet mode" and hold.get("until", 0) > clock[0], hold)
    pc5090.resume_tasks()
    pcmonitor.apply_schedule(st2)
    check("ended by hand, it is not started again for the same window", pc5090.current_hold() is None)
    st3 = {}
    pc5090.stop_tasks(None, "by hand")
    pcmonitor.apply_schedule(st3)
    check("a stop that is already in force is not replaced by the schedule", (pc5090.current_hold() or {}).get("kind") == "stop")
    pc5090.resume_tasks()
    pcmonitor.apply_schedule(st3)
    check("... and the mode starts once that stop has ended", (pc5090.current_hold() or {}).get("why") == "Quiet mode")
    pc5090.resume_tasks()
    os.remove(modes.FILE)
    pcmonitor.now = time.time


def test_power():
    print("The power limit")
    import pcmonitor
    card = {"now": 420, "takes": True}
    sent = []

    def fake_gpu(command, timeout=30):   # a card that allows 400 to 600 W
        sent.append(command)
        if "--query-gpu=power.min_limit" in command:
            return f"400.00, 600.00, 600.00, {card['now']}.00\n"
        m = re.fullmatch(r"nvidia-smi -pl (\d+)", command)
        if m and card["takes"] and 400 <= int(m.group(1)) <= 600:
            was, card["now"] = card["now"], int(m.group(1))
            return f"Power limit for GPU 00000000:01:00.0 was set to {card['now']}.00 W from {was}.00 W.\nAll done.\n"
        return "Changing power management limit is not supported in current scope.\n"
    real_gpu, real_cap, real_up = pc5090._gpu, pc5090.CAP_WATTS, pc5090.is_up
    pc5090._gpu, pc5090.CAP_WATTS = fake_gpu, 420
    try:
        check("without a choice in the app, the limit from the settings file is the one kept", pc5090.cap_watts() == 420)
        check("the card's own range is asked from the card", pc5090.power_range() == {"min": 400, "max": 600, "default": 600, "now": 420})
        said = pc5090.set_power_limit(450)
        check("a new limit inside the card's range is set and kept", card["now"] == 450 and pc5090.cap_watts() == 450 and "450 W" in said, said)
        last = [json.loads(l) for l in open(pc5090.EVENTS)][-1]
        check("the change is in the history", last["kind"] == "power_set" and last["watts"] == 450 and last["was"] == 420, last)
        for bad in (700, 399, 4500, -450):
            try:
                pc5090.set_power_limit(bad)
                refused = False
            except ValueError:
                refused = True
            check(f"{bad} W is outside the card's range and is refused", refused and card["now"] == 450 and pc5090.cap_watts() == 450)
        for bad in (True, "450", [450]):
            try:
                pc5090.set_power_limit(bad)
                refused = False
            except ValueError:
                refused = True
            check(f"{bad!r} is not a number of watts", refused and card["now"] == 450)
        check("nothing but a plain number ever reaches the card", all(re.fullmatch(r"nvidia-smi (-pl \d{3}|--query-gpu=[\w.,]+ --format=csv,noheader,nounits)", c) for c in sent), sent)
        card["takes"] = False
        try:
            pc5090.set_power_limit(500)
            refused = False
        except ValueError:
            refused = True
        check("when the card does not take a limit, the one kept stays as it was", refused and card["now"] == 450 and pc5090.cap_watts() == 450)
        card["takes"] = True
        pc5090.is_up = lambda: False
        n = len(sent)
        try:
            pc5090.set_power_limit(500)
            refused = False
        except ValueError:
            refused = True
        check("with the PC asleep nothing is sent and nothing is kept", refused and len(sent) == n and pc5090.cap_watts() == 450)
        pc5090.is_up = real_up
        card["now"] = 600   # as after a driver update
        pc5090.apply_cap(was=600)
        check("the monitor puts back the limit chosen in the app, not an older one", card["now"] == 450)
        pcmonitor.LOG.refresh()
        text = [t for _, _, t in pcmonitor.describe(pcmonitor.LOG.others, pcmonitor.LOG.all_bursts(), 0)]
        check("the log tells both in plain words", "Power limit changed from 420 W to 450 W" in text and any(t.startswith("GPU power limit was 600 W") and t.endswith("put back to 450 W") for t in text), text[-4:])
        pc5090.set_power_limit(None)
        check("back to the limit in the settings file", card["now"] == 420 and pc5090.cap_watts() == 420 and not os.path.exists(pc5090.POWER_FILE))
        pc5090.CAP_WATTS = 0
        check("with no limit in the settings and none chosen, none is kept", pc5090.cap_watts() == 0 and pc5090.apply_cap().startswith("no power limit is kept"))
        pc5090.set_power_limit(480)
        check("a limit can be chosen in the app where the settings have none", card["now"] == 480 and pc5090.cap_watts() == 480)
        pc5090.set_power_limit(None)
        check("... and given up again: the card goes back to its own default", card["now"] == 600 and pc5090.cap_watts() == 0)
        with open(pc5090.POWER_FILE, "w") as f:
            f.write('{"watts": "lots"}')
        check("a damaged file is not taken for a limit", pc5090.cap_watts() == 0)
        os.remove(pc5090.POWER_FILE)
    finally:
        pc5090._gpu, pc5090.CAP_WATTS, pc5090.is_up = real_gpu, real_cap, real_up


def test_card():
    print("The card's safe zones")
    import gpudata as g
    cards = g.DATA["cards"]
    check("the table has the RTX 30, 40 and 50 series", len(cards) >= 28 and all(any(c["name"].endswith(n) for c in cards) for n in ("RTX 5090", "RTX 4090", "RTX 3060")))
    check("every figure in the table names its source", all(c.get("source", "").startswith("https://www.nvidia.c") and 80 <= c["max_temp_c"] <= 95
                                                            and c["tgp_w"] > 0 and c["vram_gb"] > 0 for c in cards))
    c = g.lookup("NVIDIA GeForce RTX 4060 Ti", 16380)
    check("two cards with one name are told apart by their memory", c and c["vram_gb"] == 16 and g.lookup("NVIDIA GeForce RTX 4060 Ti", 8188)["vram_gb"] == 8)
    check("'Ti' and 'Ti SUPER' are not mixed up", g.lookup("NVIDIA GeForce RTX 4070 Ti SUPER", 16376)["vram_gb"] == 16 and g.lookup("NVIDIA GeForce RTX 4070 Ti", 12282)["vram_gb"] == 12)
    check("a card that is not in the table is not guessed", g.lookup("NVIDIA GeForce RTX 2080", 8192) is None)
    raw = {"id": ["NVIDIA GeForce RTX 5090", "0x416E1458", "98.02.2E.00.C9"], "tlimit": ["64", "26"], "limits": ["400.00", "600.00", "600.00"],
           "q": ["        GPU Shutdown T.Limit Temp          : -5 C", "        GPU Slowdown T.Limit Temp          : -2 C", "        GPU Max Operating T.Limit Temp     : 0 C"],
           "events": ["Active", "Not Active", "Not Active", "Not Active", "Not Active"], "counters": ["17557000000", "0", "0", "0"]}
    x = g.parse_extra(raw)
    check("what the card says about itself is understood", x.get("name") == "NVIDIA GeForce RTX 5090" and x.get("tmax_sample") == 90 and x.get("power_min") == 400
          and x.get("rel_slowdown") == -2 and x["events"]["sw_power_cap"] is True and x["events"]["hw_thermal_slowdown"] is False
          and x["counters"]["sw_power_cap"] == 17557, x)
    check("a single line that arrives as plain text is understood too", g.parse_extra(dict(raw, q="GPU Shutdown T.Limit Temp : -5 C")).get("rel_shutdown") == -5)
    check("an older driver that knows fewer fields is no problem", g.parse_extra({"tlimit": None, "events": None}) == {} and g.parse_extra(None) == {})
    lim = g.limits({"name": x["name"], "sub_device_id": x.get("sub_device_id"), "tmax_samples": [89.4, 90.3, 90.5], "power_limit": 420, "gpu_mem_total": 32607,
                    "rel_slowdown": -2.0, "rel_shutdown": -5.0, "power_min": 400, "power_max": 600})
    z = g.zones(lim)
    check("the card's own maximum agrees with the maker's page", lim["temp_max"] == 90 and lim["temp_max_from"] == "card and table" and lim["temp_slowdown"] == 92 and lim["temp_shutdown"] == 95, lim)
    check("zones sit below the card's maximum", (z["warm"], z["hot"], z["limit"], z["max"]) == (75, 83, 87, 90), z)
    check("each temperature falls in its zone", [g.zone_of(t, z) for t in (40, 74, 75, 82, 83, 86, 87, 95)] == ["normal", "normal", "warm", "warm", "hot", "hot", "limit", "limit"])
    check("the heat guard starts where 'hot' starts, and stays inside its range", g.guard_temp(lim) == 83 and g.guard_temp(lim, 20) == 65 and g.guard_temp(lim, 200) == 87)
    first = g.limits({"name": x["name"], "tmax_samples": [89.9], "rel_slowdown": -2.0, "rel_shutdown": -5.0, "gpu_mem_total": 32607})
    check("on the first look the maker's page stands in for the card's own maximum", first["temp_max"] == 90 and first["temp_max_from"] == "table" and first["temp_shutdown"] == 95, first)
    check("a newer driver's wording of the thresholds is read too", g.parse_extra({"q": ["GPU Slowdown T.Limit Temp Specification        : -2 C"]}) == {"rel_slowdown": -2.0})
    unknown = g.limits({"name": "Some Future Card"})
    check("an unknown card gets a careful maximum, not a generous one", unknown["temp_max"] == g.ASSUMED_MAX_TEMP <= min(c["max_temp_c"] for c in cards) and unknown["temp_max_from"] == "assumed")
    check("a healthy reading is called safe", g.check(lim, 64, 420, 20000, x["events"])["level"] == "good")
    check("a power limit that is holding the card back is not an alarm", g.protecting(x["events"]) == [])
    check("a hot card is called hot", g.check(lim, 85, 420, 20000, {})["level"] == "serious" and g.check(lim, 88, 420, 20000, {})["level"] == "critical")
    check("a card slowing itself down is critical at any temperature", g.check(lim, 60, 300, 1000, {"hw_thermal_slowdown": True})["level"] == "critical")
    check("full memory is a warning", g.check(lim, 60, 300, 32000, {})["level"] == "warning")
    check("models are sized against the card's memory", [g.model_fit(s, 32607) for s in (17.7, 27, 37)] == ["fits", "tight", "too_big"])
    check("the board is named from its subsystem id", g.maker("0x416E1458") == "GIGABYTE" and "AORUS" in g.board("0x416E1458")["name"] and g.maker("0x00001234") is None)


def test_modes():
    print("Modes and their schedule")
    import modes
    from datetime import datetime
    d = modes.validate(modes.DEFAULT)
    check("out of the box there is a gaming mode, and nothing runs by the clock", modes.find(d, "gaming") and not any(w["on"] for w in d["schedule"]) and modes.active_window(d) is None)
    d["schedule"] = [{"mode": "quiet", "on": True, "from": "23:00", "to": "07:00", "days": [0]}]   # Monday nights
    at = lambda text: datetime.strptime(text, "%Y-%m-%d %H:%M").timestamp()
    inside = [bool(modes.active_window(d, at(t))) for t in ("2026-12-14 22:59", "2026-12-14 23:00", "2026-12-15 06:59", "2026-12-15 07:00", "2026-12-15 23:30")]
    check("a night window runs past midnight and belongs to the day it starts on", inside == [False, True, True, False, False], inside)
    nxt = modes.next_window(d, at("2026-12-15 08:00"))
    check("the next start is found a week ahead", nxt and datetime.fromtimestamp(nxt[1]).strftime("%Y-%m-%d %H:%M") == "2026-12-21 23:00", nxt)

    def refused(obj):
        try:
            modes.validate(obj)
        except ValueError:
            return True
        return False
    one = [{"id": "a", "name": "A"}]
    check("a schedule line for a mode that does not exist is refused", refused({"modes": one, "schedule": [{"mode": "zz", "from": "01:00", "to": "02:00", "days": [1]}]}))
    check("a time that is not a time is refused", refused({"modes": one, "schedule": [{"mode": "a", "from": "25:00", "to": "02:00", "days": [1]}]}))
    check("a window longer than the limit is refused", refused({"modes": one, "schedule": [{"mode": "a", "from": "01:00", "to": "23:00", "days": [1]}]}))
    check("a mode without a name is refused", refused({"modes": [{"id": "a", "name": "  "}]}) and refused({"modes": []}))
    clean = modes.validate({"modes": [{"id": "x", "name": "--forget <b>$(reboot)</b> Film night"}]})["modes"][0]["name"]
    check("a mode's name is kept as plain words", not clean.startswith("-") and not set("<>$`;|") & set(clean), clean)
    saved = modes.save({"modes": [{"id": "film", "name": "Film night", "icon": "🎬", "hours": 2}], "schedule": []})
    check("your own modes are saved and read back", modes.load() == saved and modes.find(modes.load(), "film night")["hours"] == 2)
    os.remove(modes.FILE)


def test_security():
    print("Security check and connecting a machine")
    import security
    check("a rule for this Mac alone is narrow", security.narrow(["192.168.1.20"], "192.168.1.20") and not security.narrow(["Any"], "192.168.1.20")
          and not security.narrow(["192.168.1.20", "LocalSubnet"], "192.168.1.20") and not security.narrow([], "192.168.1.20"))
    fix = security.fix_scope([{"id": "Ollama-In", "remote": ["Any"]}, {"id": "x'; Remove-Item C:\\ -Recurse #", "remote": ["Any"]}], "192.168.1.20")
    check("a fix never carries a rule name it cannot quote safely", "Remove-Item" not in fix["script"] and "Ollama-In" in fix["script"], fix["script"])
    ran = []
    real = security._run
    security._run = lambda cmd, timeout=15: ran.append(cmd) or (255, "", "")
    try:
        for host, user in (("-oProxyCommand=evil", "me"), ("192.168.1.50; reboot", "me"), ("192.168.1.50", "-l root"), ("192.168.1.50", "a b"), ("", "")):
            r = security.test_connection(host, user)
            check(f"an address or user name like {host[:12]!r} / {user!r} is refused before anything runs", not r["ok"] and not ran, ran)
    finally:
        security._run = real
    g = security.guide("windows", "192.168.1.50; reboot", "me")
    check("the guide leaves out an address it does not understand", "reboot" not in json.dumps(g) and "ITS-ADDRESS" in g["ssh_config"])
    g = security.guide("linux", "192.168.1.50", "me")
    check("the guide never shows the secret half of a key", "PRIVATE KEY" not in json.dumps(g) and g["os"] == "linux" and "setup-gpu-box.sh" in g["device"][0]["script"])
    tmp = tempfile.mkdtemp(prefix="hubtest-ssh-")
    ok, _ = security.make_key(tmp)
    if ok:   # ssh-keygen is there
        check("a new key is private to the user", oct(os.stat(os.path.join(tmp, "gpu_machine")).st_mode)[-3:] == "600" and os.path.exists(os.path.join(tmp, "gpu_machine.pub")))
        check("an existing key is never overwritten", security.make_key(tmp)[0] is False)
    cfg, sc = os.path.join(tmp, "config.json"), os.path.join(tmp, "ssh_config")
    with open(cfg, "w") as f:
        json.dump({"pc_ip": "10.0.0.9", "pc_mac": "AA:AA:AA:AA:AA:AA", "ssh_host": "old", "cap_watts": 300}, f)
    with open(sc, "w") as f:
        f.write("Host other\n  HostName example.org\n")
    real_key = security.chosen_key
    security.chosen_key = lambda: {"file": "gpu_machine", "kind": "ssh-ed25519", "key": "ssh-ed25519 AAAA"}
    try:
        ok, _ = security.save_device("192.168.1.50", "me", "windows", "0c:9d:92:11:22:33", cfg, sc)
        new = json.load(open(cfg))
        check("saving a machine keeps the other settings and a backup of the old file", ok and new["pc_ip"] == "192.168.1.50" and new["cap_watts"] == 300
              and new["pc_mac"] == "0C:9D:92:11:22:33" and any(n.startswith("config.json.bak-") for n in os.listdir(tmp)), new)
        text = open(sc).read()
        check("the SSH settings get one new entry and keep what was there", text.startswith("Host other") and text.count("Host gpu-192-168-1-50") == 1 and "IdentitiesOnly yes" in text)
        security.save_device("192.168.1.50", "me", "windows", "0C:9D:92:11:22:33", cfg, sc)
        check("saving twice does not add the entry twice", open(sc).read().count("Host gpu-192-168-1-50") == 1)
        check("a machine is not saved without its network card address", not security.save_device("192.168.1.50", "me", "windows", "", cfg, sc)[0])
        check("a Linux machine is not saved as the controlled one yet", not security.save_device("192.168.1.50", "me", "linux", "0C:9D:92:11:22:33", cfg, sc)[0])
    finally:
        security.chosen_key = real_key


def test_privacy():
    print("Privacy check before publishing")
    sys.path.insert(0, os.path.join(HUB_DIR, "tools"))
    import check_public as cp
    words = {"Ada Lovelace": "your full name", "Secret Project": "private_words.txt"}
    hits = lambda text: [what.split(" (")[0] + ": " + hit for _, what, hit in cp.scan_text(text, words)]
    check("your own words are found, whatever the case", hits("made by ada lovelace for the SECRET PROJECT") == ["personal: ada lovelace", "personal: SECRET PROJECT"])
    check("a word inside another word is not a find", hits("NadaLovelaces") == [])
    check("a home network address is found, a documented example is not", hits("ssh 192.168.77.31 or 192.168.1.50") == ["a private network address: 192.168.77.31"])  # check-public: ok
    check("a real network card address is found, the example is not", hits("0C:9D:92:AB:CD:EF AA:BB:CC:DD:EE:FF") == ["a network card address: 0C:9D:92:AB:CD:EF"])  # check-public: ok
    check("keys and tokens are found", len(hits("-----BEGIN OPENSSH " + "PRIVATE KEY-----")) == 1 and len(hits("token ghp_" + "a1B2" * 9)) == 1)
    check("home folder paths and e-mail addresses are found", hits("/Users/ada/x and ada@lovelace.org") == ["a home folder path: /Users/ada", "an e-mail address: ada@lovelace.org"])  # check-public: ok
    check("a line you have approved is left alone", hits("ada@lovelace.org  # check-public: ok") == [])
    tmp = tempfile.mkdtemp(prefix="hubtest-priv-")
    with open(os.path.join(tmp, "config.json"), "w") as f:
        json.dump({"pc_ip": "192.168.77.31", "pc_mac": "0C:9D:92:AB:CD:EF", "ssh_host": "tower", "webui_name": "Lovelace AI",  # check-public: ok
                   "stop_hooks": [["~/secret-project/run.sh", "hold", "{why}"]]}, f)
    with open(os.path.join(tmp, "clients.json"), "w") as f:
        json.dump({"Client reports": {"rank": 1, "seen_as": "/Users/ada/client-reports"}}, f)  # check-public: ok
    found = cp.personal_words(tmp, home=tmp)
    check("the personal values of your settings are looked for", all(w in found for w in ("192.168.77.31", "0C:9D:92:AB:CD:EF", "tower", "Lovelace AI", "secret-project", "Client reports", "client-reports")), sorted(found))  # check-public: ok
    check("ordinary words of a command are not", "hold" not in found and "{why}" not in found)
    if os.path.isdir(os.path.join(HUB_DIR, ".git")):
        leaks = []
        for name in cp.files():
            try:
                text = open(os.path.join(HUB_DIR, name), errors="replace").read()
            except OSError:
                continue
            leaks += [f"{name}:{n} {what}" for n, what, _ in cp.scan_text(text, {})]
        check("nothing in the files to publish looks like a key, an address of a real network or a home folder", not leaks, leaks[:5])


def test_app():
    print("Control app")
    import control_app
    ran = []
    real_run = control_app.subprocess.run

    class Done:
        returncode, stdout, stderr = 0, "ok\n", ""
    control_app.subprocess.run = lambda cmd, **kw: ran.append(cmd[2:]) or Done()
    try:
        do = control_app.do
        hub.Registry().change(lambda c: c.setdefault("Research", {"rank": hub.NORMAL}))
        check("stop for a while runs the stop command", do({"action": "stop", "when": "1h"})[0] and ran[-1][:2] == ["stop", "1h"], ran[-1:])
        check("a time that is not a time is refused", not do({"action": "stop", "when": "1h; rm -rf ~"})[0] and len(ran) == 1)
        check("reserve needs a time", not do({"action": "reserve"})[0] and len(ran) == 1)
        ok, _ = do({"action": "reserve", "when": "2h", "why": "--forget $(reboot) <b>video</b>"})
        check("the reason is passed as plain words, never as an option", ok and ran[-1][:2] == ["reserve", "2h"] and not ran[-1][2].startswith("-")
              and "$" not in ran[-1][2] and "<" not in ran[-1][2], ran[-1])
        check("the order of a known program can be changed", do({"action": "priority", "name": "Research", "rank": "1"})[0] and ran[-1] == ["priority", "Research", "1"])
        n = len(ran)
        check("an unknown program is refused", not do({"action": "priority", "name": "Nobody", "rank": "1"})[0] and len(ran) == n)
        check("a place that does not exist is refused", not do({"action": "priority", "name": "Research", "rank": "0; x"})[0] and len(ran) == n)
        check("an unknown command is refused", not do({"action": "format-disk"})[0] and len(ran) == n)
        check("an unknown switch is refused", not do({"action": "setting", "name": "cap_watts", "value": 600})[0])
        check("the step-aside switch is saved", do({"action": "setting", "name": "auto_yield", "value": False})[0] and pc5090.settings()["auto_yield"] is False)
        pc5090.set_setting("auto_yield", True)
        n = len(ran)
        check("a mode is started by its name on the list", do({"action": "mode", "id": "gaming"})[0] and ran[-1] == ["mode", "gaming"], ran[-1])
        check("a mode that does not exist is refused", not do({"action": "mode", "id": "gaming; reboot"})[0] and len(ran) == n + 1)
        check("restart and freeing the memory run their own commands", do({"action": "restart"})[0] and ran[-1] == ["restart"] and do({"action": "unload"})[0] and ran[-1] == ["unload"])
        import modes
        good = {"action": "modes_save", "modes": [{"id": "film", "name": "Film night", "icon": "🎬", "hours": 2}],
                "schedule": [{"mode": "film", "on": True, "from": "20:00", "to": "22:00", "days": [4]}]}
        check("modes with names of your own are saved from the page", do(good)[0] and modes.load()["modes"][0]["name"] == "Film night")
        check("a schedule that makes no sense is refused and nothing is saved", not do(dict(good, schedule=[{"mode": "film", "from": "9pm", "to": "22:00", "days": [4]}]))[0]
              and modes.load()["schedule"][0]["from"] == "20:00")
        os.remove(modes.FILE)
        check("the heat guard's temperature must suit the card", not do({"action": "setting", "name": "heat_guard_temp", "value": 99})[0]
              and not do({"action": "setting", "name": "heat_guard_temp", "value": "hot"})[0] and pc5090.settings()["heat_guard_temp"] is None)
        lo, hi = control_app.gpudata.guard_bounds(control_app.card_limits({}))
        check("... and is saved when it does", do({"action": "setting", "name": "heat_guard_temp", "value": lo + 2})[0] and pc5090.settings()["heat_guard_temp"] == lo + 2)
        pc5090.set_setting("heat_guard_temp", None)
        check("a machine is only saved right after it passed the connection test", not do({"action": "save_device", "host": "192.168.1.50", "user": "me"})[0])
        n = len(ran)
        state_file = os.path.join(control_app.STATE, "pc_state.json")
        had = open(state_file).read() if os.path.exists(state_file) else None
        if had is not None:
            os.remove(state_file)
        check("the power limit cannot be changed before the card has told its range", not do({"action": "power_limit", "watts": 450})[0] and len(ran) == n)
        with open(state_file, "w") as f:
            json.dump({"state": "awake", "power_limit": 420, "gpu_mem_total": 32607, "card": {"name": "NVIDIA GeForce RTX 5090", "power_min": 400, "power_max": 600, "power_default": 600}}, f)
        check("a power limit inside the card's range goes to the power command as a plain number", do({"action": "power_limit", "watts": 450.4})[0] and ran[-1] == ["power", "450"], ran[-1])
        n = len(ran)
        check("a power limit outside the card's range is refused by the app itself", not do({"action": "power_limit", "watts": 650})[0] and not do({"action": "power_limit", "watts": 100})[0] and len(ran) == n)
        check("words where a number belongs are refused", not do({"action": "power_limit", "watts": "450; reboot"})[0] and not do({"action": "power_limit", "watts": True})[0] and len(ran) == n)
        check("going back to the usual limit is its own fixed command", do({"action": "power_limit", "watts": None})[0] and ran[-1] == ["power", "reset"])
        os.remove(state_file)
        if had is not None:
            with open(state_file, "w") as f:
                f.write(had)
    finally:
        control_app.subprocess.run = real_run

    # the web side: only this Mac, only the page itself
    import http.client
    srv = control_app.Server(("127.0.0.1", 0), control_app.Handler)
    port = srv.server_address[1]
    control_app.ALLOWED_HOSTS.clear()
    control_app.ALLOWED_HOSTS.update({f"127.0.0.1:{port}"})
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def call(method, path, headers=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.request(method, path, body=body, headers=headers or {})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data, r
    post = {"Content-Type": "application/json"}
    body = json.dumps({"action": "setting", "name": "auto_yield", "value": False})
    st, data, r = call("GET", "/api/state")
    check("the page's data is served", st == 200 and "programs" in json.loads(data))
    check("a request addressed to another name is refused", call("GET", "/api/state", {"Host": "evil.example"})[0] == 403)
    check("a change without the page's token is refused", call("POST", "/api/do", post, body)[0] == 403 and pc5090.settings()["auto_yield"])
    check("a change from another web page is refused", call("POST", "/api/do", dict(post, **{"X-Hub-Token": control_app.TOKEN, "Origin": "http://evil.example"}), body)[0] == 403
          and pc5090.settings()["auto_yield"])
    st, data, _ = call("POST", "/api/do", dict(post, **{"X-Hub-Token": control_app.TOKEN, "Origin": f"http://127.0.0.1:{port}"}), body)
    check("the page itself can make the change", st == 200 and json.loads(data)["ok"] and pc5090.settings()["auto_yield"] is False)
    pc5090.set_setting("auto_yield", True)
    check("files outside the app's folder are not served", call("GET", "/../config.json")[0] == 404 and call("GET", "/control_app.py")[0] == 404)
    st, data, r = call("GET", "/")
    check("the page forbids scripts from anywhere else", st == 200 and "script-src 'self'" in r.getheader("Content-Security-Policy", ""))
    for key in ("1h", "7d"):
        d = json.loads(call("GET", f"/api/history?range={key}")[1])
        check(f"history for {key} has one value per step", len(d["temp"]) == len(d["util"]) and "who" in d)
    u = json.loads(call("GET", "/api/usage")[1])
    check("usage by day covers 14 days", len(u["days"]) == 14)
    state = json.loads(call("GET", "/api/state")[1])
    check("the page is told the card's zones, the heat guard and the modes", {"warm", "hot", "limit", "max"} <= set(state["card"]["zones"]) and "temp" in state["card"]["guard"]
          and state["modes"]["modes"] and "fit" in state)
    for period in control_app.PERIODS:
        sm = json.loads(call("GET", f"/api/summary?period={period}")[1])
        check(f"the summary for {period} is in plain words", isinstance(sm.get("text"), str) and sm["start"] < sm["end"] and set(sm["zone_secs"]) == {"normal", "warm", "hot", "limit"})
    gd = json.loads(call("GET", "/api/guide?os=windows&host=192.168.1.50%3Breboot&user=me")[1])
    check("the connection guide is served without anything it was not meant to carry", "reboot" not in json.dumps(gd) and "PRIVATE KEY" not in json.dumps(gd))
    import demo
    real, made = set(state), set(demo.state("working"))
    check("the demo page is given the same things as the real one", real - made == set() and made - real <= {"demo"}, (real - made, made - real))
    check("every demo scene can be drawn", all(demo.state(x)["card"]["zones"]["max"] == 90 for x in demo.SCENES))
    srv.shutdown()


if __name__ == "__main__":
    test_scheduler()
    test_proxy()
    test_cli()
    test_monitor()
    test_guards()
    test_power()
    test_card()
    test_modes()
    test_security()
    test_privacy()
    test_app()
    print()
    print("ALL PASSED" if not FAILED else f"{len(FAILED)} FAILED: {FAILED}")
    sys.exit(1 if FAILED else 0)
