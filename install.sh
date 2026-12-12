#!/usr/bin/env bash
# ==============================================================================
# OneMem (Cross-Client AI Long-Term Memory MCP) — One-Click Installer
#
# Supports 3 deployment modes:
#   1) docker  - Docker Compose (7x24 HTTP MCP, optional Caddy auto-HTTPS)
#   2) systemd - Linux systemd service (7x24 bare-metal HTTP MCP + optional Tailscale Funnel)
#   3) local   - Local stdio setup for macOS/Linux IDE & CLI clients
#
# Storage backends:
#   sqlite   - zero-deploy local SQLite file (default for new users, no WeKnora needed)
#   weknora  - WeKnora knowledge base (semantic search, needs a running WeKnora)
#
# Usage:
#   ./install.sh
#   ./install.sh --backend sqlite --mode local
#   ./install.sh --backend weknora --mode docker
#   ./install.sh --mode systemd
#   ./install.sh --mode local
#   curl -fsSL https://raw.githubusercontent.com/yuyang-lion/OneMem/main/install.sh | bash
# ==============================================================================

set -euo pipefail

REPO_URL="${PERSONAL_MEMORY_REPO_URL:-https://github.com/yuyang-lion/OneMem.git}"
INSTALL_DIR="${PERSONAL_MEMORY_DIR:-}"
MODE=""
BACKEND=""
ENABLE_CADDY="false"
SKIP_CHECK="false"

# Colors
if [[ -t 1 ]]; then
  C_GREEN='\033[0;32m'
  C_YELLOW='\033[1;33m'
  C_RED='\033[0;31m'
  C_CYAN='\033[0;36m'
  C_BOLD='\033[1m'
  C_RESET='\033[0m'
else
  C_GREEN='' C_YELLOW='' C_RED='' C_CYAN='' C_BOLD='' C_RESET=''
fi

info()  { printf "${C_CYAN}[INFO]${C_RESET} %s\n" "$*"; }
ok()    { printf "${C_GREEN}[OK]${C_RESET}   %s\n" "$*"; }
warn()  { printf "${C_YELLOW}[WARN]${C_RESET} %s\n" "$*"; }
err()   { printf "${C_RED}[ERR]${C_RESET}  %s\n" "$*" >&2; }

usage() {
  cat <<'EOF'
OneMem (Cross-Client AI Long-Term Memory MCP) — One-Click Installer

Options:
  --backend <sqlite|weknora>      Storage backend (interactive prompt if omitted)
  --mode <docker|systemd|local>   Deployment mode (interactive prompt if omitted)
  --dir <path>                    Target directory when run via curl | bash
  --caddy                         Enable Caddy automatic HTTPS profile (docker mode)
  --skip-check                    Skip the backend check during setup
  -h, --help                      Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --backend)    BACKEND="${2:-}"; shift 2 ;;
    --mode)       MODE="${2:-}"; shift 2 ;;
    --dir)        INSTALL_DIR="${2:-}"; shift 2 ;;
    --caddy)      ENABLE_CADDY="true"; shift ;;
    --skip-check) SKIP_CHECK="true"; shift ;;
    -h|--help)    usage; exit 0 ;;
    *)            err "Unknown argument: $1"; usage; exit 1 ;;
  esac
done

# 1. Detect project root (local clone vs remote curl | bash)
if [[ -f "./src/server.py" ]]; then
  WORK_DIR="$(pwd)"
  info "Detected local repository at: $WORK_DIR"
else
  if [[ -z "$INSTALL_DIR" ]]; then
    INSTALL_DIR="$HOME/.local/share/OneMem"
    LEGACY_INSTALL_DIR="$HOME/.local/share/personal-memory-mcp"
    if [[ ! -e "$INSTALL_DIR" && -d "$LEGACY_INSTALL_DIR/.git" ]]; then
      INSTALL_DIR="$LEGACY_INSTALL_DIR"
    fi
  fi
  info "Cloning repository into: $INSTALL_DIR"
  command -v git >/dev/null 2>&1 || { err "git is required for remote installation."; exit 1; }
  if [[ -d "$INSTALL_DIR/.git" ]]; then
    git -C "$INSTALL_DIR" pull --ff-only
  else
    mkdir -p "$(dirname "$INSTALL_DIR")"
    git clone --depth 1 "$REPO_URL" "$INSTALL_DIR"
  fi
  WORK_DIR="$INSTALL_DIR"
