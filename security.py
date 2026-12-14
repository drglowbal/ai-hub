#!/usr/bin/env python3
"""Security check, and the guide for connecting a GPU machine.

Everything here only reads. It looks at this Mac (firewall, which doors of this tool are open and to whom)
and, over the existing SSH connection, at the GPU machine (does it still accept passwords, is its
firewall on, who may reach the SSH and AI ports). Where something is open wider than it needs to be, it
says so in plain words and gives the exact commands to close it. Those commands are never run from here:
changing a firewall is done by the person, on the machine itself, with administrator rights.

The connection guide works the same way: it fills this Mac's address and public key into the setup
commands for the other machine, and then checks from the Mac whether each step has worked.
"""
import base64
import json
import os
import re
import socket
import subprocess
import sys
import time

import pc5090

HERE = os.path.dirname(os.path.abspath(__file__))
FW = "/usr/libexec/ApplicationFirewall/socketfilterfw"
KNOWN_HOSTS = os.path.join(pc5090.STATE, "known_hosts")   # identities of machines connected through the guide
HOST_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,252}$")
USER_OK = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,31}$")
MAC_OK = re.compile(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$")
AI_PORT = 11434

# Runs on a Windows machine: firewall profiles, who may reach the SSH and AI ports, a few related settings.
PS_CHECK = r"""
$ProgressPreference='SilentlyContinue'
$ports='22','11434'
$rules=@()
foreach($f in (Get-NetFirewallPortFilter -Protocol TCP -ea 0 | ? { $_.LocalPort | ? { $ports -contains $_ } })){
  $r=$f | Get-NetFirewallRule -ea 0
  if($r -and $r.Enabled -eq 'True' -and $r.Direction -eq 'Inbound' -and $r.Action -eq 'Allow'){
    $a=$r | Get-NetFirewallAddressFilter
    $rules+=[pscustomobject]@{name=[string]$r.DisplayName; id=[string]$r.Name; port=($f.LocalPort -join ','); remote=@($a.RemoteAddress); program=''}
  }
}
foreach($f in (Get-NetFirewallApplicationFilter -ea 0 | ? { $_.Program -match '(?i)ollama|sshd' })){
  $r=$f | Get-NetFirewallRule -ea 0
  if($r -and $r.Enabled -eq 'True' -and $r.Direction -eq 'Inbound' -and $r.Action -eq 'Allow'){
    $a=$r | Get-NetFirewallAddressFilter; $p=$r | Get-NetFirewallPortFilter
    $rules+=[pscustomobject]@{name=[string]$r.DisplayName; id=[string]$r.Name; port=($p.LocalPort -join ','); remote=@($a.RemoteAddress); program=(Split-Path $f.Program -Leaf)}
  }
}
$prof=@(Get-NetFirewallProfile -ea 0 | % { [pscustomobject]@{name=[string]$_.Name; on=($_.Enabled -eq 'True' -or $_.Enabled -eq 1)} })
$rdp=(Get-ItemProperty 'HKLM:\System\CurrentControlSet\Control\Terminal Server' -ea 0).fDenyTSConnections
$def=$null; try { $def=(Get-MpComputerStatus -ea Stop).RealTimeProtectionEnabled } catch {}
$gpu=(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>$null | select -First 1)
ConvertTo-Json -Compress -Depth 5 -InputObject @{os='windows'; rules=$rules; profiles=$prof; rdp_off=($rdp -eq 1); defender=$def; gpu=[string]$gpu}
"""

# Runs on a Linux machine (plain sh): the same questions, as far as an ordinary user may read them.
SH_CHECK = r"""
gpu=$(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>/dev/null | head -1)
ufw=$( (ufw status 2>/dev/null || sudo -n ufw status 2>/dev/null) | head -40 | tr '\n' '|')
pw=$( (sshd -T 2>/dev/null || sudo -n sshd -T 2>/dev/null) | grep -i '^passwordauthentication' | head -1)
printf 'gpu=%s\nufw=%s\npw=%s\n' "$gpu" "$ufw" "$pw"
"""


def item(level, title, text, fix=None, where="mac"):
    """level: good, warning, critical, or note (worth knowing, nothing to do)."""
    return {"level": level, "title": title, "text": text, "fix": fix, "where": where}


def my_address(toward):
    """This Mac's address on the network that leads to the other machine."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((toward, 9))
            return s.getsockname()[0]
    except OSError:
        return None


def _run(cmd, timeout=15):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 255, "", str(e)


def _ssh(target, command, timeout=40, extra=()):
    return _run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", *extra, target, command], timeout=timeout)


def listeners(port):
    """The local addresses something on this Mac listens on for `port` ('127.0.0.1', '*', ...)."""
    code, out, _ = _run(["/usr/sbin/lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN"], timeout=8)
    found = set()
    for line in out.splitlines()[1:]:
        m = re.search(r"\s(\S+):%d \(LISTEN\)" % port, line)
        if m:
            found.add(m.group(1))
    return sorted(found)


# ---------- this Mac ----------

def check_mac(config=None):
    config = config or pc5090.CONFIG
    out = []
    code, text, _ = _run([FW, "--getglobalstate"])
    if code != 0 or not text.strip():
        out.append(item("note", "Mac firewall", "Could not be read on this macOS version. Look in System Settings, Network, Firewall."))
    elif re.search(r"enabled|State = [12]", text):
        _, stealth, _ = _run([FW, "--getstealthmode"])
        hidden = bool(re.search(r"stealth mode (is )?(on|enabled)", stealth, re.I))
        out.append(item("good", "Mac firewall is on", "Stealth mode is on too: this Mac does not answer strangers on the network."
                        if hidden else "Stealth mode is off. Turning it on makes this Mac ignore probes from other devices.",
                        None if hidden else fix_mac_stealth()))
    else:
        out.append(item("warning", "Mac firewall is off", "Other devices on your network can reach any service this Mac offers.", fix_mac_firewall()))
    for port, name in ((11435, "priority controller"), (int(config.get("app_port", 5090)), "control app")):
        where = listeners(port)
        if not where:
            out.append(item("note", f"The {name} is not running", f"Nothing listens on port {port}."))
        elif all(a in ("127.0.0.1", "[::1]", "localhost") for a in where):
            out.append(item("good", f"The {name} answers this Mac only", f"Port {port} is not reachable from other devices."))
        else:
            out.append(item("critical", f"The {name} is open to the network", f"Port {port} listens on {', '.join(where)}. It should listen on 127.0.0.1 only."))
    web = int(config.get("webui_port", 8080))
    where = listeners(web)
    if where and not all(a in ("127.0.0.1", "[::1]") for a in where):
        out.append(item("note", f"{config.get('webui_name', 'The chat page')} can be opened from your home network",
                        f"Port {web} answers other devices, which is what lets phones and tablets at home use it. It has its own sign-in."))
    try:
        with socket.create_connection(("127.0.0.1", 22), timeout=0.6):
            out.append(item("note", "Remote Login is on on this Mac", "Other devices may try to sign in to this Mac over SSH. "
                            "If you do not use that, turn it off in System Settings, General, Sharing."))
    except OSError:
        out.append(item("good", "Nobody can sign in to this Mac over the network", "Remote Login (SSH) is off."))
    return out


def fix_mac_firewall():
    return {"title": "Turn the Mac's firewall on", "where": "In Terminal on this Mac (it asks for your Mac password)",
            "script": f"sudo {FW} --setglobalstate on\nsudo {FW} --setstealthmode on"}


def fix_mac_stealth():
    return {"title": "Turn stealth mode on", "where": "In Terminal on this Mac (it asks for your Mac password)",
            "script": f"sudo {FW} --setstealthmode on"}


# ---------- the GPU machine ----------

def password_offered(target, extra=()):
    """Ask the machine which sign-in methods it accepts, without signing in. True if a password would do."""
    _, _, err = _ssh(target, "exit", timeout=20, extra=("-o", "PubkeyAuthentication=no",
                                                        "-o", "PreferredAuthentications=password,keyboard-interactive", *extra))
    m = re.search(r"Permission denied \(([^)]*)\)", err)
    if not m:
        return None
    return bool({"password", "keyboard-interactive"} & {x.strip() for x in m.group(1).split(",")})


def narrow(remote, mine):
    """Is an allow rule limited to this Mac (and nothing wider)?"""
    remote = [str(r) for r in (remote or [])]
    return bool(remote) and all(r == mine or r in ("127.0.0.1", "LocalSubnet-none") for r in remote)


def check_device(target=None, os_name=None, mine=None, extra=()):
    """`target` is what ssh is given (a Host name from ~/.ssh/config, or user@address)."""
    target = target or pc5090.SSH_HOST
    os_name = (os_name or pc5090.CONFIG.get("os") or "windows").lower()
    mine = mine or my_address(pc5090.PC_IP)
    out = []
    code, text, err = _ssh(target, "echo connected", timeout=20, extra=extra)
    if code != 0 or "connected" not in text:
        why = "it is asleep or off" if re.search(r"timed out|No route|refused|unreachable", err, re.I) else \
            "this Mac's key was not accepted" if "Permission denied" in err else (err.strip().splitlines() or ["no answer"])[-1][:120]
        return [item("note", "The GPU machine was not checked", f"It did not answer over SSH: {why}. Wake it and check again.", where="pc")]
    out.append(item("good", "Signed in with this Mac's key", "No password was sent or stored.", where="pc"))
    pw = password_offered(target, extra)
    if pw is None:
        out.append(item("note", "Password sign-in", "Could not tell whether the machine still accepts passwords over SSH.", where="pc"))
    elif pw:
        out.append(item("warning", "The machine still accepts passwords over SSH", "Anyone on the network can try to guess the password. "
                        "A key is enough; turn passwords off.", fix_passwords(os_name), "pc"))
    else:
        out.append(item("good", "Passwords are refused over SSH", "Only a trusted key gets in.", where="pc"))
    if os_name == "linux":
        return out + _linux(target, mine, extra)
    enc = base64.b64encode(PS_CHECK.encode("utf-16-le")).decode()
    code, text, err = _ssh(target, f"powershell -NoProfile -EncodedCommand {enc}", timeout=90, extra=extra)
    try:
        d = json.loads(text[text.index("{"):])
    except ValueError:
        return out + [item("note", "The machine's firewall was not read", "Its answer was not understood. This needs an administrator account on the machine.", where="pc")]
    off = [p["name"] for p in d.get("profiles") or [] if not p.get("on")]
    if not d.get("profiles"):
        out.append(item("note", "Windows firewall", "Its state could not be read.", where="pc"))
    elif off:
        out.append(item("critical", "Windows firewall is off", f"Off for: {', '.join(off)} networks. Every program on the PC is reachable from the network.",
                        {"title": "Turn the Windows firewall on", "where": "On the PC, in PowerShell as Administrator",
                         "script": "Set-NetFirewallProfile -Profile Domain,Private,Public -Enabled True"}, "pc"))
    else:
        out.append(item("good", "Windows firewall is on", "For home, work and public networks.", where="pc"))
    for port, what in (("22", "SSH"), (str(AI_PORT), "the AI service")):
        rules = [r for r in d.get("rules") or [] if port in str(r.get("port", "")).split(",")]
        wide = [r for r in rules if not narrow(r.get("remote"), mine)]
        if not rules:
            out.append(item("note", f"No rule lets {what} in", f"Port {port} is closed to the network." if port != "22" else
                            "And yet this Mac is connected: another rule must allow it.", where="pc"))
        elif wide:
            who = sorted({x for r in wide for x in (r.get("remote") or ["Any"])})
            out.append(item("warning", f"{cap1(what)} is open wider than this Mac", f"Port {port} also accepts: {', '.join(who)[:120]}. "
                            f"Only this Mac ({mine}) needs it.", fix_scope(wide, mine), "pc"))
        else:
            out.append(item("good", f"{cap1(what)} answers this Mac only", f"Port {port} accepts {mine} and nobody else.", where="pc"))
    anyport = [r for r in d.get("rules") or [] if r.get("program") and str(r.get("port", "")).lower() in ("any", "") and not narrow(r.get("remote"), mine)]
    if anyport:
        out.append(item("warning", "A program rule lets everyone in", f"{', '.join(sorted({r['program'] for r in anyport}))} may be reached on any port from: "
                        f"{', '.join(sorted({x for r in anyport for x in (r.get('remote') or ['Any'])}))[:100]}.", fix_scope(anyport, mine), "pc"))
    if d.get("rdp_off") is False:
        out.append(item("note", "Remote Desktop is on", "Fine if you use it. If not, turn it off in Windows Settings, System, Remote Desktop.", where="pc"))
    if d.get("defender") is False:
        out.append(item("warning", "Windows virus protection is off", "Real-time protection is switched off in Windows Security.", where="pc"))
    elif d.get("defender"):
        out.append(item("good", "Windows virus protection is on", "Real-time protection is running.", where="pc"))
    if d.get("gpu"):
        out.append(item("good", "Graphics card found", str(d["gpu"])[:80], where="pc"))
    return out


def _linux(target, mine, extra=()):
    out = []
    code, text, _ = _ssh(target, SH_CHECK, timeout=40, extra=extra)
    got = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    ufw = got.get("ufw", "")
    if "Status: active" in ufw:
        rules = [x.strip() for x in ufw.split("|") if re.match(r"\s*(22|%d)\b" % AI_PORT, x)]
        wide = [x for x in rules if "Anywhere" in x]
        if wide:
            out.append(item("warning", "A port is open to every device", "; ".join(wide)[:160] + f". Only this Mac ({mine}) needs it.",
                            {"title": "Let only this Mac in", "where": "On the machine, in a terminal",
                             "script": "\n".join([f"sudo ufw allow from {mine} to any port 22 proto tcp", f"sudo ufw allow from {mine} to any port {AI_PORT} proto tcp",
                                                  "sudo ufw delete allow 22/tcp", f"sudo ufw delete allow {AI_PORT}/tcp", "sudo ufw status"])}, "pc"))
        else:
            out.append(item("good", "The machine's firewall is on", "ufw is active and no rule for SSH or the AI service is open to everyone.", where="pc"))
    elif "inactive" in ufw:
        out.append(item("warning", "The machine's firewall is off", "ufw is installed but not active.",
                        {"title": "Turn the firewall on, for this Mac only", "where": "On the machine, in a terminal",
                         "script": "\n".join([f"sudo ufw allow from {mine} to any port 22 proto tcp", f"sudo ufw allow from {mine} to any port {AI_PORT} proto tcp",
                                              "sudo ufw default deny incoming", "sudo ufw enable"])}, "pc"))
    else:
        out.append(item("note", "The machine's firewall was not read", "Reading it needs administrator rights there. On the machine, run: sudo ufw status", where="pc"))
    if got.get("gpu"):
        out.append(item("good", "Graphics card found", got["gpu"][:80], where="pc"))
    else:
        out.append(item("warning", "No NVIDIA card answered", "nvidia-smi was not found or reported nothing. Install the NVIDIA driver.", where="pc"))
    return out


def fix_passwords(os_name):
    if os_name == "linux":
        return {"title": "Turn password sign-in off", "where": "On the machine, in a terminal",
                "script": "echo 'PasswordAuthentication no\nKbdInteractiveAuthentication no' | sudo tee /etc/ssh/sshd_config.d/10-keys-only.conf\n"
                          "sudo systemctl restart ssh || sudo systemctl restart sshd"}
    return {"title": "Turn password sign-in off", "where": "On the PC, in PowerShell as Administrator",
            "script": "$cfg='C:\\ProgramData\\ssh\\sshd_config'\n"
                      "$c=(Get-Content $cfg) -replace '^#?\\s*PasswordAuthentication\\s+\\w+','PasswordAuthentication no' | ? { $_ -notmatch '^\\s*#?\\s*KbdInteractiveAuthentication' }\n"
                      "Set-Content $cfg (@('KbdInteractiveAuthentication no') + $c) -Encoding ascii\nRestart-Service sshd"}


def fix_scope(rules, mine):
    ids = sorted({r.get("id") for r in rules if r.get("id") and re.fullmatch(r"[\w .{}()+-]{1,120}", r["id"])})
    lines = [f"Set-NetFirewallRule -Name '{i}' -RemoteAddress {mine}" for i in ids] or \
        ["# Open Windows Defender Firewall with Advanced Security, Inbound Rules,", f"# and set Scope, Remote IP address to {mine} for the rules named above."]
    return {"title": "Let only this Mac in", "where": "On the PC, in PowerShell as Administrator", "script": "\n".join(lines)}


def cap1(s):
    return s[:1].upper() + s[1:]


def run_check():
    t = time.time()
    mac = check_mac()
    dev = check_device() if pc5090.is_up() or _port_open(pc5090.PC_IP, 22) else \
        [item("note", "The GPU machine is asleep or off", "Its side is checked when it is awake. Wake it and check again.", where="pc")]
    items = mac + dev
    worst = "critical" if any(i["level"] == "critical" for i in items) else "warning" if any(i["level"] == "warning" for i in items) else "good"
    return {"at": t, "took": round(time.time() - t, 1), "level": worst, "items": items, "mac_address": my_address(pc5090.PC_IP)}


def _port_open(host, port, timeout=1.5):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


# ---------- connecting a machine ----------

def public_keys():
    """This Mac's public SSH keys (the .pub halves only): [{"file", "kind", "key"}]."""
    out = []
    folder = os.path.expanduser("~/.ssh")
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return out
    for n in names:
        if n.endswith(".pub"):
            try:
                with open(os.path.join(folder, n)) as f:
                    key = f.read().strip()
            except OSError:
                continue
            if re.fullmatch(r"(ssh-ed25519|ssh-rsa|ecdsa-sha2-\S+|sk-\S+) [A-Za-z0-9+/=]+( [\w@.+-]{1,80})?", key):
                out.append({"file": n[:-4], "kind": key.split()[0], "key": key})
    return out


def chosen_key():
    """The key this tool offers to a machine: its own (gpu_machine) if there is one, else the first ed25519 key."""
    keys = public_keys()
    return next((k for k in keys if k["file"] == "gpu_machine"), None) or \
        next((k for k in keys if k["kind"] == "ssh-ed25519"), keys[0] if keys else None)


def make_key(folder=None, name="gpu_machine"):
    """Create a key pair for this tool on this Mac, if there is none under that name yet. The private half
    never leaves the Mac; only the .pub half is shown, to be trusted by the other machine."""
    folder = folder or os.path.expanduser("~/.ssh")
    path = os.path.join(folder, name)
    if os.path.exists(path) or os.path.exists(path + ".pub"):
        return False, "There is already a key with that name. It is used as it is."
    os.makedirs(folder, mode=0o700, exist_ok=True)
    code, _, err = _run(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "gpu-machine", "-f", path], timeout=20)
    return code == 0, "Key created." if code == 0 else (err.strip().splitlines() or ["ssh-keygen failed"])[-1][:120]


