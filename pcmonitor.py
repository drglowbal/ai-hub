#!/usr/bin/env python3
"""Background monitor for the 5090 menu bar app.

Every 20 s it works out whether the PC is awake, asleep or off and writes
state/pc_state.json for the menu. While the PC is awake it also pulls the PC's
own power history (sleep, wake, start-up, shutdown) over SSH, and combines it
with what the Mac did (AI requests, wake/sleep commands, power-cap fixes) into a
plain-English log: logs/pc-usage.txt (full) and state/recent.json (menu).

It also ends a timed stop or reservation when its time is up (so paused programs
carry on by themselves) and reminds you once a day while an open-ended stop is
still in force.

What happens at the PC itself is noted too: every look at the PC lists the programs
using the GPU (a game, a video or image tool, anything), so their sessions appear in
the log, a GPU history is kept for charts (state/gpu_history.jsonl), and projects
step aside by themselves while such a program is using the GPU.

The card's own safety figures are read as well (how far it is from its maximum
temperature, its power range, whether it has had to slow itself down): see gpudata.py.
The heat guard pauses projects when the GPU gets hot and lets them carry on when it
has cooled; anything worth knowing (hot, the card protecting itself, a PC disk nearly
full) gets a line in the log and, if wanted, a notification.
"""
import base64
import bisect
import json
import os
import re
import socket
import subprocess
import time
from datetime import datetime, timezone

import pc5090
import hub
import gpudata
import modes
from eventlog import EventLog

STATE_FILE = os.path.join(pc5090.STATE, "pc_state.json")
SYNC_FILE = os.path.join(pc5090.STATE, "pc_history_sync.json")
RECENT_FILE = os.path.join(pc5090.STATE, "recent.json")
USAGE_LOG = os.path.join(pc5090.HUB, "logs", "pc-usage.txt")
TEMPS_FILE = os.path.join(pc5090.STATE, "gpu_max_temps.json")  # {"YYYY-MM-DD": highest °C seen that day}
GPU_HISTORY = os.path.join(pc5090.STATE, "gpu_history.jsonl")  # one line per look: [time, °C, W, % busy, MB used, fan %]
USAGE_DAYS = os.path.join(pc5090.STATE, "usage_days.json")     # per day and program: GPU seconds and requests
TIMELINE = os.path.join(pc5090.STATE, "timeline.json")         # the latest lines of the usage log, for the control app
HISTORY_DAYS = 30
POLL_SECS = 20
DETAIL_SECS = 60       # how often to look at the GPU while it is idle
DETAIL_BUSY_SECS = 30  # ... and while it is working, or a program at the PC is using it
DIRECT_END = 90        # a program at the PC that has let go of the GPU for this long has finished
FULL_SECS = 600        # how often to ask the card for what does not change (its name, power range, thresholds)
ALERT_EVERY = 1800     # the same warning is not repeated more often than this
HEAT_MIN_REST = 120    # the heat guard keeps projects paused at least this long
SYNC_SECS = 15 * 60
NAG_AFTER = 12 * 3600  # an open-ended stop older than this gets a daily reminder

# Runs on the PC: power-related System events since a UTC time, as JSON.
PS_HISTORY = r"""
$s=[DateTime]::Parse('__SINCE__').ToLocalTime()
$ev=Get-WinEvent -FilterHashtable @{LogName='System';StartTime=$s;Id=1,12,13,41,42,1074,6008} -ea 0 |
  ? { ($_.ProviderName -match 'Power-Troubleshooter') -or ($_.ProviderName -match 'Kernel-General' -and $_.Id -in 12,13) -or
      ($_.ProviderName -match 'Kernel-Power' -and $_.Id -in 41,42) -or ($_.ProviderName -eq 'User32') -or ($_.ProviderName -eq 'EventLog' -and $_.Id -eq 6008) }
$out=@($ev | % { [pscustomobject]@{id=$_.Id; p=($_.ProviderName -replace 'Microsoft-Windows-',''); utc=$_.TimeCreated.ToUniversalTime().ToString('o');
  msg=((($_.Message -replace '[^\x20-\x7E\r\n]','') -split "`r?`n" | ? { $_ -match '\S' } | select -First 8) -join ' | ')} })
ConvertTo-Json -InputObject $out -Compress
"""


