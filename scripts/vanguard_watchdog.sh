#!/usr/bin/env bash
# Vanguard watchdog: keeps control plane, mission supervisor and llama-server alive.
# llama-server is only restarted when its process died (never while it is loading),
# at most WATCHDOG_MAX_RESTARTS times in a row, and never after `vanguard-ctl stop`.
set -uo pipefail
ROOT="${VANGUARD_ROOT:-/workspace}"
# shellcheck disable=SC1091
[[ -f "$ROOT/vanguard.env" ]] && . "$ROOT/vanguard.env"
# shellcheck disable=SC1091
[[ -f "$ROOT/vanguard_secrets.env" ]] && . "$ROOT/vanguard_secrets.env"
INTERVAL="${WATCHDOG_INTERVAL:-15}"
MAX_RESTARTS="${WATCHDOG_MAX_RESTARTS:-3}"
LOG_DIR="${LOG_DIR:-$ROOT/logs}"; RUN_DIR="${RUN_DIR:-$ROOT/run}"
mkdir -p "$LOG_DIR" "$RUN_DIR"
note() { echo "[$(date '+%F %T')] $*" >> "$LOG_DIR/watchdog.log"; }
alive() { local pid; pid="$(cat "$RUN_DIR/$1.pid" 2>/dev/null || true)"; [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; }
healthy() { curl -fsS --max-time 5 "$1" >/dev/null 2>&1; }

restart_python() {  # name venv script
    note "restarting $1"
    nohup "$2/bin/python" "$3" >> "$LOG_DIR/$1.log" 2>&1 &
    echo $! > "$RUN_DIR/$1.pid"
}

llama_restarts=0
while sleep "$INTERVAL"; do
    if healthy "http://127.0.0.1:${LLAMA_PORT:-10100}/health"; then
        llama_restarts=0
    elif [[ -f "$RUN_DIR/llama.stopped" ]] || alive llama; then
        :   # stopped on purpose, or still loading / busy
    elif [[ -s "$RUN_DIR/llama-server.cmd" ]] && (( llama_restarts < MAX_RESTARTS )); then
        llama_restarts=$((llama_restarts + 1))
        note "llama-server process is gone; restart ${llama_restarts}/${MAX_RESTARTS}"
        eval "cmd=( $(cat "$RUN_DIR/llama-server.cmd") )"
        # shellcheck disable=SC2154
        nohup "${cmd[@]}" >> "$LOG_DIR/llama-server.log" 2>&1 &
        echo $! > "$RUN_DIR/llama.pid"
    elif (( llama_restarts == MAX_RESTARTS )); then
        note "llama-server keeps dying; giving up (see $LOG_DIR/llama-server.log, then: vanguard-ctl restart)"
        llama_restarts=$((llama_restarts + 1))
    fi

    if ! healthy "http://${CONTROL_BIND:-127.0.0.1}:${CONTROL_PORT:-8788}/health" && ! alive control; then
        restart_python control "${VANGUARD_ADV_VENV:-$ROOT/vanguard_advanced_venv}" "$ROOT/control/control.py"
    fi
    if ! healthy "http://${MISSION_BIND:-127.0.0.1}:${MISSION_PORT:-8790}/health" && ! alive mission; then
        restart_python mission "${VANGUARD_MAX_VENV:-$ROOT/vanguard_max_venv}" "$ROOT/maximum/mission_supervisor.py"
    fi
done
