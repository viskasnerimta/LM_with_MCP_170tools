#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="${VANGUARD_ROOT:-/workspace}"
INTERVAL="${WATCHDOG_INTERVAL:-15}"
LOG_DIR="$ROOT/logs"; RUN_DIR="$ROOT/run"
mkdir -p "$LOG_DIR" "$RUN_DIR"
while sleep "$INTERVAL"; do
  if ! curl -fsS "http://127.0.0.1:${LLAMA_PORT:-10100}/health" >/dev/null 2>&1; then
    echo "[$(date '+%F %T')] llama health failed" >> "$LOG_DIR/watchdog.log"
  fi
  if ! curl -fsS "http://${CONTROL_BIND:-127.0.0.1}:${CONTROL_PORT:-8788}/health" >/dev/null 2>&1; then
    pid="$(cat "$RUN_DIR/control.pid" 2>/dev/null || true)"
    if [[ -z "$pid" ]] || ! kill -0 "$pid" 2>/dev/null; then
      echo "[$(date '+%F %T')] restarting control" >> "$LOG_DIR/watchdog.log"
      nohup "${VANGUARD_ADV_VENV}/bin/python" "$ROOT/control/control.py" >> "$LOG_DIR/control.log" 2>&1 &
      echo $! > "$RUN_DIR/control.pid"
    fi
  fi
  if ! curl -fsS "http://${MISSION_BIND:-127.0.0.1}:${MISSION_PORT:-8790}/health" >/dev/null 2>&1; then
    pid="$(cat "$RUN_DIR/mission.pid" 2>/dev/null || true)"
    if [[ -z "$pid" ]] || ! kill -0 "$pid" 2>/dev/null; then
      echo "[$(date '+%F %T')] restarting mission" >> "$LOG_DIR/watchdog.log"
      nohup "${VANGUARD_MAX_VENV}/bin/python" "$ROOT/maximum/mission_supervisor.py" >> "$LOG_DIR/mission.log" 2>&1 &
      echo $! > "$RUN_DIR/mission.pid"
    fi
  fi
done