fi

cd "$WORK_DIR"

# 2. Check Python 3.9+
PYTHON_BIN="$(command -v python3 || true)"
if [[ -z "$PYTHON_BIN" ]]; then
  err "python3 (>= 3.9) is required. Please install Python 3 first."
  exit 1
fi
"$PYTHON_BIN" -c 'import sys; assert sys.version_info >= (3, 9)' 2>/dev/null || {
  err "Python 3.9+ is required (found: $("$PYTHON_BIN" --version))."
  exit 1
}
ok "Python detected: $("$PYTHON_BIN" --version) ($PYTHON_BIN)"

# 3a. Choose storage backend
if [[ -z "$BACKEND" ]]; then
  printf "\n${C_BOLD}Select storage backend:${C_RESET}\n"
  printf "  1) ${C_GREEN}sqlite${C_RESET}  — Local SQLite file, zero setup (recommended to get started in 1 minute)\n"
  printf "  2) ${C_GREEN}weknora${C_RESET} — WeKnora knowledge base (semantic search; requires a running WeKnora + API key)\n"
  printf "\nEnter choice [1-2] (default: 1): "
  read -r bchoice || bchoice="1"
  case "${bchoice:-1}" in
    1|sqlite)  BACKEND="sqlite" ;;
    2|weknora) BACKEND="weknora" ;;
    *)         err "Invalid choice: $bchoice"; exit 1 ;;
  esac
fi
case "$BACKEND" in
  sqlite|weknora) ;;
  *) err "Invalid --backend: $BACKEND (use sqlite or weknora)"; exit 1 ;;
esac
info "Selected backend: $BACKEND"

# 3b. Choose deployment mode
if [[ -z "$MODE" ]]; then
  printf "\n${C_BOLD}Select deployment mode:${C_RESET}\n"
  printf "  1) ${C_GREEN}docker${C_RESET}  — Docker Compose 7x24 HTTP MCP (recommended for servers / VPS)\n"
  printf "  2) ${C_GREEN}systemd${C_RESET} — Linux systemd 7x24 HTTP MCP (bare-metal Linux, zero Docker)\n"
  printf "  3) ${C_GREEN}local${C_RESET}   — Local stdio MCP (macOS / Linux IDE & CLI clients)\n"
  printf "\nEnter choice [1-3] (default: 1): "
  read -r choice || choice="1"
  case "${choice:-1}" in
    1|docker)  MODE="docker" ;;
    2|systemd) MODE="systemd" ;;
    3|local)   MODE="local" ;;
    *)         err "Invalid choice: $choice"; exit 1 ;;
  esac
fi

info "Selected mode: $MODE"

# 4. Interactive .env setup
ENV_FILE="$WORK_DIR/.env"
generate_token() {
  "$PYTHON_BIN" "$WORK_DIR/src/server.py" --generate-token
}

if [[ -f "$ENV_FILE" ]]; then
  warn "Existing .env found at $ENV_FILE."
  printf "Overwrite existing .env? [y/N]: "
  read -r overwrite || overwrite="n"
else
  overwrite="y"
fi

