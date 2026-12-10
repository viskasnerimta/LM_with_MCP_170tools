#!/usr/bin/env bash
# vanguard-ctl: everyday control of a running Vanguard deployment (no reinstall needed).
#   vanguard-ctl status          what is running, context, offload, tool count
#   vanguard-ctl ctx 131072      reload the model with another context size (also: 64k, 128k, 256k)
#   vanguard-ctl restart         restart llama-server with the same settings
#   vanguard-ctl stop | start    stop / start llama-server (the watchdog leaves a stopped server alone)
#   vanguard-ctl logs [name]     follow a log: llama (default), control, mission, watchdog
#   vanguard-ctl key             print the API key for the WebUI / OpenAI clients
#   vanguard-ctl tools           tool count per MCP server as the WebUI sees it
set -uo pipefail
ROOT="${VANGUARD_ROOT:-/workspace}"
# shellcheck disable=SC1091
[[ -f "$ROOT/vanguard.env" ]] && . "$ROOT/vanguard.env"
# shellcheck disable=SC1091
[[ -f "$ROOT/vanguard_secrets.env" ]] && . "$ROOT/vanguard_secrets.env"
LOG_DIR="${LOG_DIR:-$ROOT/logs}"; RUN_DIR="${RUN_DIR:-$ROOT/run}"
CONFIG_DIR="${VANGUARD_CONFIG_DIR:-$ROOT/vanguard_config}"
PORT="${LLAMA_PORT:-10100}"; BASE="http://127.0.0.1:${PORT}"
CMD_FILE="$RUN_DIR/llama-server.cmd"
HEALTH_WAIT="${HEALTH_WAIT:-900}"
AUTH=(-H "Authorization: Bearer ${VANGUARD_API_KEY:-}")

say()  { printf '%s\n' "$*"; }
die()  { printf 'vanguard-ctl: %s\n' "$*" >&2; exit 1; }
alive() { local pid; pid="$(cat "$RUN_DIR/$1.pid" 2>/dev/null || true)"; [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; }
up()   { curl -fsS --max-time 5 "$1" >/dev/null 2>&1; }

parse_ctx() {  # 131072 | 128k | 128K -> tokens
    local v="${1,,}"
    if [[ "$v" =~ ^([0-9]+)k$ ]]; then echo $(( BASH_REMATCH[1] * 1024 ))
    elif [[ "$v" =~ ^[0-9]+$ ]]; then echo "$v"
    else return 1; fi
}

load_cmd() {
    [[ -s "$CMD_FILE" ]] || die "no saved llama-server command ($CMD_FILE). Run the installer once first."
    eval "CMD=( $(cat "$CMD_FILE") )"
}

cmd_with() {  # cmd_with <ctx> <variant>  -> fills NEW from CMD; variant: same | kv-ram | fit
    local ctx="$1" variant="$2" i skip=0
    NEW=()
    for ((i=0; i<${#CMD[@]}; i++)); do
        if (( skip )); then skip=0; continue; fi
        case "${CMD[$i]}" in
            --ctx-size|-c) NEW+=(--ctx-size "$ctx"); skip=1 ;;
            --n-gpu-layers|-ngl) if [[ "$variant" == fit ]]; then skip=1; else NEW+=("${CMD[$i]}"); fi ;;
            --fit) skip=1 ;;
            --no-kv-offload) ;;
            *) NEW+=("${CMD[$i]}") ;;
        esac
    done
    case "$variant" in
        same) [[ " ${CMD[*]} " == *" --no-kv-offload "* ]] && NEW+=(--no-kv-offload)
              [[ " ${CMD[*]} " == *" --fit on "* ]] && NEW+=(--fit on) ;;
        kv-ram) NEW+=(--no-kv-offload) ;;
        fit) NEW+=(--fit on) ;;
    esac
    return 0
}

stop_llama() {
    local pid; pid="$(cat "$RUN_DIR/llama.pid" 2>/dev/null || true)"
    if [[ -n "$pid" ]]; then kill "$pid" 2>/dev/null; sleep 2; kill -9 "$pid" 2>/dev/null; fi
    pkill -f "llama-server.*--port ${PORT}" 2>/dev/null || true
    rm -f "$RUN_DIR/llama.pid"
}