# Runs on the PC: GPU readings, every program using the 5090 (Windows' own per-program counters, the ones Task
# Manager shows), programs on the PC that talk to its AI service directly, free disk space. Only program names
# leave the PC (for Python or Node, the script's name too): no window titles, no full command lines.
PS_LIVE = r"""
$ProgressPreference='SilentlyContinue'
function Nm($id){
  $pr=Get-Process -Id $id -ea 0
  if(-not $pr){ return $null }
  $h=''
  if($pr.ProcessName -match '^(python|pythonw|node|java|javaw)$'){
    $cl=(Get-CimInstance Win32_Process -Filter "ProcessId=$id" -ea 0).CommandLine
    if($cl -match '(?i)comfyui'){$h='ComfyUI'}
    elseif($cl -match '(?i)\s-m\s+([\w\.]+)'){$h=$matches[1]}
    elseif($cl -match '(?i)([\w\-]+)\.(py|js|jar)\b'){$h=$matches[1]}
  }
  @{n=$pr.ProcessName; d=[string]$pr.Description; h=$h}
}
$g=(nvidia-smi --query-gpu=temperature.gpu,power.draw,power.limit,utilization.gpu,memory.used,memory.total,fan.speed,driver_version --format=csv,noheader,nounits) -split ',\s*'
$luid=''
Get-ChildItem 'HKLM:\SOFTWARE\Microsoft\DirectX' -ea 0 | % {
  $k=Get-ItemProperty $_.PSPath -ea 0
  if($k.Description -match 'NVIDIA' -and $k.AdapterLuid){ $luid='luid_0x{0:x8}_0x{1:x8}' -f [int64]($k.AdapterLuid -shr 32), [int64]($k.AdapterLuid -band 0xffffffffL) }
}
$c=Get-Counter '\GPU Engine(*)\Utilization Percentage','\GPU Process Memory(*)\Dedicated Usage' -ea 0
$work=@{}; $video=@{}; $mem=@{}
foreach($s in $c.CounterSamples){
  $i=$s.InstanceName
  if($luid -and $i -notlike "*$luid*"){ continue }
  if($i -match '^pid_(\d+)_.*engtype_(\w+)'){
    $k="$($matches[1])|$($matches[2])"
    if($matches[2] -match '^(3d|compute|cuda)'){ $work[$k]=[double]$work[$k]+$s.CookedValue }
    elseif($matches[2] -match '^video'){ $video[$k]=[double]$video[$k]+$s.CookedValue }
  }
  elseif($i -match '^pid_(\d+)_'){ $mem[$matches[1]]=[double]$mem[$matches[1]]+$s.CookedValue }
}
$u=@{}; $v=@{}
foreach($k in $work.Keys){ $p=($k -split '\|')[0]; if($work[$k] -gt [double]$u[$p]){ $u[$p]=$work[$k] } }
foreach($k in $video.Keys){ $p=($k -split '\|')[0]; if($video[$k] -gt [double]$v[$p]){ $v[$p]=$video[$k] } }
$procs=@(foreach($p in (@($mem.Keys)+@($u.Keys)+@($v.Keys) | sort -Unique)){
  $uu=[math]::Round([double]$u[$p],1); $vv=[math]::Round([double]$v[$p],1); $m=[math]::Round([double]$mem[$p]/1MB)
  if($uu -ge 1 -or $vv -ge 1 -or $m -ge 200){
    $n=Nm $p
    if($n){ [pscustomobject]@{n=$n.n; d=$n.d; h=$n.h; u=$uu; v=$vv; m=$m} }
  }
})
$local=@(Get-NetTCPConnection -RemotePort 11434 -State Established -ea 0 | % { $_.OwningProcess } | sort -Unique |
  % { Nm $_ } | ? { $_ -and $_.n -notmatch '^ollama' } | % { [pscustomobject]$_ })
# The card's own safety figures. Each group is asked for separately: an older driver that does not know a
# field refuses the whole question, and then that group is simply left out.
function Q($f){ $o=nvidia-smi --query-gpu=$f --format=csv,noheader,nounits 2>$null; if($LASTEXITCODE -eq 0 -and $o){ ,@((@($o)[0]) -split ',\s*') } else { $null } }
$x=@{}
$x.tlimit=Q 'temperature.gpu,temperature.gpu.tlimit'
$x.events=Q 'clocks_event_reasons.sw_power_cap,clocks_event_reasons.hw_slowdown,clocks_event_reasons.hw_thermal_slowdown,clocks_event_reasons.hw_power_brake_slowdown,clocks_event_reasons.sw_thermal_slowdown'
if(-not $x.events){ $x.events=Q 'clocks_throttle_reasons.sw_power_cap,clocks_throttle_reasons.hw_slowdown,clocks_throttle_reasons.hw_thermal_slowdown,clocks_throttle_reasons.hw_power_brake_slowdown,clocks_throttle_reasons.sw_thermal_slowdown' }
$x.counters=Q 'clocks_event_reasons_counters.sw_power_cap,clocks_event_reasons_counters.sw_thermal_slowdown,clocks_event_reasons_counters.hw_thermal_slowdown,clocks_event_reasons_counters.hw_power_brake_slowdown'
if(__FULL__){
  $x.id=Q 'name,pci.sub_device_id,vbios_version'
  $x.limits=Q 'power.min_limit,power.max_limit,power.default_limit'
  $x.q=@(nvidia-smi -q | Select-String -Pattern 'GPU (Shutdown|Slowdown|Max Operating)( T\.Limit)? Temp' | % { $_.Line.Trim() } | select -First 6)
}
$disks=@(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' -ea 0 | % { [pscustomobject]@{d=$_.DeviceID; free=[math]::Round($_.FreeSpace/1GB); size=[math]::Round($_.Size/1GB)} })
ConvertTo-Json -Compress -Depth 4 -InputObject @{gpu=$g; procs=$procs; ai_local=$local; luid=$luid; disk=[math]::Round((Get-PSDrive C).Free/1GB); extra=$x; disks=$disks}
"""

AI_PROC = re.compile(r"^(ollama|llama)", re.I)  # the AI service itself: its work is already logged by program name
DESKTOP_PROC = re.compile(r"^(dwm|explorer|csrss|system|idle|searchhost|startmenuexperiencehost|shellexperiencehost|"
                          r"textinputhost|lockapp|widgets|applicationframehost|systemsettings|taskmgr|nv.*|"
                          r"msedgewebview2|steamwebhelper|logioptions.*|lghub.*|chrome|msedge|firefox|brave|opera)$",
                          re.I)  # Windows, its helpers and web browsers: on the GPU all day, never a reason to pause
AI_LOCAL = "AI used at the PC by "              # + the programs on the PC that talk to its AI service themselves
AI_DIRECT = "AI used without the controller"   # the AI service is busy although the controller sent it nothing
IDLE_RELEASE = 1800    # a program that only holds GPU memory, idle this long, no longer keeps projects waiting


# ---------- helpers ----------

def now():
    return time.time()


def read_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)


def named_since():
    try:
        with open(hub.NAMES_SINCE) as f:
            return float(f.read())
    except (OSError, ValueError):
        return 0


