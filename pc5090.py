#!/usr/bin/env python3
"""Mac-side bridge to the RTX 5090 PC: wake it, run local models via Ollama, let it sleep.

CLI:
  pc5090.py status
  pc5090.py wake
  pc5090.py sleep
  pc5090.py cap              (put the GPU power limit back to the one this tool keeps)
  pc5090.py power [WATTS|reset]   (show the card's power range, or change the limit this tool keeps; the card's
                              own range is the only range allowed. `reset` goes back to cap_watts in config.json)
  pc5090.py stop [WHEN]      (stop all AI work and free the GPU; pauses stop_hooks programs. WHEN: 1h, 90m,
                              07:00 ... it then resumes by itself; without WHEN it waits for `resume`)
  pc5090.py reserve WHEN [why]   (keep projects off the GPU for a while, e.g. for a game or video work on the PC)
  pc5090.py resume           (end a stop, reservation or mode now; `release` is the same)
  pc5090.py mode [NAME [WHEN]]   (start a mode, e.g. `mode gaming 2h`; without arguments lists the modes and schedule)
  pc5090.py unload           (take the AI models out of the GPU's memory; they load again when next needed)
  pc5090.py restart          (restart the PC)
  pc5090.py board            (who is using the GPU, who is waiting, priority order, last 24 hours)
  pc5090.py priority [NAME RANK]   (RANK: live, 1-4, normal, last, off; without arguments shows the order)
  pc5090.py shutdown
  pc5090.py monitor          (background loop for the menu bar app; see pcmonitor.py)
  pc5090.py ask "prompt" [--model qwen3:32b] [--system "..."] [--think]
  pc5090.py file PATH "instruction" [--model ...]
"""
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timedelta

HUB = os.path.dirname(os.path.abspath(__file__))


def _load_config():
    path = os.environ.get("AIHUB_CONFIG") or os.path.join(HUB, "config.json")
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        if "--demo" in sys.argv:   # the demo needs no machine: it runs on the example values
            with open(os.path.join(HUB, "config.example.json")) as f:
                return json.load(f)
        sys.exit(f"Missing {path}. Copy config.example.json to config.json and fill in your PC's details.")


CONFIG = _load_config()
PC_IP = CONFIG["pc_ip"]
PC_MAC = CONFIG["pc_mac"]
BROADCAST = CONFIG.get("broadcast") or PC_IP.rsplit(".", 1)[0] + ".255"
OLLAMA = f"http://{PC_IP}:11434"
SSH_HOST = CONFIG.get("ssh_host", "pc5090")
DEFAULT_MODEL = CONFIG.get("default_model", "qwen3:32b")
CAP_WATTS = int(CONFIG.get("cap_watts") or 0)  # GPU power limit kept by this tool (the PC sets it at boot/wake, the monitor restores it); 0 = none
STATE = os.path.join(HUB, "state")
LOG = os.path.join(HUB, "logs", "pc5090.log")
EVENTS = os.path.join(STATE, "events.jsonl")  # usage history; rendered by pcmonitor.py
CONTROL = os.path.join(STATE, "control.json")  # the stop or reservation in force, if any
SETTINGS_FILE = os.path.join(STATE, "settings.json")  # switches changed from the control app
POWER_FILE = os.path.join(STATE, "power.json")  # the power limit chosen in the control app, if any (it wins over cap_watts)
DEFAULT_SETTINGS = {
    # projects step aside by themselves while a game, a video tool or another program at the PC uses the GPU
    "auto_yield": CONFIG.get("hub", {}).get("yield_to_pc_use", True),
    # projects pause by themselves when the GPU gets hot, and carry on when it has cooled down
    "heat_guard": CONFIG.get("heat_guard", True),
    # the temperature the heat guard acts at; None = where the card's "hot" zone starts (see gpudata.py)
    "heat_guard_temp": CONFIG.get("heat_guard_temp"),
    # a notification on the Mac when the GPU gets hot, protects itself, or a PC disk is nearly full
    "notify_alerts": CONFIG.get("notify_alerts", True),
}
NUMBER_SETTINGS = {"heat_guard_temp": (40, 110)}  # the allowed range; the heat guard narrows it to the card's own
PROXY = "http://127.0.0.1:11435"  # the Mac's wake-on-demand proxy and priority controller (ollama_wake_proxy.py)