def guide(os_name="windows", host="", user=""):
    """What the page needs to walk through connecting a machine: this Mac's address and keys, and the commands
    for the other machine with those filled in. Nothing is changed by asking."""
    os_name = "linux" if os_name == "linux" else "windows"
    host = host if HOST_OK.match(host or "") else ""
    user = user if USER_OK.match(user or "") else ""
    mine = my_address(host or pc5090.PC_IP) or "THIS-MACS-ADDRESS"
    keys = public_keys()
    key = chosen_key()
    pub = key["key"] if key else "PASTE-THE-PUBLIC-KEY-HERE"
    keyfile = f"~/.ssh/{key['file']}" if key else "~/.ssh/gpu_machine"
    cap = int(pc5090.CONFIG.get("cap_watts", 0) or 0)
    if os_name == "windows":
        device = [{"title": "One command does the whole PC side",
                   "script": f'.\\setup.ps1 -MacIP {mine} -PublicKey "{pub}"' + (f" -CapWatts {cap}" if cap else ""),
                   "does": "Installs Windows' own SSH server and trusts only this Mac's key, from this Mac's address. Turns password sign-in off. "
                           "Installs the AI service (Ollama) with a firewall rule that lets only this Mac reach it. Turns on wake-on-LAN and sleep after "
                           "30 idle minutes" + (f", and keeps the graphics card at {cap} W." if cap else ".")}]
        where = "On the PC: copy this tool's windows folder to it, open PowerShell as Administrator in that folder, and run this."
    else:
        device = [{"title": "Let this Mac in, and nobody else", "script": f'sudo sh linux/setup-gpu-box.sh {mine} "{pub}"',
                   "does": "Installs the SSH server if needed, trusts this Mac's key, turns password sign-in off, and sets the firewall (ufw) to let only this Mac reach SSH and the AI service."}]
        where = "On the machine: open a terminal in the tool's folder and run this."
    alias = "gpu-pc"
    target = f"{user}@{host}" if user and host else ""
    return {"os": os_name, "mac_address": mine, "keys": [{"file": k["file"], "kind": k["kind"]} for k in keys], "key_file": keyfile,
            "has_own_key": any(k["file"] == "gpu_machine" for k in keys),
            "device_where": where, "device": device,
            "ssh_config": f"Host {alias}\n  HostName {host or 'ITS-ADDRESS'}\n  User {user or 'ITS-USER-NAME'}\n  IdentityFile {keyfile}\n  IdentitiesOnly yes\n  ConnectTimeout 8",
            "config_json": json.dumps({"pc_ip": host or "ITS-ADDRESS", "pc_mac": "ITS-NETWORK-CARD-ADDRESS", "ssh_host": alias,
                                       **({"os": "linux"} if os_name == "linux" else {})}, indent=2),
            "target": target, "current": pc5090.SSH_HOST}


