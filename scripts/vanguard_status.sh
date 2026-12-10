#!/usr/bin/env bash
# Short health report (kept for old habits; same as: vanguard-ctl status && vanguard doctor)
ROOT="${VANGUARD_ROOT:-/workspace}"
"$ROOT/bin/vanguard-ctl" status
echo "=== vanguard doctor ==="; "$ROOT/bin/vanguard" doctor 2>&1 || true