LOG = EventLog(pc5090.EVENTS, named_since())  # the usage history, read a little at a time


def port_open(port, timeout=1.5):
    try:
        with socket.create_connection((pc5090.PC_IP, port), timeout=timeout):
            return True
    except OSError:
        return False


def iso_to_ts(s):
    s = s.strip().rstrip("Z")
    s = re.sub(r"(\.\d{6})\d+", r"\1", s)  # Windows gives 7 fractional digits
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp() if "+" not in s else \
        datetime.fromisoformat(s).timestamp()


def ssh_ps(script, timeout=40):
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    r = subprocess.run(["ssh", "-o", "BatchMode=yes", pc5090.SSH_HOST,
                        f"powershell -NoProfile -EncodedCommand {enc}"],
                       capture_output=True, text=True, timeout=timeout)
    return r.stdout


# ---------- PC history ----------

def parse_pc_events(raw):
    """Turn Windows events into simple records: woke / slept / started / shutdown_by / shutdown / unexpected."""
    items = json.loads(raw) if raw.strip() else []
    if isinstance(items, dict):
        items = [items]
    sleeps = [(iso_to_ts(e["utc"]), re.search(r"Sleep Reason: ([^|]+)", e["msg"])) for e in items
              if e["id"] == 42 and "Kernel-Power" in e["p"]]
    recs = []
    for e in items:
        ts, msg, p = iso_to_ts(e["utc"]), e["msg"], e["p"]
        if e["id"] == 1 and "Power-Troubleshooter" in p:
            st = re.search(r"Sleep Time: (\S+)", msg)
            wt = re.search(r"Wake Time: (\S+)", msg)
            src = re.search(r"Wake Source: ([^|]+)", msg)
            if st and wt:
                sleep_ts = iso_to_ts(st.group(1))
                reason = next((m.group(1).strip() for t, m in sleeps if m and abs(t - sleep_ts) < 300), "")
                recs.append({"kind": "pc", "type": "slept", "ts": sleep_ts, "reason": reason})
                recs.append({"kind": "pc", "type": "woke", "ts": iso_to_ts(wt.group(1)),
                             "source": src.group(1).strip() if src else ""})
        elif e["id"] == 12 and "Kernel-General" in p:
            recs.append({"kind": "pc", "type": "started", "ts": ts})
        elif e["id"] == 13 and "Kernel-General" in p:
            recs.append({"kind": "pc", "type": "shutdown", "ts": ts})
        elif e["id"] == 1074 and p == "User32":
            how = "restart" if re.search(r"restart", msg, re.I) else "power off"
            proc = re.search(r"The process (\S+)", msg)
            comment = re.search(r"Comment: ([^|]*)", msg)
            recs.append({"kind": "pc", "type": "shutdown_by", "ts": ts, "how": how,
                         "process": os.path.basename(proc.group(1)) if proc else "",
                         "comment": comment.group(1).strip() if comment else ""})
        elif (e["id"] == 41 and "Kernel-Power" in p) or (e["id"] == 6008 and p == "EventLog"):
            recs.append({"kind": "pc", "type": "unexpected", "ts": ts})
    return recs