def test_connection(host, user, os_name="windows"):
    """The checks for a machine that is being connected: reachable, key accepted, passwords refused, firewall, GPU.
    The machine's identity is remembered in this tool's own file (state/known_hosts), not in your SSH settings."""
    if not HOST_OK.match(host or "") or not USER_OK.match(user or ""):
        return {"ok": False, "items": [item("warning", "Address or user name not understood", "Use the machine's address (like 192.168.1.50) and its user name, without spaces.")]}
    os_name = "linux" if os_name == "linux" else "windows"
    out = []
    if not _port_open(host, 22, timeout=3):
        return {"ok": False, "items": [item("warning", "The machine does not answer on the SSH port", f"Nothing answered at {host} port 22. "
                                            "Is it awake, on the same network, and has the first setup step been run on it?", where="pc")]}
    key = chosen_key()
    if not key:
        return {"ok": False, "items": [item("warning", "This Mac has no key yet", "Create the key first (step 1).")]}
    os.makedirs(pc5090.STATE, exist_ok=True)
    extra = ("-o", f"UserKnownHostsFile={KNOWN_HOSTS}", "-o", "StrictHostKeyChecking=accept-new",
             "-o", f"IdentityFile={os.path.expanduser('~/.ssh/' + key['file'])}", "-o", "IdentitiesOnly=yes")
    out += check_device(f"{user}@{host}", os_name, my_address(host), extra)
    code, mac_text, _ = _run(["/usr/sbin/arp", "-n", host], timeout=5)
    m = re.search(r"\bat ([0-9a-f]{1,2}(?::[0-9a-f]{1,2}){5})\b", mac_text, re.I)
    mac = ":".join(p.zfill(2) for p in m.group(1).split(":")).upper() if m else None
    if mac:
        out.append(item("good", "Network card address for waking it", f"{mac}  (this goes in config.json as pc_mac)", where="pc"))
    if _port_open(host, AI_PORT, timeout=2):
        out.append(item("good", "The AI service answers this Mac", f"Port {AI_PORT} is reachable.", where="pc"))
    else:
        out.append(item("note", "The AI service does not answer yet", f"Port {AI_PORT} is closed or Ollama is not installed. Run the AI service step on the machine.", where="pc"))
    ok = any(i["title"].startswith("Signed in") for i in out) and not any(i["level"] in ("warning", "critical") for i in out)
    return {"ok": ok, "items": out, "mac": mac, "host": host, "user": user, "os": os_name}