launch() {  # launch <array name> -> 0 when healthy
    local -n arr="$1"
    touch "$RUN_DIR/llama.stopped"            # keep the watchdog out while we switch
    stop_llama
    nohup "${arr[@]}" > "$LOG_DIR/llama-server.log" 2>&1 &
    local pid=$!; echo "$pid" > "$RUN_DIR/llama.pid"
    printf 'loading'
    local t=0
    while (( t < HEALTH_WAIT )); do
        if up "$BASE/health"; then echo " ok"; rm -f "$RUN_DIR/llama.stopped"; return 0; fi
        kill -0 "$pid" 2>/dev/null || break
        printf '.'; sleep 3; t=$((t + 3))
    done
    echo " failed"
    grep -iE "out of memory|failed to allocate|cudaMalloc|error" "$LOG_DIR/llama-server.log" | tail -n 3
    return 1
}

real_ctx() {
    curl -fsS "${AUTH[@]}" "$BASE/props" 2>/dev/null | python3 -c \
        'import json,sys; d=json.load(sys.stdin); print((d.get("default_generation_settings") or {}).get("n_ctx") or d.get("n_ctx") or "?")' 2>/dev/null || echo "?"
}

strategy_of() {  # describe where the model lives from a command line
    local c=" $* "
    if [[ "$c" == *" --fit on "* ]]; then echo "fit (llama.cpp splits layers between GPU and RAM)"
    elif [[ "$c" =~ --n-gpu-layers\ ([0-9]+) ]] && (( BASH_REMATCH[1] < 99 )) ; then echo "${BASH_REMATCH[1]} layers on GPU, rest in RAM"
    elif [[ "$c" == *" --no-kv-offload "* ]]; then echo "weights on GPU, context (KV cache) in RAM"
    else echo "everything on GPU"; fi
}

save_ctx() {
    local ctx="$1"
    printf '%q ' "${NEW[@]}" > "$CMD_FILE"
    [[ -f "$ROOT/vanguard.env" ]] && sed -i "s/^export CTX_SIZE=.*/export CTX_SIZE='${ctx}'/" "$ROOT/vanguard.env"
    mkdir -p "$CONFIG_DIR"; printf "SAVED_CTX=%s\n" "$ctx" > "$CONFIG_DIR/context_choice.env"
}

do_status() {
    say "=== llama-server ==="
    if up "$BASE/health"; then
        say "  running on port ${PORT}   model: ${VANGUARD_MODEL:-?}"
        say "  context: $(real_ctx) tokens"
        [[ -s "$CMD_FILE" ]] && say "  placement: $(strategy_of "$(cat "$CMD_FILE")")"
    elif [[ -f "$RUN_DIR/llama.stopped" ]]; then say "  stopped (vanguard-ctl start)"
    elif alive llama; then say "  loading... (vanguard-ctl logs)"
    else say "  NOT running (vanguard-ctl restart, or check vanguard-ctl logs)"; fi
    say "=== services ==="
    up "http://${CONTROL_BIND:-127.0.0.1}:${CONTROL_PORT:-8788}/health" && say "  control: ok" || say "  control: down"
    up "http://${MISSION_BIND:-127.0.0.1}:${MISSION_PORT:-8790}/health" && say "  mission: ok" || say "  mission: down"
    alive watchdog && say "  watchdog: ok" || say "  watchdog: off"
    if command -v nvidia-smi >/dev/null 2>&1; then
        say "=== GPU ==="
        nvidia-smi --query-gpu=name,memory.used,memory.total --format=csv,noheader 2>/dev/null | sed 's/^/  /'
    fi
    if command -v free >/dev/null 2>&1; then
        say "=== RAM ==="; free -h | awk 'NR==2{print "  used " $3 " of " $2}'
    fi
}