# Holds a Windows power request for as long as the ssh session lives, so the PC
# can't fall asleep mid-job. Killing the ssh client releases it.
KEEP_AWAKE_PS = (
    "Add-Type -Name P -Namespace W -MemberDefinition "
    "'[DllImport(\"kernel32.dll\")] public static extern uint SetThreadExecutionState(uint f);'; "
    "[W.P]::SetThreadExecutionState(0x80000001) | Out-Null; Start-Sleep 86400"
)


def log(msg):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")


def record(kind, **fields):
    """Append one usage event (Mac side) for the human-readable history."""
    os.makedirs(STATE, exist_ok=True)
    with open(EVENTS, "a") as f:
        f.write(json.dumps({"ts": time.time(), "kind": kind, **fields}) + "\n")


def _http(path, payload=None, timeout=5):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(OLLAMA + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def is_up():
    try:
        _http("/api/version", timeout=2)
        return True
    except Exception:
        return False


def wake():
    mac = bytes.fromhex(PC_MAC.replace(":", ""))
    packet = b"\xff" * 6 + mac * 16
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for addr in (BROADCAST, "255.255.255.255"):
            for port in (9, 7):
                s.sendto(packet, (addr, port))
    log("magic packet sent")


def ensure_up(timeout=150):
    if is_up():
        return 0.0
    record("wake_request")
    start = time.time()
    while time.time() - start < timeout:
        wake()
        for _ in range(5):
            time.sleep(2)
            if is_up():
                took = time.time() - start
                log(f"PC up after {took:.0f}s")
                return took
    raise RuntimeError(f"PC did not wake within {timeout}s (check BIOS Wake-on-LAN / power)")


@contextmanager
def keep_awake():
    p = subprocess.Popen(["ssh", "-o", "BatchMode=yes", SSH_HOST, KEEP_AWAKE_PS],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        yield
    finally:
        p.terminate()


def sleep_pc():
    if not is_up():
        return "already asleep or off"
    subprocess.Popen(["ssh", "-o", "BatchMode=yes", SSH_HOST,
                      "Start-Process rundll32.exe 'powrprof.dll,SetSuspendState 0,1,0'"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    log("sleep requested")
    record("sleep_request")
    return "sleep requested"


def _run_hooks(key, why=""):
    """Run the commands listed under `key` in config.json (each a list of program + arguments).
    Used to pause and resume other programs that feed the GPU, e.g. a long-running batch job;
    without this, a stop only lasts until that program sends its next request.
    "{why}" in an argument becomes the reason in plain words (letters, digits and simple punctuation only:
    part of it can come from a program's name on the PC, so it is never passed on as it is)."""
    import re
    words = re.sub(r"[^\w .,()-]", "", why or "")[:80].strip() or "stopped from the 5090 menu or app"
    done = []
    for cmd in CONFIG.get(key, []):
        try:
            args = [os.path.expanduser(c).replace("{why}", words) for c in cmd]
            r = subprocess.run(args, capture_output=True, text=True, timeout=60)
            done.append(f"{os.path.basename(cmd[0])} {' '.join(args[1:])}: {'ok' if r.returncode == 0 else 'failed'}")
        except Exception as e:
            done.append(f"{cmd}: {e}")
    if done:
        log(f"{key}: " + "; ".join(done))
    return done


def notify(title, text):
    """A macOS notification. The words are passed as arguments, never pasted into the script."""
    subprocess.run(["/usr/bin/osascript", "-e", "on run argv", "-e",
                    "display notification (item 2 of argv) with title (item 1 of argv)", "-e", "end run",
                    str(title), str(text)], capture_output=True, timeout=20)


def parse_when(text):
    """'2h', '90m', '1h30m', '45' (minutes) or a clock time like '07:00' (the next time it is that time) -> epoch."""
    text = text.strip().lower().replace("until ", "").replace("for ", "")
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
    if m:
        now = datetime.now()
        t = now.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
        return (t if t > now else t + timedelta(days=1)).timestamp()
    m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)\s*h(?:ours?)?)?\s*(?:(\d+)\s*m(?:in)?)?", text)
    if m and (m.group(1) or m.group(2)):
        return time.time() + float(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60
    if text.isdigit():
        return time.time() + int(text) * 60
    raise ValueError(f"cannot read the time {text!r}: use 2h, 90m, 1h30m or a clock time like 07:00")


def settings():
    out = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_FILE) as f:
            out.update({k: v for k, v in json.load(f).items() if k in DEFAULT_SETTINGS})
    except (OSError, ValueError):
        pass
    return out


def set_setting(name, value):
    if name not in DEFAULT_SETTINGS:
        raise ValueError(f"unknown setting {name!r}")
    current = settings()
    if name in NUMBER_SETTINGS:
        lo, hi = NUMBER_SETTINGS[name]
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= value <= hi):
            raise ValueError(f"{name} must be a number from {lo} to {hi}")
        value = None if value is None else int(round(value))
    else:
        value = bool(value)
    current[name] = value
    os.makedirs(STATE, exist_ok=True)
    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(current, f)
    os.replace(tmp, SETTINGS_FILE)
    record("setting", name=name, value=value)
    return current


def read_control():
    try:
        with open(CONTROL) as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def read_hold():
    """The stop or reservation on file: {"kind", "since", "until" (None = no end time), "why"}. kind is "stop",
    "reserve", "auto" (the monitor's own: a program at the PC is using the GPU; it ends when that stops) or
    "heat" (the monitor's heat guard: the GPU got hot; it ends when the GPU has cooled down)."""
    return read_control().get("hold") or None


def current_hold():
    """The stop or reservation in force now, else None. One whose time has run out no longer holds anything
    back; the monitor notices within seconds and lets the paused programs carry on (resume_tasks)."""
    hold = read_hold()
    if hold and hold.get("until") and time.time() >= hold["until"]:
        return None
    return hold


def _write_hold(hold, skip_auto=False):
    """skip_auto: the user pressed Resume while a program at the PC still had the GPU, so the monitor must not
    step aside again for it; cleared once the PC's GPU is free."""
    os.makedirs(STATE, exist_ok=True)
    tmp = CONTROL + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"hold": hold, "skip_auto": bool(skip_auto)}, f)
    os.replace(tmp, CONTROL)


