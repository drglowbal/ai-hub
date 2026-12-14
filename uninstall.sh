#!/bin/zsh
# Stops and removes the launchd agents that install.sh created. Your config, logs and Open WebUI data stay.
for label in com.aihub.pc-menu com.aihub.control-app com.aihub.pc-monitor com.aihub.open-webui com.aihub.ollama-proxy; do
  launchctl bootout "gui/$(id -u)/$label" 2>/dev/null && echo "stopped $label"
  rm -f "$HOME/Library/LaunchAgents/$label.plist"
done
rm -rf "$HOME/Applications/5090 Control.app" && echo "removed ~/Applications/5090 Control.app"