def save_device(host, user, os_name, mac, config_path=None, ssh_config=None):
    """Make the machine that was just tested the one this tool controls: a Host entry in ~/.ssh/config (added
    only if it is not there; nothing else in that file is touched) and its address in config.json (the old
    file is kept next to it as config.json.bak-...). Returns (ok, message)."""
    mac = str(mac or "").upper()
    if not HOST_OK.match(host or "") or not USER_OK.match(user or "") or not MAC_OK.match(mac):
        return False, "The address, user name or network card address is missing. Test the connection first."
    if os_name == "linux":
        return False, ("A Linux machine can be connected and checked from here. Controlling it from this app "
                       "(wake, sleep, live readings) is not ready yet.")
    key = chosen_key()
    if not key:
        return False, "This Mac has no key yet."
    alias = "gpu-" + re.sub(r"[^a-z0-9]+", "-", host.lower()).strip("-")
    ssh_config = ssh_config or os.path.expanduser("~/.ssh/config")
    try:
        with open(ssh_config) as f:
            text = f.read()
    except OSError:
        text = ""
    if not re.search(r"(?mi)^[ \t]*Host[ \t]+(?:.*[ \t])?%s(?:[ \t]|$)" % re.escape(alias), text):
        block = (f"\n# Added by the GPU control app\nHost {alias}\n  HostName {host}\n  User {user}\n"
                 f"  IdentityFile ~/.ssh/{key['file']}\n  IdentitiesOnly yes\n  ConnectTimeout 8\n"
                 f'  UserKnownHostsFile ~/.ssh/known_hosts "{KNOWN_HOSTS}"\n')
        os.makedirs(os.path.dirname(ssh_config), mode=0o700, exist_ok=True)
        with open(ssh_config, "a") as f:
            f.write(("" if not text or text.endswith("\n") else "\n") + block)
        os.chmod(ssh_config, 0o600)
    config_path = config_path or os.path.join(HERE, "config.json")
    try:
        with open(config_path) as f:
            old = f.read()
        config = json.loads(old)
        with open(f"{config_path}.bak-{time.strftime('%Y%m%d-%H%M%S')}", "w") as f:
            f.write(old)
    except (OSError, ValueError):
        with open(os.path.join(HERE, "config.example.json")) as f:
            config = json.load(f)
    config.update(pc_ip=host, pc_mac=mac, ssh_host=alias)
    config.pop("broadcast", None)
    if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", host):
        config["broadcast"] = host.rsplit(".", 1)[0] + ".255"
    tmp = config_path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, config_path)
    return True, f"Saved: this tool now controls {host} (as {alias}). Run ./install.sh once more so every part uses it."


if __name__ == "__main__":   # python3 security.py: the same check as in the control app, as plain text. It only reads.
    result = run_check()
    marks = {"good": "ok   ", "note": "note ", "warning": "WARN ", "critical": "OPEN "}
    for it in result["items"]:
        print(f"{marks.get(it['level'], '     ')}{'Mac' if it['where'] == 'mac' else 'GPU machine'}: {it['title']}. {it['text']}")
        if it.get("fix"):
            print("       How to close it (" + it["fix"].get("where", "") + "):")
            for line in str(it["fix"].get("script", "")).splitlines():
                print("         " + line)
    print({"good": "Nothing is open that should not be.", "warning": "Something is worth a look.", "critical": "Something is open that should be closed."}[result["level"]])
    sys.exit(0 if result["level"] == "good" else 1)