def stop_tasks(until=None, why="", kind="stop"):
    """Keep projects off the GPU until `until` (epoch; None = until resume_tasks). Programs listed under stop_hooks
    in config.json are paused properly; other projects are refused by the proxy. Live questions still work.
    kind "stop" also cancels whatever is running by restarting Ollama on the PC; "reserve", "auto" and "heat" let
    the request in progress finish and then unload the models, so a game or a video tool gets the whole GPU (or,
    for "heat", the GPU can cool down)."""
    _write_hold({"kind": kind, "since": time.time(), "until": until, "why": why})
    hooks = _run_hooks("stop_hooks", why if kind in ("auto", "heat") else f"GPU reserved, {why}" if kind == "reserve" and why
                       else "GPU reserved" if kind == "reserve" else "")
    record("stop", hooks=len(hooks), until=until, why=why, hold=kind)
    paused = f" (paused: {'; '.join(hooks)})" if hooks else ""
    when = f" until {time.strftime('%a %H:%M', time.localtime(until))}" if until else " until Resume"
    if kind == "stop":
        subprocess.run(["pkill", "-f", "SetThreadExecutionState"], capture_output=True)
    if not is_up():
        return f"PC is not awake; projects stay off it{when}{paused}"
    if kind == "stop":
        subprocess.run(["ssh", "-o", "BatchMode=yes", SSH_HOST,
                        "Get-Process ollama* -ea 0 | Stop-Process -Force; Start-Sleep 2; Start-ScheduledTask 'Ollama Server'"],
                       capture_output=True, timeout=60)
        log(f"AI tasks stopped{when}")
        return f"AI tasks stopped{when}; models unloaded{paused}"
    try:
        unload_models()
    except Exception as e:
        log(f"reserve: could not unload models: {e}")
    log(f"GPU {'given to the PC' if kind == 'auto' else 'rested by the heat guard' if kind == 'heat' else 'reserved'}{when}: {why}")
    if kind == "auto":
        return f"projects stepped aside ({why}); the models are unloaded{paused}"
    if kind == "heat":
        return f"projects paused by the heat guard ({why}); the models are unloaded{paused}"
    return f"GPU reserved{when}; projects wait and the models are unloaded{paused}"


