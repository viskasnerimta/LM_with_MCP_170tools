#!/usr/bin/env bash
set -e
ROOT=/workspace; PORT="${LLAMA_PORT:-10100}"
[ -f /workspace/vanguard_secrets.env ] && . /workspace/vanguard_secrets.env
echo "=== llama-server ==="; curl -fsS "http://127.0.0.1:${PORT}/health" || true; echo
echo "=== WebUI tools ==="; curl -fsS -H "Authorization: Bearer ${VANGUARD_API_KEY:-}" "http://127.0.0.1:${PORT}/tools" 2>/dev/null | head -c 8000 || true; echo
echo "=== control ==="; curl -fsS "http://${CONTROL_BIND:-127.0.0.1}:${CONTROL_PORT:-8788}/health" 2>/dev/null || true; echo
echo "=== mission ==="; curl -fsS "http://${MISSION_BIND:-127.0.0.1}:${MISSION_PORT:-8790}/health" 2>/dev/null || true; echo
echo "=== vanguard doctor ==="; "$ROOT/bin/vanguard" doctor 2>&1 || true
