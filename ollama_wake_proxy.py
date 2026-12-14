#!/usr/bin/env python3
"""Wake-on-demand proxy and priority controller in front of the GPU PC's Ollama.

Listens on 127.0.0.1:11435; every program on the Mac that wants the GPU talks to it.

Waking: metadata calls (model list, version, running models) are answered from cache
while the PC sleeps, so background polling never wakes it. Real work (chat, generate,
embed, ...) wakes the PC first and holds it awake until the response has finished.

Priority: each AI request is put in order by hub.py (who is asking, their rank, the
model they need) before it is sent on. A program is recognised by the folder and
command it runs from; it can also name itself with an X-Hub-Client header or by
using http://127.0.0.1:11435/as/NAME/ as its address.

Extra addresses for programs that want to cooperate:
  GET /hub/turn?model=NAME   {"go": true} or {"go": false, "why": ..., "retry_in": seconds}
  GET /hub/status            who is working and waiting, as JSON
  GET /hub/board             the same in plain English
"""
import http.client
import json
import os
import re
import select
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pc5090  # noqa: E402
import hub  # noqa: E402

LISTEN = ("127.0.0.1", 11435)
UPSTREAM = (pc5090.PC_IP, 11434)
CACHE_FILE = hub.CACHE_FILE
REGISTRY = hub.Registry()
SCHEDULER = hub.Scheduler()
# Answered from cache when the PC is asleep; refreshed whenever it is awake.
CACHEABLE = {"/api/tags", "/api/version", "/api/ps", "/v1/models"}
SLEEP_DEFAULTS = {"/api/ps": {"models": []}, "/api/version": {"version": "0.0.0"},
                  "/api/tags": {"models": []}, "/v1/models": {"object": "list", "data": []}}
HOP_HEADERS = {"connection", "keep-alive", "transfer-encoding", "content-length", "host"}
# Logged to the usage history as AI work / document reading.
AI_PATHS = {"/api/chat", "/api/generate", "/v1/chat/completions", "/v1/completions"}
EMBED_PATHS = {"/api/embed", "/api/embeddings", "/v1/embeddings"}

# A PC woken over the network goes back to sleep after ~2 idle minutes (Windows' unattended
# wake timeout). Keep it awake a little longer after each request so a conversation doesn't
# pay the wake-up delay on every message.
LINGER_SECS = 300

_lock = threading.Lock()
_awake_holders = 0
_awake_proc = None
_linger_timer = None


def load_cache():
    try:
        with open(CACHE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def save_cache(cache):
    os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
    tmp = CACHE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cache, f)
    os.replace(tmp, CACHE_FILE)


