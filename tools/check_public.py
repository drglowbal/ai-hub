#!/usr/bin/env python3
"""Privacy check: is anything personal about to go public?

Looks at every file git would publish (tracked files, and new files that are not ignored) for
  - what is personal on THIS machine: the values in config.json and clients.json, this Mac's user name,
    computer name, addresses and home folder, your git name and e-mail, the hosts and user names in
    ~/.ssh/config, and any word you list in private_words.txt (one per line; the file is git-ignored)
  - what should never be published by anyone: private keys, tokens, real network card addresses,
    private network addresses other than the documented examples, e-mail addresses, home folder paths

    python3 tools/check_public.py              check the files as they are now
    python3 tools/check_public.py --staged     only what is staged for the next commit
    python3 tools/check_public.py --history    also every old commit (do this before the first push)
    python3 tools/check_public.py --install-hook   run the check by itself before every commit and push

Exit code 0 means nothing was found. It reads only; it never changes a file. It cannot know everything
that is private to you: put names of people, clients, projects and places in private_words.txt.
"""
import getpass
import json
import os
import re
import socket
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORDS_FILE = os.path.join(ROOT, "private_words.txt")
# Addresses that are examples in the documentation and the tests, and so are fine to publish.
EXAMPLE_IPS = {"192.168.1.20", "192.168.1.50", "192.168.1.255", "192.168.1.0", "10.0.0.9", "10.0.0.255"}
EXAMPLE_MACS = {"AA:BB:CC:DD:EE:FF", "AA:AA:AA:AA:AA:AA", "0C:9D:92:11:22:33", "0C:9D:92:00:00:01"}
GENERIC = {"localhost", "gpu-pc", "pc5090", "windows", "linux", "true", "false", "none", "null", "open webui", "ollama", "python", "python3",
           "admin", "user", "root", "me", "normal", "live", "your-name"}
SKIP_EXT = {".png", ".jpg", ".jpeg", ".gif", ".icns", ".ico", ".pdf", ".zip", ".woff", ".woff2"}

PATTERNS = [
    ("a private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("an access token", re.compile(r"\b(sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|xox[abp]-[A-Za-z0-9-]{20,}|AKIA[0-9A-Z]{16})\b")),
    ("a public SSH key (it names one computer)", re.compile(r"\bssh-(?:ed25519|rsa) AAAA[0-9A-Za-z+/]{60,}")),
    ("a home folder path", re.compile(r"(?:/Users/|/home/|[A-Za-z]:\\\\?Users\\\\?)(?!you\b|me\b|name\b|USER\b|Shared\b|Public\b|your-name\b)[A-Za-z][\w.-]{1,30}")),
    ("an e-mail address", re.compile(r"\b[A-Za-z0-9][\w.+-]*@(?!example\.|users\.noreply\.|anthropic\.com)[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}\b")),
]
IP = re.compile(r"(?<![\d.])(?:10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3}(?![\d.])")
MAC = re.compile(r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:])")


def sh(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30, cwd=ROOT).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def flatten(x):
    if isinstance(x, dict):
        for k, v in x.items():
            yield from flatten(k)
            yield from flatten(v)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from flatten(v)
    elif isinstance(x, str):
        yield x


def personal_words(root=ROOT, home=None):
    """{word: where it comes from}: everything on this machine that would say whose setup this is."""
    home = home or os.path.expanduser("~")
    words = {}

    def add(word, why):
        w = str(word or "").strip()
        if len(w) >= 4 and w.lower() not in GENERIC and not re.fullmatch(r"\d+(\.\d+)?", w) and w not in EXAMPLE_IPS and w.upper() not in EXAMPLE_MACS:
            words.setdefault(w, why)
    def from_path(text, why):
        """In a path, what is personal is the folder right under the home folder (usually a project's name)."""
        m = re.match(r"(?:~|/Users/[^/]+|/home/[^/]+|[A-Za-z]:\\Users\\[^\\]+)[/\\]([^/\\]+)", text)
        if m:
            add(m.group(1), why)

    def load(name):
        try:
            with open(os.path.join(root, name)) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}
    config, example = load("config.json"), load("config.example.json")
    for key in ("pc_ip", "pc_mac", "broadcast", "ssh_host", "webui_name"):   # the values that say whose network this is
        if config.get(key) and config.get(key) != example.get(key):
            add(config[key], "config.json")
    for text in flatten(config):
        from_path(text, "config.json")
    clients = load("clients.json")
    clients = clients.get("clients", clients) if isinstance(clients, dict) else {}
    for name, entry in clients.items():        # the names you gave your programs, and the folders they run from
        if "/" not in name:
            add(name, "clients.json")
        for text in flatten(entry):
            from_path(text, "clients.json")
    user = getpass.getuser()
    add(user, "this Mac's user name")
    add(home, "your home folder")
    host = socket.gethostname().split(".")[0]
    add(host, "this computer's name")
    add(sh("id", "-F").strip(), "your full name")
    for part in sh("id", "-F").split():
        add(part, "your name")
    # Not looked for: your git name and e-mail. Every commit carries them in public; choose them on purpose
    # (git config user.name / user.email; GitHub offers a "noreply" address that hides your own).
    add(sh("scutil", "--get", "ComputerName").strip(), "this computer's name")
    try:
        with open(os.path.join(home, ".ssh", "config")) as f:
            for line in f:
                m = re.match(r"\s*(HostName|User|Host)\s+(\S+)", line, re.I)
                if m and m.group(2) != "*":
                    add(m.group(2), "~/.ssh/config")
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            add(s.getsockname()[0], "this Mac's address")
    except OSError:
        pass
    try:
        with open(os.path.join(root, "private_words.txt")) as f:
            for line in f:
                if line.strip() and not line.startswith("#"):
                    w = line.strip()
                    if len(w) >= 3:
                        words[w] = "private_words.txt"
    except OSError:
        pass
    return words