if [[ "${overwrite:-n}" =~ ^[Yy]$ ]]; then
  if [[ "$BACKEND" == "weknora" ]]; then
    printf "\n${C_BOLD}Configure WeKnora Connection:${C_RESET}\n"
    default_url="https://your-weknora-host"
    if [[ "$MODE" == "docker" ]]; then
      default_url="http://host.docker.internal:8080"
    elif [[ "$MODE" == "systemd" ]]; then
      default_url="http://127.0.0.1:8080"
    fi

    printf "WEKNORA_BASE_URL [%s]: " "$default_url"
    read -r input_url || input_url=""
    WEKNORA_BASE_URL="${input_url:-$default_url}"

    printf "WEKNORA_API_KEY: "
    read -rs WEKNORA_API_KEY || WEKNORA_API_KEY=""
    printf "\n"

    printf "WEKNORA_KB_ID (Knowledge Base UUID): "
    read -r WEKNORA_KB_ID || WEKNORA_KB_ID=""

    WEKNORA_VERIFY_SSL="true"
    printf "Verify TLS certificate for WeKnora? [Y/n]: "
    read -r verify_in || verify_in="y"
    if [[ "${verify_in:-y}" =~ ^[Nn]$ ]]; then
      WEKNORA_VERIFY_SSL="false"
    fi
  else
    if [[ "$MODE" == "docker" ]]; then
      MEMORY_DB_PATH="/app/data/memory.db"
    else
      MEMORY_DB_PATH="$WORK_DIR/data/memory.db"
    fi
    info "SQLite database: $MEMORY_DB_PATH (no WeKnora configuration needed)"
  fi

  printf "MEMORY_MCP_PORT [3789]: "
  read -r port_in || port_in=""
  MEMORY_MCP_PORT="${port_in:-3789}"

  MEMORY_MCP_TOKEN="$(generate_token)"
  ok "Auto-generated secure MEMORY_MCP_TOKEN."

  MCP_DOMAIN="memory.example.com"
  if [[ "$MODE" == "docker" && "$ENABLE_CADDY" != "true" ]]; then
    printf "Enable automatic HTTPS via Caddy (requires a domain pointing to this server)? [y/N]: "
    read -r caddy_in || caddy_in="n"
    if [[ "${caddy_in:-n}" =~ ^[Yy]$ ]]; then
      ENABLE_CADDY="true"
    fi
  fi
  if [[ "$ENABLE_CADDY" == "true" ]]; then
    printf "Public domain for Caddy HTTPS (e.g. memory.yourdomain.com): "
    read -r domain_in || domain_in=""
    MCP_DOMAIN="${domain_in:-memory.example.com}"
  fi

  ENV_TEMP="$(mktemp "$WORK_DIR/.env.XXXXXX")"
  trap 'rm -f "$ENV_TEMP"' EXIT
  {
    cat <<EOF
MEMORY_BACKEND=${BACKEND}
MEMORY_MCP_HOST=127.0.0.1
MEMORY_MCP_PORT=${MEMORY_MCP_PORT}
MEMORY_MCP_BIND_ADDR=127.0.0.1
MEMORY_MCP_TOKEN=${MEMORY_MCP_TOKEN}
MCP_DOMAIN=${MCP_DOMAIN}
EOF
    if [[ "$BACKEND" == "sqlite" ]]; then
      printf 'MEMORY_DB_PATH="%s"\n' "$MEMORY_DB_PATH"
    else
      cat <<EOF
WEKNORA_BASE_URL=${WEKNORA_BASE_URL}
WEKNORA_API_KEY=${WEKNORA_API_KEY}
WEKNORA_KB_ID=${WEKNORA_KB_ID}
WEKNORA_VERIFY_SSL=${WEKNORA_VERIFY_SSL}
BACKUP_DIR=./backups
EOF
    fi
  } > "$ENV_TEMP"
  mv -f "$ENV_TEMP" "$ENV_FILE"
  trap - EXIT
  ok "Saved configuration to $ENV_FILE (chmod 600)."
else
  # A missing backend entry in a legacy .env selects WeKnora.
  unset MEMORY_BACKEND
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
  configured_backend="$("$PYTHON_BIN" -c 'import sys; print(sys.argv[1].strip().lower())' "${MEMORY_BACKEND:-weknora}")"
  if [[ "$configured_backend" != "$BACKEND" ]]; then
    err "Selected $BACKEND, but the retained .env selects $configured_backend."
    err "Choose the configured backend or rerun and approve rewriting .env. No deployment was started."
    exit 1
  fi
fi

MEMORY_MCP_PORT="${MEMORY_MCP_PORT:-3789}"
export MEMORY_BACKEND="$BACKEND"

# 5. Connectivity check (unless skipped)
if [[ "$SKIP_CHECK" != "true" && ( "$MODE" != "docker" ) ]]; then
  info "Verifying ${BACKEND} backend..."
  CHECK_ENV="$ENV_FILE"
  if "$PYTHON_BIN" "$WORK_DIR/src/server.py" --env-file "$CHECK_ENV" --check; then
    ok "Backend check passed."
  else
    warn "Backend check failed. Please review $ENV_FILE."
  fi
fi