def unload_models():
    """Take the AI models out of the GPU's memory. A request in progress finishes first; a model loads again by
    itself the next time a program asks for it. Returns the names that were asked to leave."""
    names = [m["name"] for m in _http("/api/ps")["models"]]
    for name in names:
        _http("/api/generate", {"model": name, "keep_alive": 0}, timeout=60)
    return names


def resume_tasks(auto=False):
    """End a stop or reservation: let the paused programs carry on (resume_hooks in config.json)."""
    hold = read_hold()
    _write_hold(None, skip_auto=bool(hold and hold.get("kind") == "auto" and not auto))
    hooks = _run_hooks("resume_hooks")
    record("resume", hooks=len(hooks), auto=auto, hold=(hold or {}).get("kind"))
    return "resumed" + (f": {'; '.join(hooks)}" if hooks else " (nothing to resume)")


def shutdown_pc():
    if not is_up():
        return "already asleep or off"
    subprocess.run(["ssh", "-o", "BatchMode=yes", SSH_HOST,
                    "shutdown /s /t 10 /c 'Shut down from the Mac menu'"], capture_output=True, timeout=30)
    log("shutdown requested")
    record("shutdown_request")
    return "shutting down in 10 seconds"


def restart_pc():
    if not is_up():
        return "the PC is asleep or off; wake it first"
    subprocess.run(["ssh", "-o", "BatchMode=yes", SSH_HOST,
                    "shutdown /r /t 10 /c 'Restarted from the Mac'"], capture_output=True, timeout=30)
    log("restart requested")
    record("restart_request")
    return "restarting in 10 seconds"


def cap_watts():
    """The GPU power limit this tool keeps, in watts: the one chosen in the control app, else cap_watts
    from config.json, else 0 (the card is left at whatever it has)."""
    try:
        with open(POWER_FILE) as f:
            w = json.load(f).get("watts")
        if isinstance(w, (int, float)) and not isinstance(w, bool) and 30 <= w <= 1200:
            return int(w)
    except (OSError, ValueError, AttributeError):
        pass
    return CAP_WATTS


def _gpu(command, timeout=30):
    """Run one nvidia-smi command on the PC and return what it printed."""
    return subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", SSH_HOST, command],
                          capture_output=True, text=True, timeout=timeout).stdout


def apply_cap(was=None):
    """Put the GPU power limit back to the one this tool keeps. The PC may set its own at boot and wake, and a
    driver update resets it to the factory limit; the monitor calls this when the card's limit is another one."""
    watts = cap_watts()
    if not watts:
        return "no power limit is kept (choose one in the control app, or set cap_watts in config.json)"
    out = _gpu(f"nvidia-smi -pl {watts}")
    log(f"power limit set to {watts} W" + (f" (was {was} W)" if was else ""))
    record("cap_restored", watts=watts, was=was)
    return out.strip().splitlines()[-1] if out.strip() else f"requested {watts} W"