def sync_history():
    sync = read_json(SYNC_FILE, {})
    since = sync.get("last_utc", now() - 7 * 86400) - 600
    since_iso = datetime.fromtimestamp(since, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        recs = parse_pc_events(ssh_ps(PS_HISTORY.replace("__SINCE__", since_iso)))
    except Exception as e:
        pc5090.log(f"monitor: history sync failed: {e}")
        return
    LOG.refresh()
    new = [r for r in recs if (r["type"], round(r["ts"])) not in LOG.pc_seen]
    if new:
        os.makedirs(pc5090.STATE, exist_ok=True)
        with open(pc5090.EVENTS, "a") as f:
            for r in new:
                f.write(json.dumps(r) + "\n")
    write_json(SYNC_FILE, {"last_utc": now()})


# ---------- plain-English rendering ----------

def describe(others, bursts, last_sync):
    """Return [(ts, icon, text)] in time order. `others` are the events that are not AI work; `bursts` the AI work,
    already merged into bursts (see eventlog.py)."""
    lines = []
    others = sorted(others, key=lambda e: e["ts"])
    pc = [e for e in others if e["kind"] == "pc"]
    mac = [e for e in others if e["kind"] != "pc"]
    times = {}  # kind -> sorted times, so "did the Mac ask for this around then?" is a quick lookup
    for e in mac:
        times.setdefault(e["kind"], []).append(e["ts"])

    def near(_, kind, ts, before, after):
        ts_list = times.get(kind, [])
        i = bisect.bisect_left(ts_list, ts - before)
        return i < len(ts_list) and ts_list[i] <= ts + after

    mode_names = modes.load()
    awake_from = None
    for e in pc:
        t, ty = e["ts"], e["type"]
        if ty == "woke":
            src = e.get("source", "")
            if near(mac, "wake_request", t, 180, 30):
                who = "by the Mac"
            elif "USB" in src or "HID" in src:
                who = "at the PC (keyboard or mouse)"
            elif "Power Button" in src:
                who = "at the PC (power button)"
            elif "Ethernet" in src:
                who = "over the network"
            else:
                who = "reason unknown" if src in ("", "Unknown") else src
            lines.append((t, "☀️", f"Woke up, {who}"))
            awake_from = t
        elif ty == "started":
            who = " by the Mac" if near(mac, "wake_request", t, 240, 60) else ""
            lines.append((t, "⏻", f"Turned on{who}"))
            awake_from = t
        elif ty == "slept":
            if any(x["type"] in ("shutdown_by", "shutdown") and 0 <= t - x["ts"] < 180 for x in pc):
                continue  # Windows also logs a "sleep" for its own shutdown; not a real sleep
            r = e.get("reason", "")
            if near(mac, "sleep_request", t, 120, 30):
                why = "put to sleep by the Mac"
            elif "Idle" in r:
                why = "nobody was using it"
            elif "Application API" in r:
                why = "put to sleep from the PC"
            elif "Button" in r:
                why = "power button"
            else:
                why = r.lower() or "reason unknown"
            dur = f" (was awake {fmt_dur(t - awake_from)})" if awake_from and t > awake_from else ""
            lines.append((t, "🌙", f"Went to sleep, {why}{dur}"))
            awake_from = None
        elif ty == "shutdown_by":
            if "Mac menu" in e.get("comment", ""):
                txt = "Shut down from the Mac menu"
            elif "from the Mac" in e.get("comment", ""):
                txt = "Restarted from the Mac"
            elif e.get("how") == "restart":
                txt = "Restarted" + (" for Windows updates" if re.search(r"TrustedInstaller|MoUso|wuauclt|svchost", e.get("process", ""), re.I)
                                     else " from the PC")
            else:
                txt = "Shut down from the PC"
            icon = "🔄" if e.get("how") == "restart" else "⏻"
            dur = f" (was on {fmt_dur(t - awake_from)})" if awake_from and t > awake_from else ""
            lines.append((t, icon, txt + dur))
            awake_from = None
        elif ty == "shutdown":
            if not any(x["type"] == "shutdown_by" and abs(x["ts"] - t) < 180 for x in pc):
                lines.append((t, "⏻", "Shut down"))
                awake_from = None
        elif ty == "unexpected":
            lines.append((t, "⚠️", "Lost power or was forced off (not shut down properly)"))
            awake_from = None

    # AI work: requests less than 10 minutes apart are one line
    for b in bursts:
        n, srcs, models = b["n"], sorted(b["sources"]), sorted(b["models"])
        if b["embed_only"]:
            lines.append((b["ts"], "📚", f"Read documents for search ({n} part{'s' if n > 1 else ''}, {', '.join(srcs)})"))
        else:
            lines.append((b["ts"], "🤖", f"AI used: {n} request{'s' if n > 1 else ''} from {' and '.join(srcs)}"
                                          f" ({', '.join(models)}), about {fmt_dur(b['work'])} of work"))

    for e in mac:
        if e["kind"] == "stop":
            when = f" until {datetime.fromtimestamp(e['until']).strftime('%H:%M')}" if e.get("until") else " until Resume"
            if e.get("hold") == "auto":
                lines.append((e["ts"], "⏸", f"Projects stepped aside by themselves: {e.get('why', 'the PC is in use')}"))
            elif e.get("hold") == "heat":
                lines.append((e["ts"], "🌡️", f"Heat guard paused projects: {e.get('why', 'the GPU is hot')}"))
            elif e.get("hold") == "reserve":
                mode = modes.by_name(mode_names, e.get("why"))
                if mode:
                    lines.append((e["ts"], mode["icon"], f"{mode['name']}{when}: projects wait"))
                else:
                    lines.append((e["ts"], "🔒", f"GPU reserved{when}" + (f": {e['why']}" if e.get("why") else "")))
            else:
                paused = " (batch jobs paused)" if e.get("hooks") else ""
                lines.append((e["ts"], "⏹", f"AI tasks stopped{when}{paused}"))
        elif e["kind"] == "resume":
            lines.append((e["ts"], "▶️", "Projects carried on by themselves (the GPU at the PC is free again)"
                          if e.get("auto") and e.get("hold") == "auto"
                          else "Projects carried on by themselves (the GPU has cooled down)" if e.get("auto") and e.get("hold") == "heat"
                          else "AI tasks resumed by themselves (the time was up)" if e.get("auto") else "AI tasks resumed"))
        elif e["kind"] == "alert":
            icon = {"hot": "🌡️", "protect": "🛡️", "disk": "💾"}.get(e.get("what"), "⚠️")
            lines.append((e["ts"], icon, str(e.get("text", ""))[:200]))
        elif e["kind"] == "direct":
            size = f", {e['vram_mb'] / 1000:.0f} GB of its memory" if e.get("vram_mb", 0) >= 1000 else ""
            if e.get("ai"):
                lines.append((e.get("start", e["ts"]), "🖥️", f"{e.get('source')}, for {fmt_dur(e.get('secs', 0))}"))
            else:
                lines.append((e.get("start", e["ts"]), "🎮",
                              f"At the PC: {e.get('source')} used the GPU for {fmt_dur(e.get('secs', 0))}"
                              f" (up to {e.get('max_util', 0):.0f}% busy{size})"))
        elif e["kind"] == "new_client":
            lines.append((e["ts"], "🆕", f"New AI program: {e.get('client')} (shares in turns until ranked)"))
        elif e["kind"] == "priority":
            lines.append((e["ts"], "🔢", f"Priority set: {e.get('client')} is now {hub.rank_label(e.get('rank', hub.NORMAL))}"))
        elif e["kind"] == "power_limit":  # history from when the menu still had a game mode
            on = e.get("watts", pc5090.CAP_WATTS) > pc5090.CAP_WATTS
            lines.append((e["ts"], "🎮", f"Game mode {'on' if on else 'off'} ({e.get('watts')} W)"))
        elif e["kind"] == "cap_restored" and e.get("was"):
            why = "e.g. after a driver update" if e["was"] > e.get("watts", 0) else "the PC's own setting when it starts"
            lines.append((e["ts"], "🛡️", f"GPU power limit was {e['was']:.0f} W ({why}): put back to {e['watts']} W"))
        elif e["kind"] == "power_set" and e.get("was") != e.get("watts"):
            lines.append((e["ts"], "⚡", f"Power limit changed from {e.get('was')} W to {e.get('watts')} W"))
        elif e["kind"] == "seen_down" and e["ts"] > last_sync:
            lines.append((e["ts"], "💤", "Went quiet: asleep or off (details appear after it next wakes)"))
    return sorted(lines, key=lambda x: x[0])


def fmt_dur(secs):
    secs = int(max(secs, 0))
    if secs < 60:
        return f"{secs} s"
    h, m = divmod(secs // 60, 60)
    return f"{h} h {m} min" if h else f"{m} min"


def day_label(dt, today):
    delta = (today - dt.date()).days
    return "Today" if delta == 0 else "Yesterday" if delta == 1 else dt.strftime("%a %d %b")


def render():
    LOG.refresh()
    last_sync = read_json(SYNC_FILE, {}).get("last_utc", 0)
    lines = describe(LOG.others, LOG.all_bursts(), last_sync)
    lines.sort(key=lambda x: x[0])
    write_json(USAGE_DAYS, dict(sorted(LOG.days.items())[-60:]))
    write_json(TIMELINE, [[round(ts), icon, text] for ts, icon, text in lines[-500:]])
    today = datetime.now().date()

    out = ["GPU PC: usage history (times are the Mac's local time)", "=" * 60, ""]
    by_day = {}
    for ts, icon, text in lines:
        by_day.setdefault(datetime.fromtimestamp(ts).date(), []).append((ts, icon, text))
    max_temps = read_json(TEMPS_FILE, {})
    for day in sorted(by_day, reverse=True)[:30]:
        header = datetime.combine(day, datetime.min.time()).strftime("%A %d %B %Y")
        if str(day) in max_temps:
            header += f"  ·  GPU highest {max_temps[str(day)]} °C"
        out.append(header)
        for ts, icon, text in by_day[day]:
            out.append(f"  {datetime.fromtimestamp(ts).strftime('%H:%M')}  {icon}  {text}")
        out.append("")
    os.makedirs(os.path.dirname(USAGE_LOG), exist_ok=True)
    with open(USAGE_LOG, "w") as f:
        f.write("\n".join(out))

    recent = [f"{day_label(datetime.fromtimestamp(ts), today)} {datetime.fromtimestamp(ts).strftime('%H:%M')}  {icon}  {text}"
              for ts, icon, text in lines[-12:]][::-1]
    write_json(RECENT_FILE, recent)


# ---------- main loop ----------

def pc_live(full=True):
    """One look at the PC: GPU readings, the programs using the GPU, free disk space, the card's own safety
    figures. `full` also asks for what does not change from one look to the next."""
    raw = ssh_ps(PS_LIVE.replace("__FULL__", "$true" if full else "$false"), timeout=30)
    d = json.loads(raw[raw.index("{"):])
    g = [str(x).strip() for x in d["gpu"]]

    def num(x):
        return None if not x or x.startswith("[") else float(x)  # nvidia-smi prints [N/A] for what it cannot read
    for p in d.get("procs") or []:  # several engines of one kind can add up to more than the whole GPU
        p["u"], p["v"] = min(100, round(p.get("u") or 0)), min(100, round(p.get("v") or 0))
    return {"gpu_temp": int(num(g[0])), "gpu_watts": round(num(g[1])), "power_limit": round(num(g[2])),
            "gpu_util": int(num(g[3])), "gpu_mem_used": int(num(g[4])), "gpu_mem_total": int(num(g[5])),
            "gpu_fan": None if num(g[6]) is None else int(num(g[6])), "driver": g[7],
            "disk_free_gb": d.get("disk"), "procs": d.get("procs") or [], "ai_local": d.get("ai_local") or [],
            "extra": d.get("extra") or {}, "disks": [x for x in (d.get("disks") or []) if isinstance(x, dict) and x.get("d")]}


def note_card(st, extra):
    """Keep what the card says about itself: st["card"] holds what stays the same (name, power range,
    thresholds, the last samples of its maximum temperature), st["gpu_*"] what belongs to this look."""
    x = gpudata.parse_extra(extra)
    card = st.setdefault("card", {})
    for k in ("name", "sub_device_id", "vbios", "power_min", "power_max", "power_default",
              "abs_max", "abs_slowdown", "abs_shutdown", "rel_slowdown", "rel_shutdown"):
        if x.get(k) is not None:
            card[k] = x[k]
    if x.get("tmax_sample") is not None:
        card["tmax_samples"] = (card.get("tmax_samples") or [])[-29:] + [round(x["tmax_sample"], 2)]
    st["gpu_tlimit"] = x.get("tlimit")
    st["gpu_events"] = x.get("events")
    prev = st.get("gpu_counters") or {}
    st["gpu_counters"] = x.get("counters")
    # seconds the card spent slowing itself down since the last look (the counters start again at 0 with the driver)
    grew = {k: v - prev[k] for k, v in (x.get("counters") or {}).items()
            if k != "sw_power_cap" and v is not None and prev.get(k) is not None and v > prev[k]}
    return grew


def card_limits(st):
    return gpudata.limits(dict(st.get("card") or {}, power_limit=st.get("power_limit"), gpu_mem_total=st.get("gpu_mem_total")),
                          pc5090.CONFIG)


def alert(st, what, text, title, every=ALERT_EVERY, key=None):
    """One line in the log and, if wanted, a notification; the same warning at most once per `every` seconds."""
    seen = st.setdefault("alerted", {})
    key = key or what
    if now() - seen.get(key, 0) < every:
        return False
    seen[key] = now()
    pc5090.record("alert", what=what, text=text)
    pc5090.log(f"monitor: alert: {text}")
    if pc5090.settings()["notify_alerts"]:
        pc5090.notify(title, text)
    return True


def heat_guard(st, fresh=False):
    """Pause projects when the GPU is hotter than the guard temperature on two looks in a row, and let them carry on
    when it has cooled down. A program at the PC itself cannot be paused from here; for that there is only a warning.
    `fresh`: the GPU was read just now (a reading is only counted once)."""
    s = pc5090.settings()
    hold = pc5090.read_hold()
    temp = st.get("gpu_temp") if st.get("state") == "awake" else None
    lim = card_limits(st)
    guard = gpudata.guard_temp(lim, s["heat_guard_temp"])
    if hold and hold.get("kind") == "heat":
        st.pop("hot_looks", None)
        cooled = temp is None or temp <= guard - gpudata.RESUME_BELOW_GUARD
        if (cooled and now() - hold["since"] >= HEAT_MIN_REST) or not s["heat_guard"]:
            pc5090.log("monitor: the GPU has cooled down, " + pc5090.resume_tasks(auto=True))
        return
    if temp is None or temp < guard:
        st.pop("hot_looks", None)
        return
    if not fresh:
        return
    st["hot_looks"] = st.get("hot_looks", 0) + 1
    if st["hot_looks"] < 2:
        return
    apps = [k for k, v in st.get("direct", {}).items() if not v.get("ai") and not v.get("gone")]
    if s["heat_guard"] and not hold:
        why = f"the GPU reached {temp} °C (heat guard at {guard} °C)"
        pc5090.log("monitor: " + pc5090.stop_tasks(None, why, kind="heat"))
        seen = st.setdefault("alerted", {})
        seen["hot"] = now()  # the pause is in the log already: no second line for the same heat
        if s["notify_alerts"] and now() - seen.get("guard", 0) >= ALERT_EVERY:
            seen["guard"] = now()
            pc5090.notify("5090: heat guard paused projects",
                          f"The GPU reached {temp} °C. Projects carry on by themselves when it has cooled down."
                          + (f" {' and '.join(apps)} at the PC is still using it." if apps else ""))
    elif apps:
        alert(st, "hot", f"GPU hot: {temp} °C while {' and '.join(apps)} is using it at the PC (its limit is {lim['temp_max']} °C). "
              "The Mac cannot pause a program at the PC.", "5090: the GPU is hot")


def watch_card(st, grew):
    """Warnings that are not the heat guard's: the hot zone, the card slowing itself down, a disk nearly full."""
    lim = card_limits(st)
    z = gpudata.zones(lim)
    temp = st.get("gpu_temp")
    prot = gpudata.protecting(st.get("gpu_events"))
    if prot or grew:
        heat = any("thermal" in k for k in list(prot) + list(grew))
        secs = max(grew.values()) if grew else 0
        alert(st, "protect", "The card slowed itself down to protect itself" + (" from heat" if heat else " (power)")
              + (f", for about {fmt_dur(secs)}" if secs >= 1 else "") + (f", at {temp} °C" if temp is not None else "") + ".",
              "5090: the card is protecting itself")
    if gpudata.zone_of(temp, z) in ("hot", "limit"):
        st["zone_looks"] = st.get("zone_looks", 0) + 1
        if st["zone_looks"] >= 2:
            alert(st, "hot", f"GPU hot: {temp} °C (hot from {z['hot']} °C; the card slows itself down at {z['max']} °C).",
                  "5090: the GPU is hot")
    else:
        st.pop("zone_looks", None)
    for d in st.get("disks") or []:
        if d.get("size") and d.get("free") is not None and d["free"] < max(15, d["size"] * 0.03):
            alert(st, "disk", f"PC drive {d['d']} is nearly full: {d['free']} GB free of {d['size']} GB.",
                  "5090: a PC disk is nearly full", every=86400, key="disk " + str(d["d"]))


def proc_kind(p):
    return "ai" if AI_PROC.match(p["n"]) else "desktop" if DESKTOP_PROC.match(p["n"]) else "app"


def proc_label(p):
    if p.get("h"):
        return p["h"] if p["h"] == "ComfyUI" else f"{p.get('d') or p['n']} ({p['h']})"
    return p.get("d") or p["n"]


def track_direct(st, procs, ai_local=()):
    """Keep st["direct"]: what is using the GPU at the PC itself, with when it started. A session opens when a
    program really works the GPU, stays open while it still holds a good part of it (a paused game keeps its
    memory), and is written to the history when it has let go for DIRECT_END seconds."""
    t = now()
    sessions = st.setdefault("direct", {})
    seen = {}
    for p in procs:
        if proc_kind(p) == "app":  # "u" is real work (3D, compute); playing a video does not count
            s = seen.setdefault(proc_label(p), {"u": 0, "m": 0, "ai": False})
            s["u"], s["m"] = max(s["u"], p["u"]), s["m"] + p["m"]
    ai_busy = max([p["u"] for p in procs if proc_kind(p) == "ai"] or [0])
    ai_mem = sum(p["m"] for p in procs if proc_kind(p) == "ai")
    names = sorted({proc_label(p) for p in ai_local})
    if names:  # a program on the PC is talking to the PC's own AI service: it does not pass through the Mac
        seen[AI_LOCAL + " and ".join(names)] = {"u": ai_busy, "m": ai_mem, "ai": True, "there": True}
    else:
        live = read_json(hub.HUB_STATE, {}) or {}
        quiet = t - live.get("updated", 0) < 30 and not live.get("working") and not live.get("queued") \
            and (LOG.cur is None or t - LOG.cur["last"] > 30)
        if quiet and ai_busy >= 25:
            seen[AI_DIRECT] = {"u": ai_busy, "m": ai_mem, "ai": True}
    for label, s in seen.items():
        heavy = s.get("there") or s["u"] >= 25 or (s["m"] >= 4000 and s["u"] >= 8)
        holding = not s["ai"] and (s["u"] >= 5 or s["m"] >= 1500)
        cur = sessions.get(label)
        if cur is None and heavy:
            cur = sessions[label] = {"since": t, "busy": t, "max_util": 0, "max_vram": 0, "ai": s["ai"]}
        if cur is not None and (heavy or holding):
            cur.update(last=t, util=s["u"], vram=s["m"], max_util=max(cur["max_util"], s["u"]),
                       max_vram=max(cur["max_vram"], s["m"]))
            cur.pop("gone", None)
            if s["u"] >= 5 or s.get("there"):
                cur["busy"] = t
    for label, cur in sessions.items():
        if cur["last"] != t:  # not seen on this look: it has let go of the GPU
            cur.update(util=0, vram=0, gone=True)
    for label in [k for k, v in sessions.items() if t - v["last"] > DIRECT_END]:
        close_direct(sessions, label)


def close_direct(sessions, label):
    s = sessions.pop(label)
    if s["last"] - s["since"] >= 20:  # seen on two looks or more; once is a blip, not a session
        # The PC is looked at every DETAIL_BUSY_SECS, so the program started a little before it was first seen
        # and ended a little after it was last seen: count one gap between looks on top.
        pc5090.record("direct", source=label, start=s["since"], secs=round(s["last"] - s["since"]) + DETAIL_BUSY_SECS,
                      max_util=round(s["max_util"]), vram_mb=round(s["max_vram"]), ai=bool(s.get("ai")))


def step_aside(st):
    """While a program at the PC (a game, a video or image tool) is using the GPU, keep projects off it; let them
    carry on when it has finished, or when it has only been holding memory for IDLE_RELEASE seconds. Runs on every
    pass, also while the PC is asleep, so that projects are never left waiting for a program that has gone."""
    t = now()
    apps = {k: v for k, v in st.get("direct", {}).items() if not v.get("ai")}
    using = {k: v for k, v in apps.items() if t - v["busy"] <= IDLE_RELEASE}
    ctl = pc5090.read_control()
    hold = ctl.get("hold")
    if not using and ctl.get("skip_auto"):
        pc5090._write_hold(hold)  # nothing is using it any more: forget that the user overrode us
    if hold and hold.get("kind") == "auto":
        if not using:
            pc5090.log("monitor: the PC's GPU is free again, " + pc5090.resume_tasks(auto=True))
        elif t - hold["since"] > 3 * 3600 and t - st.get("last_idle_nag", 0) > 6 * 3600 and 9 <= datetime.now().hour < 22:
            st["last_idle_nag"] = t
            pc5090.notify("5090: projects are still waiting",
                          f"{' and '.join(using)} has been using the GPU at the PC for {fmt_dur(t - hold['since'])}. "
                          "To let projects carry on anyway, press Resume in the 5090 app.")
    elif not hold and not ctl.get("skip_auto") and pc5090.settings()["auto_yield"]:
        ready = [k for k, v in using.items() if v["last"] - v["since"] >= 20]  # seen working on two looks in a row
        if ready:
            why = f"{' and '.join(ready)} {'is' if len(ready) == 1 else 'are'} using the GPU at the PC"
            pc5090.log("monitor: " + pc5090.stop_tasks(None, why, kind="auto"))
            pc5090.notify("5090: projects stepped aside", f"{why}. They carry on by themselves when it stops.")


def apply_schedule(st):
    """Start a mode when its time window begins (modes.py). A window is started once: if the mode was ended by
    hand it is not started again for the same window, and a stop or reservation already in force is left alone
    (the mode then starts when that has ended, if its window is still running)."""
    win = modes.active_window(modes.load(), now())
    if not win:
        st.pop("mode_window", None)
        return
    _, mode, start, end = win
    inst = f"{mode['id']}@{int(start)}"
    if st.get("mode_window") == inst or pc5090.read_hold():
        return
    st["mode_window"] = inst
    pc5090.log(f"monitor: schedule: {mode['name']}: " + pc5090.stop_tasks(end, mode["name"], kind="reserve"))


def note_history(st):
    """One line per look, for the charts; once a day, drop what is older than HISTORY_DAYS."""
    t = now()
    with open(GPU_HISTORY, "a") as f:
        f.write(json.dumps([round(t), st.get("gpu_temp"), st.get("gpu_watts"), st.get("gpu_util"),
                            st.get("gpu_mem_used"), st.get("gpu_fan")]) + "\n")
    today = datetime.now().strftime("%Y-%m-%d")
    if st.get("history_pruned") != today:
        st["history_pruned"] = today
        cutoff = t - HISTORY_DAYS * 86400
        with open(GPU_HISTORY) as f:
            keep = [ln for ln in f if ln[:1] == "[" and float(ln[1:ln.index(",")]) >= cutoff]
        tmp = GPU_HISTORY + ".tmp"
        with open(tmp, "w") as f:
            f.writelines(keep)
        os.replace(tmp, GPU_HISTORY)


def gpu_details():
    out = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", pc5090.SSH_HOST,
         "nvidia-smi --query-gpu=temperature.gpu,power.draw,power.limit,utilization.gpu --format=csv,noheader,nounits"],
        capture_output=True, text=True, timeout=20).stdout.strip().splitlines()
    t, draw, limit, util = [x.strip() for x in out[-1].split(",")]
    return {"gpu_temp": int(float(t)), "gpu_watts": round(float(draw)), "power_limit": round(float(limit)),
            "gpu_util": int(float(util))}