# 6. Execute chosen deployment mode
case "$MODE" in
  docker)
    command -v docker >/dev/null 2>&1 || { err "Docker is not installed. See https://docs.docker.com/get-docker/"; exit 1; }
    docker compose version >/dev/null 2>&1 || { err "Docker Compose v2 plugin is required."; exit 1; }
    if [[ "$ENABLE_CADDY" == "true" ]]; then
      info "Starting personal-memory-mcp + Caddy HTTPS via Docker Compose..."
      docker compose --profile caddy up -d --build
    else
      info "Starting personal-memory-mcp via Docker Compose..."
      docker compose up -d --build
    fi
    sleep 2
    if "$PYTHON_BIN" -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:${MEMORY_MCP_PORT}/health', timeout=5)" 2>/dev/null; then
      ok "HTTP MCP server is healthy at http://127.0.0.1:${MEMORY_MCP_PORT}/health"
    else
      warn "Container started, but /health did not respond yet. Check: docker compose logs -f"
    fi
    ;;

  systemd)
    if [[ "$(uname -s)" != "Linux" ]]; then
      err "systemd mode is only supported on Linux."
      exit 1
    fi
    RUN_USER="$(id -un)"
    SERVICE_TMP="/tmp/personal-memory-mcp.service.$$"
    sed \
      -e "s|__RUN_USER__|${RUN_USER}|g" \
      -e "s|__INSTALL_DIR__|${WORK_DIR}|g" \
      -e "s|__PYTHON_BIN__|${PYTHON_BIN}|g" \
      "$WORK_DIR/deploy/personal-memory-mcp.service" > "$SERVICE_TMP"

    info "Installing systemd unit (requires sudo)..."
    sudo mv "$SERVICE_TMP" /etc/systemd/system/personal-memory-mcp.service
    sudo systemctl daemon-reload
    sudo systemctl enable personal-memory-mcp.service
    sudo systemctl restart personal-memory-mcp.service
    sleep 2
    if "$PYTHON_BIN" -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:${MEMORY_MCP_PORT}/health', timeout=5)" 2>/dev/null; then
      ok "systemd service is active and healthy at http://127.0.0.1:${MEMORY_MCP_PORT}/health"
    else
      warn "Service started; inspect logs via: sudo journalctl -u personal-memory-mcp -n 50"
    fi
    if command -v tailscale >/dev/null 2>&1; then
      info "Tip: Expose HTTPS publicly in one command with Tailscale Funnel:"
      printf "  tailscale funnel --bg --https=443 --set-path /memory-mcp http://127.0.0.1:%s\n" "$MEMORY_MCP_PORT"
    fi
    ;;

  local)
    ok "Local stdio setup is complete!"
    ;;
esac

# 7. Print ready-to-use client configuration snippets
printf "\n${C_BOLD}==============================================================================${C_RESET}\n"
printf "${C_GREEN}Deployment Complete!${C_RESET}\n"
printf "${C_BOLD}==============================================================================${C_RESET}\n\n"

if [[ "$MODE" == "local" ]]; then
  printf "${C_BOLD}Paste into your local MCP client (Antigravity / Claude Desktop / Cursor / Gemini):${C_RESET}\n"
  "$PYTHON_BIN" - "$PYTHON_BIN" "$WORK_DIR/src/server.py" "$ENV_FILE" <<'PY'
import json
import sys

_, command, server, env_file = sys.argv
client = {"command": command, "args": [server, "--env-file", env_file]}
print(json.dumps({"mcpServers": {"personal-memory": client}}, indent=2))
PY
else
  ENDPOINT="http://127.0.0.1:${MEMORY_MCP_PORT}/mcp"
  if [[ "$ENABLE_CADDY" == "true" ]]; then
    ENDPOINT="https://${MCP_DOMAIN}/memory-mcp"
  fi
  printf "${C_BOLD}Remote HTTP MCP Endpoint:${C_RESET} %s\n" "$ENDPOINT"
  printf "${C_BOLD}Authorization Header:${C_RESET}     Bearer %s\n\n" "${MEMORY_MCP_TOKEN:-<see .env>}"
  printf "${C_BOLD}Quick Test:${C_RESET}\n"
  printf "  curl -s http://127.0.0.1:%s/health\n" "$MEMORY_MCP_PORT"
fi
