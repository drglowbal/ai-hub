#!/bin/zsh
# Open WebUI for home use. Talks to the GPU PC through the wake-on-demand proxy.
HUB="${0:A:h}"
cfg() { /usr/bin/python3 -c "import json; print(json.load(open('$HUB/config.json')).get('$1', '$2'))"; }
[ -f "$HUB/state/webui_secret" ] || { mkdir -p "$HUB/state"; openssl rand -hex 32 > "$HUB/state/webui_secret"; chmod 600 "$HUB/state/webui_secret"; }

export DATA_DIR="$HUB/open-webui-data"
export WEBUI_SECRET_KEY="$(cat "$HUB/state/webui_secret")"
export OLLAMA_BASE_URL="http://127.0.0.1:11435"
export ENABLE_OPENAI_API=false
export RAG_EMBEDDING_ENGINE=ollama
export RAG_EMBEDDING_MODEL=bge-m3:latest
export DEFAULT_MODELS="$(cfg default_model qwen3:32b)"
export TASK_MODEL="$(cfg default_model qwen3:32b)"
export WEBUI_NAME="$(cfg webui_name 'Home AI')"
export ANONYMIZED_TELEMETRY=false SCARF_NO_ANALYTICS=true DO_NOT_TRACK=true
export ENABLE_VERSION_UPDATE_CHECK=false
exec "$HOME/.local/bin/open-webui" serve --host 0.0.0.0 --port "$(cfg webui_port 8080)"