def power_range():
    """What the card itself says about its power limit: {"min", "max", "default", "now"} in watts, or None
    when it does not answer. Only limits inside min..max can be set; the card refuses anything else."""
    out = _gpu("nvidia-smi --query-gpu=power.min_limit,power.max_limit,power.default_limit,power.limit --format=csv,noheader,nounits")
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        try:
            lo, hi, default, cur = (float(p) for p in parts)
        except ValueError:
            continue
        if 0 < lo <= hi:
            return {"min": int(-(-lo // 1)), "max": int(hi), "default": round(default), "now": round(cur)}
    return None


def set_power_limit(watts):
    """Change the GPU's power limit now, and keep it from here on (after a restart or a driver update too).
    `watts` must be inside the card's own range; None goes back to cap_watts from config.json, or, if there
    is none, to the card's own default with no limit kept. Raises ValueError with a plain reason."""
    if watts is not None and (isinstance(watts, bool) or not isinstance(watts, (int, float))):
        raise ValueError("the power limit must be a number of watts")
    if not is_up():
        raise ValueError("the PC is asleep: wake it first, the card has to be on to take a new limit")
    rng = power_range()
    if not rng:
        raise ValueError("the card did not tell its power range, so nothing was changed")
    if watts is None:
        target = CAP_WATTS or rng["default"]
    else:
        target = int(round(watts))
    if not rng["min"] <= target <= rng["max"]:
        raise ValueError(f"this card's power limit can be set from {rng['min']} to {rng['max']} W")
    try:
        with open(POWER_FILE) as f:
            before = f.read()
    except OSError:
        before = None

    def keep(text):   # what this tool keeps is written first, so the monitor never puts the old limit back in between
        if text is None:
            if os.path.exists(POWER_FILE):
                os.remove(POWER_FILE)
            return
        os.makedirs(STATE, exist_ok=True)
        with open(POWER_FILE + ".tmp", "w") as f:
            f.write(text)
        os.replace(POWER_FILE + ".tmp", POWER_FILE)
    keep(None if watts is None else json.dumps({"watts": target, "since": time.time()}))
    said = _gpu(f"nvidia-smi -pl {target}")
    now = power_range()
    if not now or abs(now["now"] - target) > 1:
        keep(before)
        raise ValueError("the card did not take the new limit, so nothing was changed"
                         + (f" ({said.strip().splitlines()[-1][:120]})" if said.strip() else ""))
    log(f"power limit changed to {target} W (was {rng['now']} W)")
    record("power_set", watts=target, was=rng["now"], kept=cap_watts())
    if target == rng["now"]:
        return f"the power limit is {target} W"
    return f"power limit {target} W now (was {rng['now']} W)"


def status():
    out = {"pc_awake": is_up()}
    hold = current_hold()
    if hold:
        out["projects_on_hold"] = {"kind": hold["kind"], "why": hold.get("why", ""),
                                   "until": time.strftime("%a %H:%M", time.localtime(hold["until"]))
                                   if hold.get("until") else "until Resume"}
    try:
        with open(os.path.join(STATE, "hub.json")) as f:
            live = json.load(f)
        if time.time() - live.get("updated", 0) < 60:
            out["working_now"] = sorted({f"{w['client']} ({w['model']})" for w in live.get("working", [])})
            out["waiting"] = [f"{w['client']}: {w['why']}" for w in live.get("waiting", [])]
    except (OSError, ValueError):
        pass
    if out["pc_awake"]:
        out["ollama_version"] = _http("/api/version")["version"]
        out["installed_models"] = [m["name"] for m in _http("/api/tags")["models"]]
        out["loaded_models"] = [m["name"] for m in _http("/api/ps")["models"]]
        try:
            gpu = subprocess.run(
                ["ssh", "-o", "BatchMode=yes", SSH_HOST,
                 "nvidia-smi --query-gpu=temperature.gpu,power.draw,power.limit,memory.used --format=csv,noheader"],
                capture_output=True, text=True, timeout=15).stdout.strip()
            out["gpu"] = gpu.splitlines()[-1] if gpu else None
        except Exception:
            out["gpu"] = None
    return out


def client_name():
    """How this program is listed by the priority controller: PC5090_CLIENT if set, else Claude/Codex plus the
    project folder it was started in."""
    if os.environ.get("PC5090_CLIENT"):
        return os.environ["PC5090_CLIENT"]
    home, cwd = os.path.expanduser("~"), os.getcwd()
    rel = os.path.relpath(cwd, home)
    if cwd != home and not rel.startswith("..") and not rel.startswith("Library") and not rel.startswith("."):
        return f"Claude/Codex ({os.path.basename(cwd)})"
    return "Claude/Codex"


def ask(prompt, model=DEFAULT_MODEL, system=None, think=False, num_ctx=16384, timeout=1800):
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    body = {"model": model, "messages": msgs, "stream": False, "think": think,
            "options": {"num_ctx": num_ctx}}
    t = time.time()
    who = client_name()
    # Through the Mac's proxy, which wakes the PC, keeps it awake, puts the request in priority order and logs it.
    req = urllib.request.Request(PROXY + "/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "X-Hub-Client": who})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            r = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        try:
            why = json.loads(e.read()).get("error", "")
        except ValueError:
            why = ""
        raise RuntimeError(why or f"the 5090 answered with an error ({e.code})") from None
    except urllib.error.URLError as e:
        if not isinstance(e.reason, ConnectionRefusedError):
            raise
        # the proxy is not running: talk to the PC directly, as before
        ensure_up()
        with keep_awake():
            r = _http("/api/chat", body, timeout=timeout)
        record("ai", source=who, model=model, secs=round(time.time() - t))
    log(f"ask model={model} chars_in={len(prompt)} secs={time.time() - t:.0f}")
    return r["message"]["content"].strip()


def check_readable(path):
    """Only ordinary files in the home folder: no dot-folders (.ssh, .codex...) and no ~/Library."""
    real = os.path.realpath(os.path.expanduser(path))
    home = os.path.realpath(os.path.expanduser("~"))
    rel = os.path.relpath(real, home)
    parts = rel.split(os.sep)
    if rel.startswith("..") or parts[0] == "Library" or any(p.startswith(".") for p in parts):
        raise PermissionError(f"pc5090 may only read files in your home folders (not hidden or Library): {path}")
    return real


def read_text(path):
    path = check_readable(path)
    if path.lower().endswith((".pdf", ".docx", ".doc", ".rtf", ".html", ".htm", ".pages")):
        # textutil handles office/web formats; PDFs go through the Swift PDFKit helper
        if path.lower().endswith(".pdf"):
            helper = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pdftext.swift")
            return subprocess.run(["swift", helper, path], capture_output=True, text=True, check=True).stdout
        return subprocess.run(["textutil", "-convert", "txt", "-stdout", path],
                              capture_output=True, text=True, check=True).stdout
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def process_file(path, instruction, model=DEFAULT_MODEL, chunk_chars=24000):
    """Run `instruction` over each chunk of a document on the PC; return per-chunk results."""
    text = read_text(path)
    chunks = [text[i:i + chunk_chars] for i in range(0, len(text), chunk_chars)] or [""]
    system = ("You process one part of a larger document. Follow the instruction using only this part. "
              "If the part has nothing relevant, reply exactly: NOTHING RELEVANT.")
    results = []
    for n, chunk in enumerate(chunks, 1):
        reply = ask(f"INSTRUCTION:\n{instruction}\n\nDOCUMENT PART {n}/{len(chunks)}:\n{chunk}",
                    model=model, system=system, num_ctx=32768)
        if reply.strip().upper() != "NOTHING RELEVANT.":
            results.append(f"--- part {n}/{len(chunks)} ---\n{reply}")
    return f"[{os.path.basename(path)}: {len(text):,} chars, {len(chunks)} parts]\n\n" + \
        ("\n\n".join(results) or "No relevant content found.")


def set_priority(hub, args):
    reg = hub.Registry()
    if not args.name:
        return "\n".join(f"{hub.rank_label(c.get('rank', hub.NORMAL))}: {n}" + ("  [NEW: not ranked yet]" if c.get("new") else "")
                         for n, c in sorted(reg.clients().items(), key=lambda kv: (kv[1].get("rank", hub.NORMAL), kv[0].lower())))
    name = hub.clean_name(args.name)
    if args.forget:
        reg.change(lambda c: c.pop(name, None))
        return f"{name}: removed from the list"
    rank = None
    if args.rank is not None:
        words = {"live": hub.LIVE, "normal": hub.NORMAL, "last": hub.LAST, "background": hub.LAST, "off": hub.OFF}
        rank = words.get(args.rank.lower(), int(args.rank) if args.rank.isdigit() else None)
        if rank is None or not (rank in (hub.LIVE, hub.OFF) or 1 <= rank <= hub.LAST):
            sys.exit("RANK is one of: live, 1-4 (1 = most important project), normal, last, off")

    def change(clients):
        c = clients.setdefault(name, {"rank": hub.NORMAL})
        if rank is not None:
            c["rank"] = rank
            c.pop("new", None)
        if args.what:
            c["what"] = args.what
        if args.match:
            c["match"] = sorted(set(c.get("match", [])) | set(args.match))
    clients = reg.change(change)
    if rank is not None:
        record("priority", client=name, rank=rank)
    return f"{name}: {hub.rank_label(clients[name]['rank'])}"


def main(argv):
    import argparse
    p = argparse.ArgumentParser(prog="pc5090")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("wake")
    sub.add_parser("sleep")
    sub.add_parser("cap", help="put the GPU power limit back to the one this tool keeps")
    pw = sub.add_parser("power", help="show the card's power range, or change the limit: power 450, power reset")
    pw.add_argument("watts", nargs="?")
    st = sub.add_parser("stop", help="stop AI work; with a time (1h, 90m, 07:00) it resumes by itself")
    st.add_argument("when", nargs="?")
    st.add_argument("why", nargs="*")
    rs = sub.add_parser("reserve", help="keep projects off the GPU for a while (game, video work on the PC)")
    rs.add_argument("when")
    rs.add_argument("why", nargs="*")
    sub.add_parser("resume")
    sub.add_parser("release")
    md = sub.add_parser("mode", help="start a named mode (projects wait); without a name, list the modes")
    md.add_argument("name", nargs="?")
    md.add_argument("when", nargs="?")
    bd = sub.add_parser("board", help="who is using the GPU, who is waiting, priority order")
    bd.add_argument("--json", action="store_true")
    pr = sub.add_parser("priority", help="show or set a program's place in the order")
    pr.add_argument("name", nargs="?")
    pr.add_argument("rank", nargs="?", help="live, 1-4 (1 = most important), normal, last, off")
    pr.add_argument("--what", help="one line on what this program is")
    pr.add_argument("--match", action="append", help="text in the program's folder or command that identifies it")
    pr.add_argument("--forget", action="store_true", help="remove the program from the list")
    sub.add_parser("shutdown")
    sub.add_parser("restart")
    sub.add_parser("unload", help="take the AI models out of the GPU's memory")
    sub.add_parser("monitor")
    a = sub.add_parser("ask")
    a.add_argument("prompt")
    a.add_argument("--model", default=DEFAULT_MODEL)
    a.add_argument("--system")
    a.add_argument("--think", action="store_true")
    f = sub.add_parser("file")
    f.add_argument("path")
    f.add_argument("instruction")
    f.add_argument("--model", default=DEFAULT_MODEL)
    args = p.parse_args(argv)

    if args.cmd == "status":
        print(json.dumps(status(), indent=2))
    elif args.cmd == "wake":
        print(f"awake (waited {ensure_up():.0f}s)")
    elif args.cmd == "sleep":
        print(sleep_pc())
    elif args.cmd == "cap":
        ensure_up()
        print(apply_cap())
    elif args.cmd == "power":
        if args.watts is None:
            rng = power_range() if is_up() else None
            kept = cap_watts()
            print(f"Limit kept by this tool: {kept} W" if kept else "No power limit is kept by this tool.")
            print(f"The card: {rng['now']} W now; it can be set from {rng['min']} to {rng['max']} W; its own default is {rng['default']} W."
                  if rng else "The PC is asleep or did not answer, so the card's own range is not known right now.")
        else:
            if args.watts != "reset" and not re.fullmatch(r"\d{2,4}", args.watts):
                sys.exit("Give a number of watts, e.g. `power 450`, or `power reset`.")
            try:
                print(set_power_limit(None if args.watts == "reset" else int(args.watts)))
            except ValueError as e:
                sys.exit(str(e)[:1].upper() + str(e)[1:] + ".")
    elif args.cmd == "stop":
        print(stop_tasks(parse_when(args.when) if args.when else None, " ".join(args.why)))
    elif args.cmd == "reserve":
        until = parse_when(args.when)
        if until - time.time() > 8 * 3600:
            sys.exit("A reservation can be 8 hours at most; for longer use `stop`.")
        print(stop_tasks(until, " ".join(args.why) or "the PC is in use", kind="reserve"))
    elif args.cmd in ("resume", "release"):
        print(resume_tasks())
    elif args.cmd == "mode":
        import modes
        data = modes.load()
        if not args.name:
            days = "Mon Tue Wed Thu Fri Sat Sun".split()
            for m in data["modes"]:
                print(f"{m['icon']} {m['name']} (id {m['id']}), usually {m['hours']:g} h")
            for w in data["schedule"]:
                m = modes.find(data, w["mode"])
                print(f"  {'on ' if w['on'] else 'off'} {m['name']}: {w['from']} to {w['to']}, {' '.join(days[d] for d in w['days'])}")
        else:
            m = modes.find(data, args.name)
            if not m:
                sys.exit(f"No mode called {args.name!r}. Modes: {', '.join(x['name'] for x in data['modes'])}")
            until = parse_when(args.when) if args.when else None
            if until and until - time.time() > modes.MAX_HOURS * 3600:
                sys.exit(f"A mode can last {modes.MAX_HOURS} hours at most.")
            print(f"{m['name']}: " + modes.start(m, until))
    elif args.cmd == "board":
        import hub
        print(json.dumps(hub.board(), indent=1) if args.json else hub.board_text())
    elif args.cmd == "priority":
        import hub
        print(set_priority(hub, args))
    elif args.cmd == "shutdown":
        print(shutdown_pc())
    elif args.cmd == "restart":
        print(restart_pc())
    elif args.cmd == "unload":
        if not is_up():
            print("the PC is asleep or off: nothing is in the GPU's memory")
        else:
            names = unload_models()
            print(f"asked to leave the GPU's memory: {', '.join(names)}" if names else "no AI model was in the GPU's memory")
    elif args.cmd == "monitor":
        import pcmonitor
        pcmonitor.run()
    elif args.cmd == "ask":
        print(ask(args.prompt, args.model, args.system, args.think))
    elif args.cmd == "file":
        print(process_file(args.path, args.instruction, args.model))


if __name__ == "__main__":
    main(sys.argv[1:])