def run():
    st = read_json(STATE_FILE, {})
    st.setdefault("state", "unknown")
    st.setdefault("since", now())
    last_detail = last_sync = last_cap_fix = last_full = 0
    last_render_key = None
    pc5090.log("monitor started")
    while True:
        try:
            ai = pc5090.is_up()
            awake = ai or port_open(22)
            prev = st.get("state")
            new_events = LOG.refresh()
            if awake:
                new_state = "awake"
                st["last_seen"] = now()
            else:
                # Commands the Mac sent since the PC was last seen awake tell us why it went quiet.
                # Without one, a sleeping PC and a switched-off PC look the same from the network
                # (it doesn't even answer ARP while asleep), so say "asleep (or off)" and let the
                # PC's own event log fill in the reason after it next wakes.
                cmds = LOG.recent(("sleep_request", "shutdown_request", "wake_request"), st.get("last_seen", 0) - 120)
                last_cmd = cmds[-1]["kind"] if cmds else None
                if last_cmd == "wake_request" and now() - cmds[-1]["ts"] < 150:
                    new_state = "waking"
                elif last_cmd == "shutdown_request":
                    new_state = "off"
                else:
                    new_state = "asleep"
                st["certain"] = new_state != "asleep" or last_cmd == "sleep_request"

            if new_state != prev:
                st["since"] = now()
                if prev == "awake" and new_state != "awake":
                    pc5090.record("seen_down")
                    for k in ("gpu_temp", "gpu_watts", "gpu_util", "gpu_mem_used", "gpu_fan", "loaded", "procs",
                              "gpu_tlimit", "gpu_events", "hot_looks", "zone_looks"):
                        st.pop(k, None)
                    for label in list(st.get("direct", {})):  # whatever was running at the PC ended with it
                        close_direct(st["direct"], label)
                if new_state == "awake" and prev not in (None, "awake"):
                    last_sync = 0  # pull fresh history right after it wakes
            st["state"] = new_state
            st["ai_ready"] = ai
            # A stop or reservation: when its time is up, let the paused programs carry on by themselves.
            hold = pc5090.read_hold()
            if hold and hold.get("until") and now() >= hold["until"]:
                pc5090.log("monitor: time is up, " + pc5090.resume_tasks(auto=True))
                hold = None
            st["stopped"] = bool(hold)
            for k in ("since", "until", "kind", "why"):
                st["stopped_" + k] = hold.get(k) if hold else None
            # Nobody should find the GPU idle a week later: one reminder a day while an open-ended stop is in force.
            if hold and not hold.get("until") and now() - hold["since"] > NAG_AFTER \
                    and now() - st.get("last_nag", 0) > 86400 and 9 <= datetime.now().hour < 22:
                st["last_nag"] = now()
                pc5090.notify("5090: AI work is still stopped",
                              f"It was stopped {fmt_dur(now() - hold['since'])} ago and projects are waiting. "
                              "Open the 5090 menu and press Resume AI Tasks to let them carry on.")

            every = DETAIL_BUSY_SECS if st.get("busy") or st.get("direct") else DETAIL_SECS
            if awake and now() - last_detail > every:
                try:
                    full = now() - last_full > FULL_SECS or not (st.get("card") or {}).get("name")
                    try:
                        live = pc_live(full)
                        last_full = now() if full else last_full
                    except Exception as e:  # the fuller look failed: at least read the GPU
                        pc5090.log(f"monitor: full look at the PC failed ({e}); reading the GPU only")
                        live = dict(gpu_details(), procs=[])
                    procs, ai_local = live.pop("procs"), live.pop("ai_local", [])
                    extra = live.pop("extra", {})
                    st.update(live)
                    grew = note_card(st, extra)
                    st["procs"] = sorted(({"name": proc_label(p), "kind": proc_kind(p), "util": max(p["u"], p.get("v", 0)),
                                           "vram": p["m"]} for p in procs), key=lambda p: -p["vram"])[:12]
                    st["loaded"] = [m["name"] for m in pc5090._http("/api/ps")["models"]] if ai else []
                    st["busy"] = st.get("gpu_util", 0) > 20 or st.get("gpu_watts", 0) > 150
                    track_direct(st, procs, ai_local)
                    note_history(st)
                    heat_guard(st, fresh=True)
                    watch_card(st, grew)
                    # The limit this tool keeps stays: if anything changed it (a driver update raises it, the PC's
                    # own start-up task may set another), put it back.
                    cap = pc5090.cap_watts()
                    if cap and st.get("power_limit") and abs(st["power_limit"] - cap) > 2 and now() - last_cap_fix > 120:
                        last_cap_fix = now()
                        pc5090.apply_cap(was=st["power_limit"])
                        st["power_limit"] = gpu_details()["power_limit"]
                    today = datetime.now().strftime("%Y-%m-%d")
                    temps = read_json(TEMPS_FILE, {})
                    if st.get("gpu_temp", 0) > temps.get(today, 0):
                        temps[today] = st["gpu_temp"]
                        write_json(TEMPS_FILE, dict(sorted(temps.items())[-90:]))
                except Exception as e:
                    pc5090.log(f"monitor: gpu check failed: {e}")
                last_detail = now()
            step_aside(st)
            heat_guard(st)
            apply_schedule(st)
            if awake and now() - last_sync > SYNC_SECS and now() - st["since"] > 15:
                sync_history()
                last_sync = now()

            st["updated"] = now()
            st["zones"] = gpudata.zones(card_limits(st))  # for the menu bar's small meters
            write_json(STATE_FILE, st)

            key = (datetime.now().date(), os.path.getmtime(TEMPS_FILE) if os.path.exists(TEMPS_FILE) else 0)
            if new_events or LOG.refresh() or key != last_render_key or new_state != prev:
                render()
                last_render_key = key
        except Exception as e:
            pc5090.log(f"monitor error: {e}")
        time.sleep(POLL_SECS)


if __name__ == "__main__":
    run()