def hold_awake():
    """Ref-counted: one ssh keep-awake session shared by all in-flight requests."""
    global _awake_holders, _awake_proc, _linger_timer
    with _lock:
        _awake_holders += 1
        if _linger_timer is not None:
            _linger_timer.cancel()
            _linger_timer = None
        if _awake_proc is None or _awake_proc.poll() is not None:
            _awake_proc = subprocess.Popen(
                ["ssh", "-o", "BatchMode=yes", pc5090.SSH_HOST, pc5090.KEEP_AWAKE_PS],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _let_sleep():
    global _awake_proc, _linger_timer
    with _lock:
        if _awake_holders == 0 and _awake_proc is not None:
            _awake_proc.terminate()
            _awake_proc = None
        _linger_timer = None


def release_awake():
    global _awake_holders, _linger_timer
    with _lock:
        _awake_holders = max(_awake_holders - 1, 0)
        if _awake_holders == 0 and _linger_timer is None:
            _linger_timer = threading.Timer(LINGER_SECS, _let_sleep)
            _linger_timer.daemon = True
            _linger_timer.start()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"  # close after each response, so streaming needs no length

    def log_message(self, fmt, *args):
        pc5090.log("proxy " + (fmt % args))

    def _send_json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _busy(self, why, retry_in):
        """Tell the program to come back later, in words a person (or an AI reading the error) can act on."""
        body = json.dumps({"error": f"The 5090 is not taking this work right now: {why}. "
                                    f"Try again in about {hub.fmt_dur(retry_in)}; do not work around it."}).encode()
        self.send_response(503)
        self.send_header("Content-Type", "application/json")
        self.send_header("Retry-After", str(int(retry_in)))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _who(self, declared):
        """(name, rank) of the program behind this request; a program seen for the first time is announced."""
        if declared:
            name, rank, new = REGISTRY.resolve(declared=declared)
        else:
            name, rank, new = REGISTRY.resolve(proc=hub.peer_process(self.client_address[1], self.server.server_address[1]))
        if new:
            pc5090.log(f"proxy new program: {name}")
            pc5090.record("new_client", client=name)
            threading.Thread(target=pc5090.notify, daemon=True, args=(
                "New AI program on the 5090", f"{name} shares the GPU in turns until its priority is set.")).start()
        return name, rank

    def _alive(self):
        """False once the waiting program has hung up (the request was read in full, so any more input means closed)."""
        try:
            if select.select([self.connection], [], [], 0)[0]:
                return bool(self.connection.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT))
            return True
        except BlockingIOError:
            return True
        except OSError:
            return False

    @staticmethod
    def _hold_reason():
        hold = pc5090.current_hold()
        return hub.hold_text(hold) if hold else None

    def _hub(self, path, query, declared):
        if path == "/hub/status":
            return self._send_json(200, dict(SCHEDULER.snapshot(), hold=pc5090.current_hold()))
        if path == "/hub/turn":
            name, rank = self._who(declared)
            model = urllib.parse.parse_qs(query).get("model", [""])[0]
            why = self._hold_reason() if rank != hub.LIVE else None
            if why:
                return self._send_json(200, {"go": False, "why": why, "retry_in": 60, "you_are": name})
            go, why = SCHEDULER.ask_turn(name, rank, model)
            return self._send_json(200, {"go": go, "why": why, "retry_in": 0 if go else 10, "you_are": name})
        if path == "/hub/board":
            body = hub.board_text().encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return self.wfile.write(body)
        return self._send_json(404, {"error": "unknown /hub address"})

    def _forward(self, body):
        conn = http.client.HTTPConnection(UPSTREAM[0], UPSTREAM[1], timeout=3600)
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_HEADERS}
        if body is not None:
            headers["Content-Length"] = str(len(body))
        conn.request(self.command, self.path, body=body, headers=headers)
        return conn, conn.getresponse()

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        declared = self.headers.get("X-Hub-Client")
        named = re.match(r"/as/([^/]+)(/.*)$", self.path)
        if named:  # for programs that cannot set a header: http://127.0.0.1:11435/as/NAME/api/chat
            declared, self.path = urllib.parse.unquote(named.group(1)), named.group(2)
        path, _, query = self.path.partition("?")
        if path.startswith("/hub/"):
            return self._hub(path, query, declared)

        if path in CACHEABLE and self.command == "GET":
            cache = load_cache()
            if not pc5090.is_up():
                return self._send_json(200, cache.get(path, SLEEP_DEFAULTS[path]))
            conn, resp = self._forward(body)
            data = resp.read()
            if resp.status == 200:
                cache[path] = json.loads(data)
                save_cache(cache)
            self.send_response(resp.status)
            self.send_header("Content-Type", resp.getheader("Content-Type", "application/json"))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        # AI work: find out who is asking and wait for their turn
        name = ticket = None
        model, waited = "", 0
        if path in AI_PATHS or path in EMBED_PATHS:
            name, rank = self._who(declared)
            try:
                model = json.loads(body or b"{}").get("model", "") or ""
            except (ValueError, AttributeError):
                model = ""
            try:
                why = self._hold_reason() if rank != hub.LIVE else None
                if why:
                    raise hub.Busy(why, 300)
                if path in AI_PATHS:  # embedding models are small and fit beside anything: no queue
                    ticket = SCHEDULER.acquire(name, rank, model, alive=self._alive,
                                               refuse=self._hold_reason if rank != hub.LIVE else None)
            except hub.Busy as e:
                pc5090.log(f"proxy refused {name}: {e}")
                return self._busy(str(e), e.retry_in)
            except hub.Gone:
                return
            waited = round(ticket.held) if ticket else 0

        started = time.time()
        awake = False
        try:
            try:
                pc5090.ensure_up()
            except RuntimeError as e:
                return self._send_json(503, {"error": str(e)})
            hold_awake()
            awake = True
            started = time.time()
            conn, resp = self._forward(body)
            self.send_response(resp.status)
            for k, v in resp.getheaders():
                if k.lower() not in HOP_HEADERS:
                    self.send_header(k, v)
            self.end_headers()
            while True:
                chunk = resp.read1(65536) if hasattr(resp, "read1") else resp.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
            conn.close()
        except (BrokenPipeError, ConnectionResetError):
            pass  # client went away mid-stream
        finally:
            if awake:
                release_awake()
            if ticket:
                SCHEDULER.release(ticket)
            if name and awake:
                extra = {"waited": waited} if waited >= 2 else {}
                pc5090.record("embed" if path in EMBED_PATHS else "ai", source=name,
                              model=model, secs=round(time.time() - started), **extra)

    do_GET = do_POST = do_DELETE = do_PUT = do_HEAD = _handle


def publish_state(path=None, every=2):
    """Keep state/hub.json current (who is working, who is waiting) for the menu, the monitor and the board."""
    path = path or hub.HUB_STATE
    written = 0
    while True:
        try:
            if SCHEDULER.changed > written or time.time() - written > 10:
                written = time.time()
                tmp = path + ".tmp"
                with open(tmp, "w") as f:
                    json.dump(SCHEDULER.snapshot(), f)
                os.replace(tmp, path)
        except Exception as e:
            pc5090.log(f"proxy: could not write hub state: {e}")
        time.sleep(every)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64


if __name__ == "__main__":
    pc5090.log(f"proxy listening on {LISTEN[0]}:{LISTEN[1]}")
    if not os.path.exists(hub.NAMES_SINCE):
        os.makedirs(pc5090.STATE, exist_ok=True)
        with open(hub.NAMES_SINCE, "w") as f:
            f.write(str(time.time()))
    threading.Thread(target=publish_state, daemon=True).start()
    Server(LISTEN, Handler).serve_forever()