def word_pattern(words):
    if not words:
        return None
    parts = []
    for w in sorted(words, key=len, reverse=True):
        e = re.escape(w)
        parts.append((r"(?<![A-Za-z0-9])" if w[0].isalnum() else "") + e + (r"(?![A-Za-z0-9])" if w[-1].isalnum() else ""))
    return re.compile("|".join(parts), re.I)


def scan_text(text, words, pattern=None):
    """[(line number, what, the text found)] for one file's text."""
    pattern = pattern or word_pattern(words)
    lower = {w.lower(): why for w, why in words.items()}
    found = []
    for n, line in enumerate(text.splitlines(), 1):
        if "check-public: ok" in line:      # a line you have looked at and decided is fine
            continue
        if pattern:
            for m in pattern.finditer(line):
                found.append((n, f"personal ({lower.get(m.group(0).lower(), 'your list')})", m.group(0)))
        for what, rx in PATTERNS:
            for m in rx.finditer(line):
                found.append((n, what, m.group(0)[:60]))
        for m in IP.finditer(line):
            if m.group(0) not in EXAMPLE_IPS:
                found.append((n, "a private network address", m.group(0)))
        for m in MAC.finditer(line):
            if m.group(0).upper().replace("-", ":") not in EXAMPLE_MACS:
                found.append((n, "a network card address", m.group(0)))
    return found


def files(staged=False):
    out = sh("git", "diff", "--cached", "--name-only", "--diff-filter=ACMR") if staged else sh("git", "ls-files", "--cached", "--others", "--exclude-standard")
    return [f for f in out.splitlines() if f and os.path.splitext(f)[1].lower() not in SKIP_EXT]


def install_hook():
    hooks = os.path.join(ROOT, ".git", "hooks")
    if not os.path.isdir(os.path.join(ROOT, ".git")):
        sys.exit("This folder is not a git repository yet.")
    os.makedirs(hooks, exist_ok=True)
    for name, flag in (("pre-commit", "--staged"), ("pre-push", "")):
        path = os.path.join(hooks, name)
        if os.path.exists(path) and "check_public.py" not in open(path).read():
            print(f"{name}: there is already a hook of your own; add this line to it yourself:\n  python3 tools/check_public.py {flag}")
            continue
        with open(path, "w") as f:
            f.write(f"#!/bin/sh\n# Stops a commit or push that would publish something personal. See tools/check_public.py.\n"
                    f'exec python3 "$(git rev-parse --show-toplevel)/tools/check_public.py" {flag}\n')
        os.chmod(path, 0o755)
        print(f"{name}: installed")


def main(argv):
    if "--install-hook" in argv:
        return install_hook()
    words = personal_words()
    pattern = word_pattern(words)
    total = 0
    names = files("--staged" in argv)
    for name in names:
        try:
            with open(os.path.join(ROOT, name), errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        for n, what, hit in scan_text(text, words, pattern):
            total += 1
            print(f"{name}:{n}: {what}: {hit}")
        if os.path.basename(name) in ("config.json", "clients.json", "private_words.txt") or name.startswith(("state/", "logs/")):
            total += 1
            print(f"{name}: this file holds your own settings and must stay out of git (check .gitignore)")
    if "--history" in argv:
        log = sh("git", "log", "--all", "-p", "--no-color", "--format=commit %h %an <%ae>")
        commit = ""
        for line in log.splitlines():
            if line.startswith("commit "):
                commit = line.split()[1]
                for n, what, hit in scan_text(line[7:], words, pattern):
                    if what.startswith("personal"):   # the author's own e-mail is expected here; your private words are not
                        total += 1
                        print(f"old commit {commit}, author line: {what}: {hit}")
            elif line.startswith("+") and not line.startswith("+++"):
                for n, what, hit in scan_text(line[1:], words, pattern):
                    total += 1
                    print(f"old commit {commit}: {what}: {hit}")
    if total:
        print(f"\n{total} thing{'s' if total != 1 else ''} to look at. Nothing was changed. Fix them, or, for a line you have checked\n"
              "and want to keep, end the line with the words  check-public: ok")
        return 1
    print(f"Nothing personal found in {len(names)} files" + (" or in the old commits." if "--history" in argv else ".")
          + (f" ({len(words)} personal words from this machine were looked for.)" if words else ""))
    who = sh("git", "config", "user.name").strip(), sh("git", "config", "user.email").strip()
    if any(who):
        print(f"Commits from here are published under: {who[0]} <{who[1]}>")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
