#!/bin/zsh
# Mac-side installer: background services (wake proxy, monitor, control app, Open WebUI), the menu bar app
# and the 5090 Control app.
# Safe to run again; it replaces its own launchd agents. Undo with ./uninstall.sh
set -e
HUB="${0:A:h}"
LA="$HOME/Library/LaunchAgents"
GUI="gui/$(id -u)"
PY=/usr/bin/python3

[ -f "$HUB/config.json" ] || { echo "First copy config.example.json to config.json and fill in your PC's details."; exit 1; }
mkdir -p "$HUB/state" "$HUB/logs" "$LA"
SSH_HOST=$($PY -c "import json; print(json.load(open('$HUB/config.json')).get('ssh_host', 'pc5090'))")

# Write and (re)load one launchd agent. keepalive: "always" or "crash" (don't restart after a normal quit).
agent() {
  local label=$1 keepalive=$2; shift 2
  $PY - "$LA/$label.plist" "$label" "$keepalive" "$HUB/logs/$label.log" "$@" <<'EOF'
import plistlib, sys
path, label, keepalive, log, *args = sys.argv[1:]
plist = {"Label": label, "ProgramArguments": args, "RunAtLoad": True,
         "KeepAlive": True if keepalive == "always" else {"SuccessfulExit": False},
         "ThrottleInterval": 15, "StandardOutPath": log, "StandardErrorPath": log}
with open(path, "wb") as f:
    plistlib.dump(plist, f)
EOF
  launchctl bootout "$GUI/$label" 2>/dev/null || true
  for _ in {1..30}; do launchctl print "$GUI/$label" >/dev/null 2>&1 || break; sleep 1; done  # wait until fully stopped
  launchctl bootstrap "$GUI" "$LA/$label.plist"
  echo "  started $label"
}

echo "Checking SSH to the PC ($SSH_HOST)…"
if ssh -o BatchMode=yes -o ConnectTimeout=8 "$SSH_HOST" 'echo ok' >/dev/null 2>&1; then
  echo "  ok"
else
  echo "  ⚠️  can't reach it right now (asleep, or no 'Host $SSH_HOST' entry in ~/.ssh/config). Continuing."
fi

echo "Background services:"
agent com.aihub.ollama-proxy always $PY "$HUB/ollama_wake_proxy.py"
agent com.aihub.pc-monitor always $PY "$HUB/pc5090.py" monitor
agent com.aihub.control-app always $PY "$HUB/control_app.py"
if [ -x "$HOME/.local/bin/open-webui" ]; then
  agent com.aihub.open-webui always /bin/zsh "$HUB/run-open-webui.sh"
else
  echo "  skipped Open WebUI (not installed). To add it: brew install uv && uv tool install --python 3.11 open-webui, then run this again."
fi

echo "Menu bar app:"
zsh "$HUB/menubar/build.sh" | sed 's/^/  /'
agent com.aihub.pc-menu crash "$HUB/menubar/5090 Menu.app/Contents/MacOS/PC5090Menu"

echo "Control app (opens from the 5090 menu, Spotlight or Launchpad):"
zsh "$HUB/controlapp/build.sh" | sed 's/^/  /'
mkdir -p "$HOME/Applications"
rm -rf "$HOME/Applications/5090 Control.app"
cp -R "$HUB/controlapp/5090 Control.app" "$HOME/Applications/"
echo "  installed in ~/Applications"

cat <<EOF

Done. Optional next steps:

  Let Claude Code use the GPU PC:
    claude mcp add --scope user pc5090 -- $PY $HUB/mcp_pc5090.py
    then add the rules from docs/ROUTING.md to ~/.claude/CLAUDE.md

  Let Codex use it: add to ~/.codex/config.toml
    [mcp_servers.pc5090]
    command = "$PY"
    args = ["$HUB/mcp_pc5090.py"]
    tool_timeout_sec = 1800
    then add the rules from docs/ROUTING.md to ~/.codex/AGENTS.md
EOF