do_tools() {
    curl -fsS "${AUTH[@]}" "$BASE/tools" 2>/dev/null | python3 -c '
import json, sys, collections, re
d = json.load(sys.stdin)
if isinstance(d, dict):
    d = next((d[k] for k in ("tools", "data", "result", "items") if isinstance(d.get(k), list)), [])
def name(t):
    for k in ("name", "tool_name", "id"):
        if isinstance(t.get(k), str): return t[k]
    for w in ("function", "definition", "tool"):
        if isinstance(t.get(w), dict) and isinstance(t[w].get("name"), str): return t[w]["name"]
    return "?"
c = collections.Counter(re.split(r"[_.:]", name(t), maxsplit=1)[0] for t in d if isinstance(t, dict))
print(f"{sum(c.values())} tools in the WebUI")
for k, v in sorted(c.items()): print(f"  {k:14s} {v}")
' 2>/dev/null || die "llama-server is not answering on $BASE"
}

do_restart() {  # do_restart [ctx]
    load_cmd
    local old_ctx="" i
    for ((i=0; i<${#CMD[@]}; i++)); do [[ "${CMD[$i]}" == --ctx-size ]] && old_ctx="${CMD[$((i+1))]}"; done
    local ctx="${1:-$old_ctx}"
    say "restarting llama-server with context=${ctx} (was ${old_ctx:-?})"
    cmd_with "$ctx" same
    if launch NEW; then save_ctx "$ctx"; say "context now: $(real_ctx) tokens | $(strategy_of "${NEW[*]}")"; return 0; fi
    if [[ "$ctx" != "$old_ctx" ]]; then
        if [[ " ${NEW[*]} " != *" --no-kv-offload "* ]]; then
            say "does not fit as-is; trying with the context in system RAM (--no-kv-offload)"
            cmd_with "$ctx" kv-ram
            if launch NEW; then save_ctx "$ctx"; say "context now: $(real_ctx) tokens | $(strategy_of "${NEW[*]}")"; return 0; fi
        fi
        if "${CMD[0]}" --help 2>&1 | grep -q -- '--fit '; then
            say "still too big; letting llama.cpp place layers itself (--fit on)"
            cmd_with "$ctx" fit
            if launch NEW; then save_ctx "$ctx"; say "context now: $(real_ctx) tokens | $(strategy_of "${NEW[*]}")"; return 0; fi
        fi
        say "context=${ctx} does not fit on this machine; going back to ${old_ctx}"
        NEW=("${CMD[@]}")
        launch NEW && { say "back on context=${old_ctx}"; return 1; }
    fi
    die "llama-server did not start; see: vanguard-ctl logs"
}

case "${1:-status}" in
    status|st) do_status ;;
    ctx|context)
        [[ $# -ge 2 ]] || die "usage: vanguard-ctl ctx <tokens>   e.g. vanguard-ctl ctx 128k"
        n="$(parse_ctx "$2")" || die "not a context size: $2 (use e.g. 65536 or 64k)"
        (( n >= 1024 )) || die "context must be at least 1024 tokens"
        do_restart "$n" ;;
    restart) if [[ $# -ge 2 ]]; then n="$(parse_ctx "$2")" || die "not a context size: $2"; do_restart "$n"; else do_restart; fi ;;
    stop) touch "$RUN_DIR/llama.stopped"; stop_llama; say "llama-server stopped (vanguard-ctl start to bring it back)" ;;
    start) load_cmd; NEW=("${CMD[@]}"); launch NEW || die "llama-server did not start; see: vanguard-ctl logs" ;;
    logs|log)
        case "${2:-llama}" in
            llama|llama-server) f="$LOG_DIR/llama-server.log" ;;
            control|mission|watchdog) f="$LOG_DIR/$2.log" ;;
            *) f="$LOG_DIR/$2" ;;
        esac
        [[ -f "$f" ]] || die "no such log: $f"
        tail -n 60 -f "$f" ;;
    key) [[ -n "${VANGUARD_API_KEY:-}" ]] || die "no API key found"; say "$VANGUARD_API_KEY" ;;
    tools) do_tools ;;
    help|-h|--help) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//' ;;
    *) die "unknown command: $1 (vanguard-ctl help)" ;;
esac
