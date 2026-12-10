#!/usr/bin/env python3
"""Vanguard agent CLI — autonomous tool-using agent for local llama-server.
LocalTools are the same classes used by the WebUI bridge.

v5.4 fixes:
  * Schemas hardened (_harden) so path/url/query/command params are explicit.
  * Argument coercion (coerce_args) drops -1/"null"/placeholders and casts types.
  * validate_args errors include a concrete valid example.
  * The loop injects a corrective user turn after a schema-validation failure.
"""
import argparse, atexit, difflib, fnmatch, json, os, re, shlex, shutil, signal
import subprocess, sys, threading, time, zlib

try:
    import requests
except ImportError:
    sys.exit("The 'requests' package is required.")

VERSION = "5.4"
ROOT = os.environ.get("VANGUARD_ROOT", "/workspace")
CONFIG_DIR = os.environ.get("VANGUARD_CONFIG_DIR", os.path.join(ROOT, "vanguard_config"))
STATE_DIR = os.environ.get("VANGUARD_STATE_DIR", os.path.join(ROOT, "agent_state"))
RUN_DIR = os.path.join(ROOT, "run")
WORKSPACE = os.environ.get("VANGUARD_WORKDIR", ROOT)
PORT = os.environ.get("LLAMA_PORT", "10100")
BASE_URL = os.environ.get("VANGUARD_URL", f"http://127.0.0.1:{PORT}").rstrip("/")
API_KEY = os.environ.get("VANGUARD_API_KEY", "")

def _env_float(*names, default=0.0):
    """First env var among names that parses as a float (TEMP is often a temp-dir path)."""
    for n in names:
        v = os.environ.get(n)
        if v is None: continue
        try: return float(v)
        except ValueError: continue
    return default
MODEL = os.environ.get("VANGUARD_MODEL", "local-model")
MCP_CONFIG = os.environ.get("MCP_CONFIG", os.path.join(CONFIG_DIR, "mcp-servers.json"))
MAX_TOKENS = int(os.environ.get("AGENT_MAX_TOKENS", "12288"))
TOOL_OUTPUT_LIMIT = int(os.environ.get("AGENT_TOOL_OUTPUT_LIMIT", "0"))
PARALLEL_TOOLS = os.environ.get("AGENT_PARALLEL_TOOLS", "0") == "1"
NO_STREAM = os.environ.get("VANGUARD_STREAM", "1") == "0"

SKIP_DIRS = {".git","node_modules","__pycache__",".venv","venv",".cache",".mypy_cache",
             ".pytest_cache","site-packages",".idea",".vscode","dist","build",".scratch"}

for _d in (STATE_DIR, os.path.join(STATE_DIR, "sessions"), os.path.join(STATE_DIR, "backups"),
           os.path.join(STATE_DIR, "jobs"), os.path.join(STATE_DIR, "logs"), WORKSPACE, RUN_DIR):
    try: os.makedirs(_d, exist_ok=True)
    except OSError: pass

class Style:
    on = sys.stderr.isatty() and not os.environ.get("NO_COLOR")
    @classmethod
    def wrap(cls, code, s): return f"\033[{code}m{s}\033[0m" if cls.on else s
def dim(s): return Style.wrap("2", s)
def bold(s): return Style.wrap("1", s)
def red(s): return Style.wrap("31", s)
def green(s): return Style.wrap("32", s)
def yellow(s): return Style.wrap("33", s)
def cyan(s): return Style.wrap("36", s)
def magenta(s): return Style.wrap("35", s)
BULLET = ">" if (sys.stderr.encoding or "").lower() not in ("utf-8", "utf8") else "\u25b8"

def eprint(*a, **k): print(*a, file=sys.stderr, **k); sys.stderr.flush()
def now_ts(): return time.strftime("%Y%m%d-%H%M%S")
def touch_activity():
    try:
        with open(os.path.join(RUN_DIR, "activity"), "a"): os.utime(os.path.join(RUN_DIR, "activity"), None)
    except OSError: pass

def _secret_values():
    return {k: v for k, v in os.environ.items() if v and len(v) >= 8 and re.search(r"(KEY|TOKEN|SECRET|PASSWORD)$", k)}
def redact(text):
    text = "" if text is None else str(text)
    for k, v in _secret_values().items():
        if v in text: text = text.replace(v, f"[REDACTED:{k}]")
    return text
def clip(text, limit):
    text = "" if text is None else str(text)
    return text if len(text) <= limit else text[:limit] + f"...[+{len(text)-limit} chars]"
def head_tail(text, limit):
    text = "" if text is None else str(text)
    if len(text) <= limit: return text
    half = limit // 2
    return text[:half] + f"\n...[{len(text)-limit} chars omitted]...\n" + text[-half:]
def est_tokens(obj):
    s = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
    return int(len(s) / 3.2)
def looks_degenerate(tail):
    if len(tail) < 900: return False
    raw = tail.encode("utf-8", "replace")
    return len(zlib.compress(raw, 6)) / max(1, len(raw)) < 0.07
def preview(name, args, width=110):
    try:
        if name == "bash": s = args.get("command", "")
        elif name in ("read_file","write_file","edit_file","list_dir"): s = args.get("path", "")
        elif name == "grep": s = f"{args.get('pattern','')}  in {args.get('path','.')}"
        elif name == "glob": s = args.get("pattern", "")
        elif name == "delegate": s = args.get("task", "")
        elif name.endswith("web_search") or name.endswith("web_news") or name.endswith("web_research"): s = args.get("query", "")
        elif name.endswith("web_fetch"): s = args.get("url", "")
        elif name.endswith("run_python"): s = (args.get("code","").strip().splitlines() or [""])[0] + " ..."
        else: s = json.dumps(args, ensure_ascii=False)
    except Exception: s = str(args)
    return clip(s.replace("\n", " "), width)

class BaseUI:
    interactive = False
    verbose = True
    def text(self, delta): pass
    def reasoning(self, delta): pass
    def status(self, msg): pass
    def warn(self, msg): pass
    def tool_call(self, name, args): pass
    def tool_result(self, name, text, ok): pass
    def diff_line(self, line, kind="ctx"): pass
    def new_turn(self): pass
    def end_text(self): pass
    def confirm(self, question, detail=""): return False
    def ask(self, question): return None

class ConsoleUI(BaseUI):
    interactive = True
    def __init__(self, stream_text=True, verbose=True):
        self.stream_text = stream_text; self.verbose = verbose; self._in_text = False; self._in_reason = False
    def text(self, delta):
        if self.stream_text:
            if self._in_reason: sys.stdout.write("\n"); self._in_reason = False
            sys.stdout.write(delta); sys.stdout.flush(); self._in_text = True
    def reasoning(self, delta):
        if self.verbose and self.stream_text:
            sys.stderr.write(dim(delta)); sys.stderr.flush(); self._in_reason = True
    def end_text(self):
        if self._in_text or self._in_reason: sys.stdout.write("\n"); sys.stdout.flush()
        self._in_text = self._in_reason = False
    def status(self, msg):
        if self.verbose: eprint(dim(msg))
    def warn(self, msg): eprint(yellow("! " + msg))
    def tool_call(self, name, args):
        self.end_text()
        if self.verbose: eprint(cyan(f"{BULLET} {name}") + " " + dim(preview(name, args)))
    def tool_result(self, name, text, ok):
        if not self.verbose: return
        lines = (text or "").strip().splitlines()
        for ln in lines[:4]: eprint((dim if ok else red)("    " + clip(ln, 160)))
        if len(lines) > 4: eprint(dim(f"    ... (+{len(lines)-4} more lines)"))
    def diff_line(self, line, kind="ctx"):
        if not self.verbose: return
        if kind == "add": eprint(green("      " + line))
        elif kind == "del": eprint(red("      " + line))
        elif kind == "meta": eprint(cyan("      " + line))
        else: eprint(dim("      " + line))
    def confirm(self, question, detail=""):
        self.end_text(); eprint(yellow("? " + question))
        if detail: eprint(dim("  " + clip(detail, 400)))
        try: ans = input(yellow("  Allow? [y/N/a=always this session] ")).strip().lower()
        except (EOFError, KeyboardInterrupt): return False
        if ans == "a": return "always"
        return ans in ("y", "yes")
    def ask(self, question):
        self.end_text(); eprint(magenta("? " + question))
        try: return input(magenta("  > "))
        except (EOFError, KeyboardInterrupt): return None

class QuietUI(BaseUI):
    def __init__(self, verbose=True, stream_text=False): self.verbose = verbose; self.stream_text = stream_text
    def text(self, delta):
        if self.stream_text: sys.stdout.write(delta); sys.stdout.flush()
    def status(self, msg):
        if self.verbose: eprint(dim(msg))
    def warn(self, msg): eprint(yellow("! " + msg))
    def tool_call(self, name, args):
        if self.verbose: eprint(cyan(f"{BULLET} {name}") + " " + dim(preview(name, args)))
    def tool_result(self, name, text, ok):
        if self.verbose:
            first = (text or "").strip().splitlines()[:1]
            if first: eprint((dim if ok else red)("    " + clip(first[0], 160)))
    def diff_line(self, line, kind="ctx"):
        if not self.verbose: return
        if kind == "add": eprint(green("      " + line))
        elif kind == "del": eprint(red("      " + line))
        elif kind == "meta": eprint(cyan("      " + line))
        else: eprint(dim("      " + line))

class EventUI(BaseUI):
    def __init__(self, sink=None): self.sink = sink or (lambda ev: None); self.events = []
    def _emit(self, ev): self.events.append(ev); self.sink(ev)
    def text(self, delta): self._emit({"type":"text","delta":delta})
    def reasoning(self, delta): self._emit({"type":"reasoning","delta":delta})
    def status(self, msg): self._emit({"type":"status","message":msg})
    def warn(self, msg): self._emit({"type":"warning","message":msg})
    def tool_call(self, name, args): self._emit({"type":"tool_call","name":name,"arguments":args})
    def tool_result(self, name, text, ok): self._emit({"type":"tool_result","name":name,"ok":ok,"output":clip(text,4000)})
    def diff_line(self, line, kind="ctx"): self._emit({"type":"diff","kind":kind,"line":line})

class MCPError(Exception): pass

def _strip_titles(schema):
    if isinstance(schema, dict): return {k: _strip_titles(v) for k, v in schema.items() if k != "title"}
    if isinstance(schema, list): return [_strip_titles(x) for x in schema]
    return schema

# =============================================================================
# === FIX 2: schema hardening for tool arguments ===
# =============================================================================
_PATH_KEYS = {"path","file","filename","src","dst","dst_path","src_path","target","source",
              "dest","destination","directory","dir","folder","workdir","cwd"}
_URL_KEYS  = {"url","uri","endpoint","href"}
_QUERY_KEYS = {"query","q","search","term","text_query"}
_CMD_KEYS  = {"command","cmd","shell","script","code"}

def _harden(schema):
    if not isinstance(schema, dict): return schema
    props = schema.get("properties")
    if not isinstance(props, dict): return schema
    for k, spec in props.items():
        if not isinstance(spec, dict): continue
        t = spec.get("type")
        if isinstance(t, list):
            non_null = [x for x in t if x != "null"]
            t = non_null[0] if len(non_null) == 1 else None
        if t != "string": continue
        d = (spec.get("description") or "").lower()
        k_low = k.lower()
        if k_low in _PATH_KEYS or "path" in d or "filename" in d:
            spec["description"] = ("REQUIRED absolute POSIX path string, e.g. "
                                   "'/workspace/project/main.py'. NEVER a number, "
                                   "NEVER -1, NEVER null.")
            spec.setdefault("minLength", 1)
        elif k_low in _URL_KEYS or "url" in d:
            spec["description"] = "REQUIRED https:// URL string. NEVER a number, NEVER -1, NEVER null."
            spec.setdefault("minLength", 1)
        elif k_low in _QUERY_KEYS or "query" in d or "search" in d:
            spec["description"] = "REQUIRED human-readable query string. NEVER a number, NEVER -1, NEVER null."
            spec.setdefault("minLength", 1)
        elif k_low in _CMD_KEYS or "command" in d:
            spec["description"] = "REQUIRED shell/script command string. NEVER a number, NEVER -1, NEVER null."
            spec.setdefault("minLength", 1)
        else:
            if k in (schema.get("required") or []):
                spec.setdefault("minLength", 0)
    return schema

# =============================================================================
# === FIX 3: argument coercion / placeholder dropping ===
# =============================================================================
_PLACEHOLDERS = {"-1","-99","-999","-9999","null","none","undefined","nil",
                 "n/a","na","nan","?", "path","file","url","query","command","",
                 "0","0.0"}

def _example_args(schema):
    props = schema.get("properties", {}) if isinstance(schema, dict) else {}
    ex = {}
    for k, spec in props.items():
        if not isinstance(spec, dict): continue
        t = spec.get("type")
        if isinstance(t, list):
            t = next((x for x in t if x != "null"), "string")
        if "enum" in spec and isinstance(spec["enum"], list) and spec["enum"]:
            ex[k] = spec["enum"][0]; continue
        k_low = k.lower()
        d = (spec.get("description") or "").lower()
        if t == "string":
            if k_low in _PATH_KEYS or "path" in d:
                ex[k] = "/workspace/example.txt"
            elif k_low in _URL_KEYS or "url" in d:
                ex[k] = "https://example.com"
            elif k_low in _CMD_KEYS or "command" in d:
                ex[k] = "ls -la /workspace"
            elif k_low in _QUERY_KEYS or "query" in d:
                ex[k] = "vanguard agent tutorial"
            else:
                ex[k] = "example"
        elif t == "integer": ex[k] = 1
        elif t == "number":  ex[k] = 1.0
        elif t == "boolean": ex[k] = True
        elif t == "array":   ex[k] = []
        elif t == "object":  ex[k] = {}
    req = schema.get("required") or []
    if req:
        return {k: ex[k] for k in req if k in ex}
    return ex

def coerce_args(schema, args):
    repairs = []
    if not isinstance(args, dict): return args, repairs
    props = schema.get("properties", {}) if isinstance(schema, dict) else {}
    fixed = dict(args)
    for key, spec in props.items():
        if key not in fixed or not isinstance(spec, dict): continue
        val = fixed[key]
        t = spec.get("type")
        if isinstance(t, list):
            t = next((x for x in t if x != "null"), "string")
        if t == "string" and isinstance(val, (int, float)) and not isinstance(val, bool):
            fixed[key] = str(val)
            repairs.append(f"{key}: number {val!r} -> string {fixed[key]!r}")
            val = fixed[key]
        if t == "string" and isinstance(val, str):
            s = val.strip().lower()
            if s in _PLACEHOLDERS or (s.startswith("-") and s[1:].isdigit()):
                del fixed[key]
                repairs.append(f"{key}: dropped placeholder {val!r}")
                continue
        if t == "integer" and isinstance(val, str) and val.lstrip("-").isdigit():
            fixed[key] = int(val)
            repairs.append(f"{key}: string {val!r} -> int {fixed[key]!r}")
        if t == "boolean" and isinstance(val, str):
            if val.lower() in ("true","yes","1"):  fixed[key] = True;  repairs.append(f"{key}: -> True")
            elif val.lower() in ("false","no","0"): fixed[key] = False; repairs.append(f"{key}: -> False")
    return fixed, repairs

class MCPServer:
    def __init__(self, name, cfg):
        self.name = name; self.cfg = cfg; self.proc = None; self.tools = []; self.error = ""
        self._id = 0; self._pending = {}; self._wlock = threading.Lock(); self._idlock = threading.Lock()
        self._alive = False; self._errlog = None
    def start(self):
        cmd = [self.cfg["command"]] + [str(a) for a in self.cfg.get("args", [])]
        env = dict(os.environ); env.update({k: str(v) for k, v in (self.cfg.get("env") or {}).items()})
        self._errlog = open(os.path.join(STATE_DIR, "logs", f"mcp-{self.name}.log"), "ab")
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._errlog,
                                     cwd=self.cfg.get("cwd") or ROOT, env=env, text=True, encoding="utf-8",
                                     errors="replace", bufsize=1, start_new_session=True)
        self._alive = True; threading.Thread(target=self._reader, daemon=True).start()
        timeout = float(self.cfg.get("timeout_ms", 60000)) / 1000.0
        self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "vanguard-agent", "version": VERSION}}, timeout)
        self.notify("notifications/initialized")
        self.tools = self._list_tools(timeout)
    def close(self):
        try:
            if self.proc and self.proc.poll() is None:
                try: self.proc.stdin.close()
                except Exception: pass
                try: self.proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    os.killpg(self.proc.pid, signal.SIGTERM)
                    try: self.proc.wait(timeout=2)
                    except subprocess.TimeoutExpired: os.killpg(self.proc.pid, signal.SIGKILL)
        except Exception: pass
    @property
    def alive(self): return self._alive and self.proc is not None and self.proc.poll() is None
    def _reader(self):
        try:
            for line in self.proc.stdout:
                line = line.strip()
                if not line: continue
                try: msg = json.loads(line)
                except ValueError: continue
                mid = msg.get("id")
                if "method" in msg:
                    if mid is not None: self._server_request(msg)
                    continue
                slot = self._pending.pop(mid, None)
                if slot: slot["msg"] = msg; slot["ev"].set()
        except Exception: pass
        finally:
            self._alive = False
            for slot in list(self._pending.values()): slot["ev"].set()
    def _send(self, obj):
        try:
            with self._wlock:
                self.proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n"); self.proc.stdin.flush()
        except (BrokenPipeError, ValueError, OSError) as e: raise MCPError(f"{self.name}: connection lost ({e})")
    def _server_request(self, msg):
        if msg.get("method") == "ping": self._send({"jsonrpc":"2.0","id":msg["id"],"result":{}})
        else: self._send({"jsonrpc":"2.0","id":msg["id"],"error":{"code":-32601,"message":"Method not supported"}})
    def notify(self, method, params=None):
        msg = {"jsonrpc":"2.0","method":method}
        if params is not None: msg["params"] = params
        self._send(msg)
    def request(self, method, params, timeout=120.0):
        with self._idlock: self._id += 1; mid = self._id
        slot = {"ev": threading.Event(), "msg": None}; self._pending[mid] = slot
        self._send({"jsonrpc":"2.0","id":mid,"method":method,"params":params})
        if not slot["ev"].wait(timeout): self._pending.pop(mid, None); raise MCPError(f"{self.name}: {method} timeout")
        msg = slot["msg"]
        if msg is None: raise MCPError(f"{self.name}: exited")
        if "error" in msg: raise MCPError(f"{self.name}: {msg['error'].get('message', msg['error'])}")
        return msg.get("result") or {}
    def _list_tools(self, timeout):
        tools, cursor = [], None
        for _ in range(20):
            res = self.request("tools/list", {"cursor": cursor} if cursor else {}, timeout)
            tools.extend(res.get("tools", []))
            cursor = res.get("nextCursor")
            if not cursor: break
        return tools
    def call_tool(self, tool_name, args, timeout=120.0):
        if not self.alive: self.close(); self.start()
        res = self.request("tools/call", {"name": tool_name, "arguments": args}, timeout)
        parts = []
        for c in res.get("content") or []:
            if c.get("type") == "text": parts.append(c.get("text", ""))
            elif c.get("type") == "image": parts.append("[image omitted]")
            else: parts.append(clip(json.dumps(c, ensure_ascii=False), 500))
        text = "\n".join(parts)
        if not text and res.get("structuredContent") is not None: text = json.dumps(res["structuredContent"], ensure_ascii=False)
        return text, bool(res.get("isError"))

class MCPHub:
    def __init__(self, config_path=MCP_CONFIG, only=None):
        self.servers = {}; self.errors = {}; self.config_path = config_path; self.only = only
    def load(self):
        try:
            with open(self.config_path, "r", encoding="utf-8") as f: cfg = json.load(f).get("mcpServers", {})
        except (OSError, ValueError) as e: self.errors["config"] = str(e); return self
        threads = []
        def boot(name, sc):
            srv = MCPServer(name, sc)
            try: srv.start(); self.servers[name] = srv
            except Exception as e: srv.close(); self.errors[name] = str(e)
        for name, sc in cfg.items():
            if self.only and name not in self.only: continue
            if not sc.get("command"): continue
            t = threading.Thread(target=boot, args=(name, sc), daemon=True); t.start(); threads.append(t)
        for t in threads: t.join()
        atexit.register(self.close); return self
    def close(self):
        for s in self.servers.values(): s.close()
    def tool_defs(self):
        out = []
        for sname, srv in sorted(self.servers.items()):
            for t in srv.tools:
                raw_schema = t.get("inputSchema") or {"type":"object","properties":{}}
                schema = _harden(_strip_titles(raw_schema))
                out.append((f"{sname}_{t['name']}", sname, t["name"], t.get("description", ""), schema))
        return out

class LLMError(Exception):
    def __init__(self, message, status=0, kind=""): super().__init__(message); self.status = status; self.kind = kind

class LLM:
    def __init__(self, base=BASE_URL, key=API_KEY, model=MODEL):
        self.base = base; self.key = key; self.model = model; self.http = requests.Session()
        self.temperature = _env_float("AGENT_TEMP", "LLAMA_TEMP", "TEMP", default=0.7)
        self.top_p = float(os.environ.get("TOP_P", "0.90"))
        self.n_ctx = int(os.environ.get("CTX_SIZE", "131072"))
        self.totals = {"prompt":0, "completion":0, "calls":0}
        self.cancel = threading.Event()
    def headers(self):
        h = {"Content-Type":"application/json"}
        if self.key: h["Authorization"] = f"Bearer {self.key}"
        return h
    def health(self):
        try:
            r = self.http.get(self.base + "/health", headers=self.headers(), timeout=5)
            return r.status_code == 200, r.text.strip()[:200]
        except requests.RequestException as e: return False, f"{type(e).__name__}: {e}"
    def wait_ready(self, seconds=180):
        end = time.time() + seconds; last = ""
        while time.time() < end:
            ok, last = self.health()
            if ok: return True, last
            time.sleep(2)
        return False, last
    def props(self):
        try:
            r = self.http.get(self.base + "/props", headers=self.headers(), timeout=8)
            if r.status_code == 200: return r.json()
        except (requests.RequestException, ValueError): pass
        return {}
    def refresh_ctx(self):
        p = self.props(); n = ((p.get("default_generation_settings") or {}).get("n_ctx")) or 0
        if n: self.n_ctx = int(n)
        return self.n_ctx
    def chat(self, messages, tools=None, on_text=None, on_reasoning=None, max_tokens=None,
             temperature=None, stream=True, retries=3):
        payload = {"model": self.model, "messages": messages,
                   "temperature": self.temperature if temperature is None else temperature,
                   "top_p": self.top_p, "max_tokens": max_tokens or MAX_TOKENS,
                   "stream": bool(stream and not NO_STREAM)}
        if payload["stream"]: payload["stream_options"] = {"include_usage": True}
        if tools:
            payload["tools"] = tools; payload["tool_choice"] = "auto"
            payload["parallel_tool_calls"] = PARALLEL_TOOLS
        delay = 2
        for attempt in range(retries + 1):
            try: touch_activity(); return self._once(payload, on_text, on_reasoning)
            except LLMError as e:
                loading = e.status == 503 or "Loading model" in str(e)
                if (loading or e.status in (500,502,504)) and attempt < retries and e.kind != "context":
                    time.sleep(delay if not loading else 6); delay = min(delay * 2, 20); continue
                raise
            except (requests.ConnectionError, requests.Timeout) as e:
                if attempt < retries: time.sleep(delay); delay = min(delay * 2, 20); continue
                raise LLMError(f"cannot reach llama-server at {self.base}: {e}", kind="connect")
    def _once(self, payload, on_text, on_reasoning):
        self.cancel.clear()
        r = self.http.post(self.base + "/v1/chat/completions", headers=self.headers(), json=payload,
                           stream=payload["stream"], timeout=(10, 900))
        if r.status_code != 200:
            body = r.text[:800]; kind = "context" if ("exceed" in body and "context" in body) else ""
            if r.status_code == 401: raise LLMError("401 unauthorized", 401, "auth")
            raise LLMError(f"HTTP {r.status_code}: {body}", r.status_code, kind)
        content, reasoning, calls = [], [], {}
        finish, usage, timings, degenerate = None, None, None, False
        if not payload["stream"]:
            data = r.json(); ch = (data.get("choices") or [{}])[0]; msg = ch.get("message") or {}
            for i, tc in enumerate(msg.get("tool_calls") or []):
                fn = tc.get("function") or {}; args = fn.get("arguments", "")
                calls[i] = {"id": tc.get("id",""), "name": fn.get("name",""),
                            "arguments": args if isinstance(args,str) else json.dumps(args)}
            content = [msg.get("content") or ""]; reasoning = [msg.get("reasoning_content") or ""]
            finish, usage, timings = ch.get("finish_reason"), data.get("usage"), data.get("timings")
            if on_text and content[0]: on_text(content[0])
        else:
            since_check = 0
            try:
                for raw in r.iter_lines(decode_unicode=False):
                    if self.cancel.is_set(): break
                    if not raw: continue
                    line = raw.decode("utf-8", "replace")
                    if not line.startswith("data:"): continue
                    data = line[5:].strip()
                    if data == "[DONE]": break
                    try: obj = json.loads(data)
                    except ValueError: continue
                    if "error" in obj and not obj.get("choices"):
                        err = obj["error"]
                        raise LLMError(str(err.get("message", err)) if isinstance(err, dict) else str(err),
                                       int(err.get("code", 500)) if isinstance(err, dict) else 500)
                    if obj.get("usage"): usage = obj["usage"]
                    if obj.get("timings"): timings = obj["timings"]
                    for ch in obj.get("choices") or []:
                        delta = ch.get("delta") or {}
                        if delta.get("content"):
                            content.append(delta["content"]); since_check += len(delta["content"])
                            if on_text: on_text(delta["content"])
                        rc = delta.get("reasoning_content")
                        if rc:
                            reasoning.append(rc)
                            if on_reasoning: on_reasoning(rc)
                        for tc in delta.get("tool_calls") or []:
                            slot = calls.setdefault(tc.get("index", 0), {"id":"","name":"","arguments":""})
                            if tc.get("id"): slot["id"] = tc["id"]
                            fn = tc.get("function") or {}
                            if fn.get("name") and not slot["name"]: slot["name"] = fn["name"]
                            if fn.get("arguments") is not None:
                                a = fn["arguments"]; slot["arguments"] += a if isinstance(a, str) else json.dumps(a)
                        if ch.get("finish_reason"): finish = ch["finish_reason"]
                    if since_check >= 300 and not calls:
                        since_check = 0
                        if looks_degenerate("".join(content)[-2000:]): degenerate = True; break
            finally:
                r.close()
        if usage:
            self.totals["prompt"] += usage.get("prompt_tokens", 0)
            self.totals["completion"] += usage.get("completion_tokens", 0)
        self.totals["calls"] += 1
        text = "".join(content)
        if degenerate:
            text = (text[:-600] if len(text) > 1200 else text).rstrip() + "\n[generation stopped: runaway repetition detected]"
        return {"content": text, "reasoning": "".join(reasoning),
                "tool_calls": [calls[i] for i in sorted(calls)], "finish_reason": finish,
                "usage": usage, "timings": timings, "degenerate": degenerate}

PROTECTED_DIRS = {"/","/root","/home","/usr","/etc","/var","/bin","/sbin","/lib","/lib64","/opt",
                  "/workspace","/boot","/dev","/proc","/sys", os.path.expanduser("~")}
HARD_PATTERNS = [
    (r"\bmkfs(\.\w+)?\b", "formatting a filesystem"),
    (r"\bdd\b[^\n]*\bof=/dev/(sd|nvme|vd|hd|xvd|loop)", "writing raw data to a disk device"),
    (r">\s*/dev/(sd|nvme|vd|hd|xvd)\w*", "writing to a disk device"),
    (r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:", "fork bomb"),
    (r"(^|[;&|]\s*|\bsudo\s+)(shutdown|reboot|poweroff|halt)\b", "power control"),
    (r"\bchmod\s+-R\s+[0-7]{3,4}\s+/(\s|$)", "recursive chmod on /"),
    (r"\bchown\s+-R\s+\S+\s+/(\s|$)", "recursive chown on /"),
    (r"\bkill\s+(-\d+\s+|-\w+\s+)?1(\s|$)", "killing PID 1"),
]
DANGER_PATTERNS = [
    (r"\bgit\s+(push\b.*(--force|\s-f\b)|reset\s+--hard|clean\s+-\w*f|checkout\s+--\s)", "destructive git"),
    (r"(curl|wget)[^|;&\n]*\|\s*(sudo\s+)?(ba|z)?sh\b", "piping download into shell"),
    (r"\b(pkill|killall)\b.*\b(llama|vanguard)", "killing the model server"),
    (r"vanguard\.env|mcp-servers\.json|\.ssh/|id_rsa|\bHF_TOKEN\b|\bSERPER_API_KEY\b|\bVANGUARD_API_KEY\b", "touching credentials"),
    (r"\b(apt(-get)?\s+(remove|purge)|pip3?\s+uninstall)\b", "removing packages"),
    (r"\b(mkswap|fdisk|parted|wipefs|shred)\b", "disk-level tooling"),
    (r"\bvanguard\s+(stop|restart|update)\b", "controlling the model server"),
    (r"(>|\btee\s+(-a\s+)?)\s*/etc/", "writing system config"),
    (r"\b(chmod|chown)\s+-R\b", "recursive permission change"),
]
SAFE_RM_NAMES = {"build","dist","__pycache__","node_modules",".pytest_cache",".mypy_cache",".cache",".scratch"}

def _segments(cmd): return [s for s in re.split(r"&&|\|\||;|\||\n", cmd) if s.strip()]
def _tokens(seg):
    try: toks = shlex.split(seg)
    except ValueError: toks = seg.split()
    while toks and (toks[0] in ("sudo","nohup","time","env") or re.match(r"^\w+=", toks[0])): toks = toks[1:]
    return toks
def _rm_info(cmd):
    out = []
    for seg in _segments(cmd):
        toks = _tokens(seg)
        if toks and toks[0] == "rm":
            flags = "".join(t.lstrip("-") for t in toks[1:] if t.startswith("-") and not t.startswith("--"))
            rec = ("r" in flags.lower()) or ("--recursive" in toks)
            out.append((rec, [t for t in toks[1:] if not t.startswith("-")]))
    return out
def hard_block(cmd):
    for pat, why in HARD_PATTERNS:
        if re.search(pat, cmd): return why
    for rec, targets in _rm_info(cmd):
        if not rec: continue
        for t in targets:
            t2 = os.path.expandvars(os.path.expanduser(t))
            if t2.endswith("/*"): t2 = t2[:-2] or "/"
            t2 = os.path.normpath(t2) if t2 else t2
            if t2 in PROTECTED_DIRS: return f"recursive delete of protected path {t}"
    return None
def dangerous(cmd, cwd):
    for pat, why in DANGER_PATTERNS:
        if re.search(pat, cmd): return why
    for rec, targets in _rm_info(cmd):
        if not rec: continue
        for t in targets:
            t2 = os.path.normpath(os.path.join(cwd, os.path.expanduser(t)))
            if t2.startswith("/tmp/") or os.path.basename(t2) in SAFE_RM_NAMES: continue
            return f"recursive delete ({t})"
    return None
def path_in_roots(path, cwd):
    for r in (ROOT, "/tmp", cwd):
        r = r.rstrip("/")
        if path == r or path.startswith(r + "/"): return True
    return False

PROTECTED_FILES = [os.path.join(ROOT, "vanguard.env"), MCP_CONFIG, os.path.join(CONFIG_DIR, "launch.env")]
PROTECTED_PREFIXES = ("/etc/","/usr/","/bin/","/sbin/","/lib","/boot/","/root/.ssh","/proc/","/sys/","/dev/")

class Tool:
    def __init__(self, name, description, parameters, fn, group="core", mutating=False):
        self.name, self.description, self.parameters = name, description, parameters
        self.fn, self.group, self.mutating = fn, group, mutating
    def schema(self):
        return {"type":"function","function":{"name":self.name,"description":self.description,"parameters":self.parameters}}

def _obj(props, required=None):
    o = {"type":"object","properties":props}
    if required: o["required"] = required
    return _harden(o)

def _s(d): return {"type":"string","description":d}
def _i(d): return {"type":"integer","description":d}
def _b(d): return {"type":"boolean","description":d}

# =============================================================================
# === FIX 4: instructive validate_args with concrete example ===
# =============================================================================
def validate_args(schema, args, tool_name=""):
    if isinstance(args, str):
        try: args = json.loads(args) if args.strip() else {}
        except ValueError:
            example = json.dumps(_example_args(schema))
            return None, (f"Tool '{tool_name}' arguments were not valid JSON. "
                          f"Re-emit as an object like: {example}")
    if not isinstance(args, dict):
        return None, f"Tool '{tool_name}' arguments must be a JSON object, got {type(args).__name__}"

    args, repairs = coerce_args(schema, args)

    example = json.dumps(_example_args(schema))
    try:
        from jsonschema import Draft7Validator
        err = next(iter(Draft7Validator(schema).iter_errors(args)), None)
        if err is not None:
            path = ".".join(map(str, err.path)) or "<root>"
            note = (" [repairs applied: " + "; ".join(repairs) + "]") if repairs else ""
            return None, (f"Tool '{tool_name}' call rejected at {path}: {err.message}.{note} "
                          f"Provide every required field with the correct JSON type. "
                          f"A valid call looks like: {tool_name}({example})")
    except Exception:
        props = schema.get("properties", {}); out = {}
        for k, v in args.items():
            if k not in props: continue
            t = props[k].get("type")
            if isinstance(t, list): t = next((x for x in t if x != "null"), None)
            ok = ((t == "string" and isinstance(v, str)) or
                  (t == "integer" and isinstance(v, int) and not isinstance(v, bool)) or
                  (t == "number"  and isinstance(v, (int, float)) and not isinstance(v, bool)) or
                  (t == "boolean" and isinstance(v, bool)) or
                  (t == "array"   and isinstance(v, list)) or
                  (t == "object"  and isinstance(v, dict)))
            if not ok:
                return None, (f"Tool '{tool_name}' argument '{k}' must be {t}, got "
                              f"{type(v).__name__} {v!r}. Example: {tool_name}({example})")
            out[k] = v
        missing = [r for r in schema.get("required", []) if r not in out]
        if missing:
            return None, (f"Tool '{tool_name}' missing required argument(s): {', '.join(missing)}. "
                          f"Example: {tool_name}({example})")
        return out, None
    return args, None

class Ctx:
    def __init__(self, ui, mode="auto", cwd=WORKSPACE):
        self.ui = ui; self.mode = mode; self.cwd = cwd
        self.always_allow = set(); self.agent = None; self.depth = 0
        self.edits = []; self.session_id = now_ts()

class Toolbox:
    PLAN_OK = {"memory_todo","ask_user"}
    def __init__(self, ctx): self.ctx = ctx; self.tools = {}
    def add(self, tool): self.tools[tool.name] = tool
    def select(self, groups=None, exclude=(), readonly=False):
        out = []
        for t in self.tools.values():
            if t.name in exclude: continue
            if groups and "all" not in groups and t.group not in groups: continue
            if readonly and t.mutating: continue
            out.append(t)
        return out
    def execute(self, name, args, allowed=None):
        t = self.tools.get(name)
        if t is None or (allowed is not None and name not in allowed):
            close = difflib.get_close_matches(name, list(allowed if allowed is not None else self.tools), n=3)
            hint = f" Did you mean: {', '.join(close)}?" if close else ""
            return f"ERROR: unknown tool '{name}'.{hint}", False
        if self.ctx.mode == "plan" and t.mutating and name not in self.PLAN_OK:
            return f"ERROR: '{name}' is disabled in plan mode.", False
        clean, err = validate_args(t.parameters, args, tool_name=name)
        if err: return f"ERROR: {err}", False
        try: text = str(t.fn(**clean))
        except KeyboardInterrupt: raise
        except MCPError as e: return f"ERROR: {e}", False
        except TypeError as e: return f"ERROR: bad arguments for {name}: {e}", False
        except Exception as e: return f"ERROR: {type(e).__name__}: {e}", False
        ok = not text.startswith(("ERROR","DENIED"))
        return text, ok

class LocalTools:
    def __init__(self, ctx, toolbox):
        self.ctx = ctx; self.tb = toolbox; self._procs = {}
        self._jobs_file = os.path.join(STATE_DIR, "jobs", "jobs.json")
    def resolve(self, p):
        p = os.path.expanduser(str(p))
        if not os.path.isabs(p): p = os.path.join(self.ctx.cwd, p)
        return os.path.normpath(p)
    def gate(self, category, question, detail="", needed=True):
        ctx = self.ctx
        if not needed or ctx.mode == "yolo" or category in ctx.always_allow: return None
        if not ctx.ui.interactive:
            return f"DENIED: '{question}' needs approval but no user is attached (mode={ctx.mode})."
        ans = ctx.ui.confirm(question, detail)
        if ans == "always": ctx.always_allow.add(category); return None
        return None if ans else "DENIED by user."
    def check_write(self, path, action):
        if path.startswith(("/proc/","/sys/","/dev/")): return f"DENIED: refusing to write to {path}"
        protected = path in PROTECTED_FILES or path.startswith(PROTECTED_PREFIXES)
        needed = (self.ctx.mode == "ask") or protected or (self.ctx.mode == "auto" and not path_in_roots(path, self.ctx.cwd))
        return self.gate("write:" + ("protected" if protected else "outside" if needed else "any"),
                         f"{action} {path}", "protected or outside /workspace" if needed else "", needed)
    def backup(self, path):
        bpath = None
        if os.path.isfile(path):
            d = os.path.join(STATE_DIR, "backups", self.ctx.session_id); os.makedirs(d, exist_ok=True)
            bpath = os.path.join(d, f"{len(self.ctx.edits):04d}_{os.path.basename(path)}")
            try: shutil.copy2(path, bpath)
            except OSError: bpath = None
        self.ctx.edits.append((path, bpath))
    def undo(self):
        if not self.ctx.edits: return "Nothing to undo."
        path, bpath = self.ctx.edits.pop()
        try:
            if bpath and os.path.exists(bpath): shutil.copy2(bpath, path); return f"Restored {path} from backup."
            if os.path.exists(path): os.remove(path); return f"Removed {path}."
        except OSError as e: return f"Undo failed: {e}"
        return "Nothing to restore."
    def read_file(self, path, offset=1, limit=0, line_numbers=True):
        """Read a text file in FULL (no size limit). offset=1-based start line;
        limit=0 or omitted means the entire file; line_numbers toggles numbered output."""
        p = self.resolve(path)
        if os.path.isdir(p): return self.list_dir(p)
        if not os.path.exists(p): return f"ERROR: file not found: {p}"
        try:
            size = os.path.getsize(p)
            with open(p, "rb") as f: raw = f.read()
        except OSError as e: return f"ERROR: {e}"
        if b"\x00" in raw[:8192]: return f"ERROR: {p} looks binary ({size:,} bytes)."
        lines = raw.decode("utf-8", "replace").splitlines()
        offset = max(1, int(offset or 1)); limit = int(limit or 0)
        chunk = lines[offset - 1:] if limit <= 0 else lines[offset - 1: offset - 1 + limit]
        body = "\n".join(f"{offset + i:>6}\t{ln}" for i, ln in enumerate(chunk)) if line_numbers else "\n".join(chunk)
        end = offset - 1 + len(chunk)
        note = f"\n[lines {offset}-{end} of {len(lines)} | {size:,} bytes"
        note += f"; more remain — continue with offset={end + 1}]" if (limit > 0 and end < len(lines)) else " | full]"
        return (body or "(empty file)") + note
    def write_file(self, path, content, append=False):
        p = self.resolve(path); denied = self.check_write(p, "Write file")
        if denied: return denied
        try:
            os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
            existed = os.path.isfile(p); self.backup(p)
            with open(p, "a" if append else "w", encoding="utf-8") as f: f.write(content)
        except OSError as e: return f"ERROR: {e}"
        try:
            ui = getattr(self.ctx, "ui", None)
            if ui is not None and getattr(ui, "verbose", True) and content:
                lines = content.splitlines()
                for ln in lines[:6]: ui.diff_line("+ " + ln, "add")
                if len(lines) > 12:
                    ui.diff_line(f"...[{len(lines)-12} lines omitted]...", "meta")
                    for ln in lines[-6:]: ui.diff_line("+ " + ln, "add")
        except Exception: pass
        n = content.count("\n") + (0 if content.endswith("\n") or not content else 1)
        return f"{'Appended to' if append else ('Overwrote' if existed else 'Created')} {p} ({len(content)} bytes, {n} lines)"
    def edit_file(self, path, old="", new="", replace_all=False, regex=False, edits_json="",
                  start_line=0, end_line=0, insert_at=0, delete_lines=""):
        """Multi-mode file editor (no size limit)."""
        p = self.resolve(path)
        if not os.path.isfile(p): return f"ERROR: file not found: {p}"
        try:
            with open(p, "r", encoding="utf-8") as f: original = f.read()
        except (OSError, UnicodeDecodeError) as e: return f"ERROR: cannot read {p}: {e}"
        text = original; ops_done = []
        def apply_replace(src, old_s, new_s, all_flag, use_re):
            if not old_s: return src, 0, "empty old"
            if use_re:
                flags = re.MULTILINE
                try: rx = re.compile(old_s, flags)
                except re.error as e: return src, 0, f"bad regex: {e}"
                if all_flag: updated, n = rx.subn(new_s, src)
                else: updated, n = rx.subn(new_s, src, count=1)
                return updated, n, None
            n = src.count(old_s)
            if n == 0:
                hint = ""; norm = re.sub(r"\s+", " ", old_s).strip()
                if norm and norm in re.sub(r"\s+", " ", src): hint = " whitespace/indentation differs"
                return src, 0, f"not found{hint}"
            if n > 1 and not all_flag: return src, 0, f"appears {n} times (set replace_all=true)"
            updated = src.replace(old_s, new_s) if all_flag else src.replace(old_s, new_s, 1)
            return updated, (n if all_flag else 1), None
        if edits_json and str(edits_json).strip():
            try:
                edits = json.loads(edits_json) if isinstance(edits_json, str) else edits_json
                if not isinstance(edits, list): return "ERROR: edits_json must be a JSON array"
            except ValueError as e: return f"ERROR: invalid edits_json: {e}"
            for i, ed in enumerate(edits):
                if not isinstance(ed, dict): return f"ERROR: edits_json[{i}] is not an object"
                text, n, err = apply_replace(text, ed.get("old",""), ed.get("new",""),
                                             bool(ed.get("replace_all", False)), bool(ed.get("regex", False)))
                if err: return f"ERROR: edit[{i}] failed: {err}"
                ops_done.append(f"replace[{i}] x{n}")
        elif delete_lines and str(delete_lines).strip():
            lines = text.splitlines(keepends=True) or [text]; kill = set()
            for part in str(delete_lines).split(","):
                part = part.strip()
                if not part: continue
                if "-" in part:
                    a, b = part.split("-", 1)
                    try: lo, hi = int(a), int(b)
                    except ValueError: return f"ERROR: bad range {part!r}"
                    for ln in range(lo, hi + 1): kill.add(ln)
                else:
                    try: kill.add(int(part))
                    except ValueError: return f"ERROR: bad entry {part!r}"
            text = "".join(ln for i, ln in enumerate(lines, 1) if i not in kill)
            ops_done.append(f"deleted {len(kill)} line(s)")
        elif int(start_line or 0) > 0:
            lines = text.splitlines(keepends=True); lo = max(1, int(start_line)); hi = max(lo, int(end_line or start_line))
            if lo > len(lines) + 1: return "ERROR: start_line past end"
            repl = new if new.endswith("\n") or new == "" else new + ("\n" if text.endswith("\n") or "\n" in text else "")
            text = "".join(lines[:lo-1]) + repl + "".join(lines[hi:])
            ops_done.append(f"replaced lines {lo}-{min(hi, len(lines))}")
        elif int(insert_at or 0) > 0:
            lines = text.splitlines(keepends=True); at = max(1, int(insert_at))
            block = new if new.endswith("\n") or new == "" else new + "\n"
            text = "".join(lines[:at-1]) + block + "".join(lines[at-1:])
            ops_done.append(f"inserted at line {at}")
        elif old:
            text, n, err = apply_replace(text, old, new, replace_all, regex)
            if err: return f"ERROR: {err} in {p}"
            ops_done.append(f"replace x{n}" + (" (regex)" if regex else ""))
        else:
            return "ERROR: specify old+new, edits_json, start_line+new, insert_at+new, or delete_lines."
        if text == original: return f"No changes applied to {p}."
        denied = self.check_write(p, "Edit file")
        if denied: return denied
        self.backup(p)
        with open(p, "w", encoding="utf-8") as f: f.write(text)
        diff = list(difflib.unified_diff(original.splitlines(), text.splitlines(), "before", "after", lineterm="", n=2))
        try:
            ui = getattr(self.ctx, "ui", None)
            if ui is not None and getattr(ui, "verbose", True):
                for ln in diff[:400]:
                    if ln.startswith(("+++", "---", "@@")): ui.diff_line(ln, "meta")
                    elif ln.startswith("+"): ui.diff_line(ln, "add")
                    elif ln.startswith("-"): ui.diff_line(ln, "del")
                    else: ui.diff_line(ln, "ctx")
                if len(diff) > 400: ui.status(f"      ...(+{len(diff)-400} more diff lines)")
        except Exception: pass
        summary = f"Edited {p} ({', '.join(ops_done)})."
        return summary + "\n" + "\n".join(diff[:80]) + (f"\n...[{len(diff)-80} more diff lines]" if len(diff) > 80 else "")
    def list_dir(self, path=".", depth=1):
        p = self.resolve(path)
        if not os.path.isdir(p): return f"ERROR: not a directory: {p}"
        depth = max(1, min(int(depth), 8)); out, count = [], 0
        def walk(d, level):
            nonlocal count
            try: names = sorted(os.listdir(d), key=lambda n: (not os.path.isdir(os.path.join(d, n)), n.lower()))
            except OSError as e: out.append(f"{'  ' * level}[{e}]"); return
            for n in names:
                if count >= 5000: return
                fp = os.path.join(d, n); isdir = os.path.isdir(fp); count += 1
                if isdir:
                    out.append(f"{'  ' * level}{n}/")
                    if level + 1 < depth and n not in SKIP_DIRS: walk(fp, level + 1)
                else:
                    try: sz = os.path.getsize(fp)
                    except OSError: sz = 0
                    out.append(f"{'  ' * level}{n}  ({sz:,} B)")
        walk(p, 0)
        return f"{p}\n" + ("\n".join(out) if out else "(empty)") + ("\n[listing capped at 5000 entries]" if count >= 5000 else "")
    def glob(self, pattern, path="."):
        import glob as _g
        base = self.resolve(path)
        hits = _g.glob(os.path.join(base, pattern), recursive=True)
        hits = [h for h in hits if not any(part in SKIP_DIRS for part in h.split(os.sep))]
        hits.sort(key=lambda h: -os.path.getmtime(h) if os.path.exists(h) else 0)
        return "\n".join(hits[:200]) + (f"\n[+{len(hits)-200} more]" if len(hits) > 200 else "") if hits else "No matches."
    def grep(self, pattern, path=".", glob="", ignore_case=False, context=0, max_results=80):
        base = self.resolve(path)
        try: rx = re.compile(pattern, re.I if ignore_case else 0)
        except re.error: rx = re.compile(re.escape(pattern), re.I if ignore_case else 0)
        context = max(0, min(int(context), 5)); max_results = max(1, min(int(max_results), 5000))
        files = [base] if os.path.isfile(base) else []
        if not files:
            for dp, dns, fns in os.walk(base):
                dns[:] = [d for d in dns if d not in SKIP_DIRS and not d.startswith(".")]
                for fn in fns:
                    if glob and not fnmatch.fnmatch(fn, glob): continue
                    files.append(os.path.join(dp, fn))
                if len(files) > 20000: break
        out, hits = [], 0
        for fp in files:
            try:
                if os.path.getsize(fp) > 2_000_000: continue
                with open(fp, "rb") as f: raw = f.read()
                if b"\x00" in raw[:2048]: continue
                lines = raw.decode("utf-8", "replace").splitlines()
            except OSError: continue
            for i, ln in enumerate(lines):
                if rx.search(ln):
                    hits += 1
                    lo, hi = max(0, i - context), min(len(lines), i + context + 1)
                    for j in range(lo, hi): out.append(f"{fp}:{j + 1}{':' if j == i else '-'} {clip(lines[j], 240)}")
                    if context: out.append("--")
                    if hits >= max_results: return "\n".join(out) + f"\n[stopped at {max_results}]"
        return "\n".join(out) if out else "No matches."
    def _env(self):
        keep = {x.strip() for x in os.environ.get("AGENT_BASH_KEEP_ENV", "").split(",") if x.strip()}
        env = {k: v for k, v in os.environ.items() if k in keep or not re.search(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD)", k, re.I)}
        env.setdefault("TERM", "dumb"); env["PAGER"] = "cat"; env["GIT_PAGER"] = "cat"; env["DEBIAN_FRONTEND"] = "noninteractive"
        return env
    def _shell_gate(self, command):
        why = hard_block(command)
        if why: return f"BLOCKED: refusing ({why})."
        danger = dangerous(command, self.ctx.cwd)
        needed = danger is not None or self.ctx.mode == "ask"
        return self.gate("bash:danger" if danger else "bash:any",
                         f"Run command{' (' + danger + ')' if danger else ''}", command, needed)
    def bash(self, command, timeout=120):
        if self.ctx.mode == "plan": return "ERROR: bash disabled in plan mode."
        denied = self._shell_gate(command)
        if denied: return denied
        timeout = max(1, min(int(timeout), 900))
        wrapped = command + '\n__vg_rc=$?\necho "__VG_CWD__:$PWD"\nexit $__vg_rc'
        t0 = time.time()
        proc = subprocess.Popen(["bash", "-c", wrapped], cwd=self.ctx.cwd, env=self._env(),
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        buf, size = [], [0]
        def pump():
            while True:
                data = proc.stdout.read(65536)
                if not data: break
                if size[0] < 3_000_000: buf.append(data); size[0] += len(data)
        th = threading.Thread(target=pump, daemon=True); th.start()
        timed_out = False
        try: proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired: timed_out = True; self._kill(proc)
        except BaseException: self._kill(proc); raise
        th.join(timeout=3)
        out = b"".join(buf).decode("utf-8", "replace")
        m = re.search(r"__VG_CWD__:(.*)\n?$", out)
        if m:
            out = out[:m.start()]; newcwd = m.group(1).strip()
            if newcwd and os.path.isdir(newcwd): self.ctx.cwd = newcwd
        dt = time.time() - t0
        head = (f"[TIMEOUT after {timeout}s]" if timed_out else f"[exit {proc.returncode} | {dt:.1f}s | cwd {self.ctx.cwd}]")
        body = head_tail(out.rstrip(), TOOL_OUTPUT_LIMIT) if TOOL_OUTPUT_LIMIT > 0 else out.rstrip()
        return head + "\n" + (body or "(no output)")
    @staticmethod
    def _kill(proc):
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try: os.killpg(proc.pid, sig)
            except (ProcessLookupError, PermissionError): return
            try: proc.wait(timeout=2); return
            except subprocess.TimeoutExpired: continue
    def _load_jobs(self):
        try:
            with open(self._jobs_file, "r", encoding="utf-8") as f: return json.load(f)
        except (OSError, ValueError): return {}
    def _save_jobs(self, jobs):
        with open(self._jobs_file, "w", encoding="utf-8") as f: json.dump(jobs, f, indent=1)
    @staticmethod
    def _pid_alive(pid):
        try:
            with open(f"/proc/{pid}/stat") as f: return f.read().rsplit(")", 1)[1].split()[0] != "Z"
        except (OSError, IndexError): return False
    def _job_state(self, jid, job):
        rc = job.get("rcfile")
        if rc and os.path.exists(rc):
            try: return f"exited({open(rc).read().strip()})"
            except OSError: return "exited"
        p = self._procs.get(jid)
        if p is not None and p.poll() is not None: return f"exited({p.returncode})"
        return "running" if self._pid_alive(job["pid"]) else "gone"
    def bg(self, action, command="", id="", lines=60):
        action = (action or "list").lower(); jobs = self._load_jobs()
        if action == "start":
            if self.ctx.mode == "plan": return "ERROR: bg disabled in plan mode."
            if not command.strip(): return "ERROR: command is required for action=start"
            denied = self._shell_gate(command)
            if denied: return denied
            jid = "j" + str(max([int(k[1:]) for k in jobs if k[1:].isdigit()] + [0]) + 1)
            log = os.path.join(STATE_DIR, "jobs", f"{jid}.log"); rcfile = os.path.join(STATE_DIR, "jobs", f"{jid}.rc")
            if os.path.exists(rcfile): os.remove(rcfile)
            logfh = open(log, "wb")
            p = subprocess.Popen(["bash", "-c", 'bash -c "$1"; echo $? > "$2"', "vg", command, rcfile],
                                 cwd=self.ctx.cwd, env=self._env(), stdin=subprocess.DEVNULL,
                                 stdout=logfh, stderr=subprocess.STDOUT, start_new_session=True)
            self._procs[jid] = p
            jobs[jid] = {"pid": p.pid, "cmd": command, "cwd": self.ctx.cwd, "start": time.time(), "log": log, "rcfile": rcfile}
            self._save_jobs(jobs); return f"Started {jid} (pid {p.pid}). Log: {log}"
        if action == "list":
            if not jobs: return "No background jobs."
            return "\n".join(f"{jid} {self._job_state(jid, j)} {int(time.time() - j['start'])}s  {clip(j['cmd'], 90)}" for jid, j in jobs.items())
        job = jobs.get(id)
        if not job: return f"ERROR: no such job '{id}'."
        if action == "read":
            try:
                with open(job["log"], "rb") as f:
                    f.seek(0, 2); size = f.tell(); f.seek(max(0, size - 200_000))
                    data = f.read().decode("utf-8", "replace")
            except OSError as e: return f"ERROR: {e}"
            tail = "\n".join(data.splitlines()[-max(1, min(int(lines), 400)):])
            return f"[{id} {self._job_state(id, job)}]\n" + (head_tail(redact(tail), TOOL_OUTPUT_LIMIT) if TOOL_OUTPUT_LIMIT > 0 else redact(tail))
        if action == "kill":
            try: os.killpg(job["pid"], signal.SIGTERM)
            except (ProcessLookupError, PermissionError): pass
            time.sleep(1); return f"Sent SIGTERM to {id}. State: {self._job_state(id, job)}"
        return "ERROR: action must be start, list, read or kill."
    def running_jobs(self):
        return [k for k, j in self._load_jobs().items() if self._job_state(k, j) == "running"]
    def _skills(self):
        d = os.path.join(CONFIG_DIR, "skills"); out = {}
        if os.path.isdir(d):
            for fn in sorted(os.listdir(d)):
                if not fn.endswith(".md"): continue
                name, desc, body = fn[:-3], "", ""
                try: text = open(os.path.join(d, fn), encoding="utf-8").read()
                except OSError: continue
                m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
                if m:
                    for ln in m.group(1).splitlines():
                        if ln.startswith("name:"): name = ln.split(":", 1)[1].strip()
                        elif ln.startswith("description:"): desc = ln.split(":", 1)[1].strip()
                    body = m.group(2).strip()
                else: body = text.strip()
                out[name] = (desc, body)
        return out
    def skill(self, action="list", name=""):
        skills = self._skills()
        if action == "read":
            if name not in skills: return f"ERROR: no skill '{name}'. Available: {', '.join(skills) or 'none'}"
            return skills[name][1]
        return "\n".join(f"- {n}: {d}" for n, (d, _b) in skills.items()) or "No skills installed."
    def ask_user(self, question):
        ans = self.ctx.ui.ask(question) if self.ctx.ui.interactive else None
        return f"User answered: {ans}" if ans is not None else "No user is available. Proceed with best judgment."
    def delegate(self, task, profile="research", max_steps=15):
        agent = self.ctx.agent
        if agent is None or self.ctx.depth >= 1: return "ERROR: sub-agents cannot delegate further."
        sub = agent.spawn_sub(profile, max(3, min(int(max_steps), 40)))
        res = sub.run(task)
        return f"[sub-agent '{profile}' finished in {res['steps']} steps]\n{res['final']}"

def register_local(tb):
    lt = LocalTools(tb.ctx, tb)
    add = lambda *a, **k: tb.add(Tool(*a, **k))
    add("read_file", "Read a text file in FULL (no size limit). offset=1-based start line; limit=0 means entire file.",
        _obj({"path": _s("File path"), "offset": _i("First line, default 1"),
              "limit": _i("Max lines; 0 or omit = entire file"),
              "line_numbers": _b("Prefix line numbers (default true)")}, ["path"]), lt.read_file, "fs")
    add("write_file", "Create or overwrite a file (parent dirs are created). Streams a green preview of first/last lines.",
        _obj({"path": _s("File path"), "content": _s("Full file content"),
              "append": _b("Append instead of overwrite")}, ["path","content"]), lt.write_file, "fs", True)
    add("edit_file",
        "Powerful file editor (no size limit, live diff). Modes: (1) old+new exact/regex; "
        "(2) edits_json multi-edit; (3) start_line+end_line+new; (4) insert_at+new; (5) delete_lines. Backs up for /undo.",
        _obj({"path": _s("File path"), "old": _s("Text or regex to find"), "new": _s("Replacement / insert / range content"),
              "replace_all": _b("Replace every match"), "regex": _b("Treat old as regex"),
              "edits_json": _s("JSON array of {old,new,replace_all?,regex?}"),
              "start_line": _i("1-based start line"), "end_line": _i("1-based end line (inclusive)"),
              "insert_at": _i("1-based line before which to insert"), "delete_lines": _s("'3' or '3-7' or '1,4,10-12'")}, ["path"]),
        lt.edit_file, "fs", True)
    add("list_dir", "List a directory. depth 1-8.",
        _obj({"path": _s("Directory, default cwd"), "depth": _i("Depth 1-8")}), lt.list_dir, "fs")
    add("glob", "Find files by glob pattern such as '**/*.py' (newest first).",
        _obj({"pattern": _s("Glob pattern"), "path": _s("Base directory")}, ["pattern"]), lt.glob, "fs")
    add("grep", "Regex search in files; returns path:line: text.",
        _obj({"pattern": _s("Regex"), "path": _s("File or directory"), "glob": _s("Filename filter e.g. *.py"),
              "ignore_case": _b("Case-insensitive"), "context": _i("Context lines 0-5"),
              "max_results": _i("Default 80, max 5000")}, ["pattern"]), lt.grep, "fs")
    add("bash", "Run a bash command; returns exit code and output. cwd persists. Non-interactive only.",
        _obj({"command": _s("Command line"), "timeout": _i("Seconds, default 120, max 900")}, ["command"]), lt.bash, "shell", True)
    add("bg", "Background processes. action: start | list | read | kill.",
        _obj({"action": _s("start|list|read|kill"), "command": _s("For start"),
              "id": _s("Job id e.g. j1"), "lines": _i("Tail lines for read")}, ["action"]), lt.bg, "shell", True)
    add("delegate", "Give a sub-task to a fresh sub-agent and get its report. "
                    "profile: research | deep_research | coder | browser | data | ops | critic | readonly.",
        _obj({"task": _s("Complete task description"),
              "profile": _s("research|deep_research|coder|browser|data|ops|critic|readonly"),
              "max_steps": _i("Default 20")}, ["task"]), lt.delegate, "agent")
    add("skill", "Playbooks. action: list | read (name).",
        _obj({"action": _s("list|read"), "name": _s("Skill name")}), lt.skill, "agent")
    add("ask_user", "Ask the human a short clarifying question (only when truly blocked).",
        _obj({"question": _s("Question")}, ["question"]), lt.ask_user, "agent")
    return lt

SERVER_GROUP = {
    "search":"web","rag":"rag","memory":"memory","code":"code","util":"util","local":"local",
    "web":"web","browser":"browser","control":"control","docs":"docs","data":"data","git":"git",
    "workspace":"workspace","verify":"verify","system":"system","orchestrator":"orchestrator",
    "router":"router","experience":"experience","planner":"planner"
}

# v5.4: names below are the FULL names as exposed by register_mcp (i.e. "<server>_<tool>").
# Mismatches were the source of tools not being marked read-only properly.
MCP_MUTATING = {
    # memory
    "memory_index_memory","memory_memory_delete","memory_todo",
    # code
    "code_run_python","code_install_package",
    # util
    "util_http_request",
    # local bridge
    "local_write_file","local_edit_file","local_bash","local_bg",
    # browser (server name 'browser' + tool name 'browser_<action>')
    "browser_browser_open","browser_browser_goto","browser_browser_click","browser_browser_type",
    "browser_browser_upload","browser_browser_select","browser_browser_press","browser_browser_scroll",
    "browser_browser_evaluate","browser_browser_download","browser_browser_close",
    # control
    "control_task_create","control_task_update","control_task_run",
    "control_schedule_create","control_schedule_cancel",
    "control_artifact_register","control_notify","control_knowledge_add",
    # docs
    "docs_archive_extract","docs_image_ocr",
    # git
    "git_git_checkout","git_git_branch_create","git_git_commit","git_git_stash",
    # workspace
    "workspace_make_dir","workspace_copy_file","workspace_move_file",
    "workspace_delete_path","workspace_archive_create",
    # verify
    "verify_verify_command",
    # orchestrator
    "orchestrator_mission_start","orchestrator_mission_cancel","orchestrator_mission_resume",
    "orchestrator_mission_checkpoint",
    # router
    "router_route_task","router_vision_analyze",
    # experience
    "experience_experience_record",
    # planner
    "planner_create_plan",
    # mega MCP — write/execute/mutate operations
    "mega_fs_write_file","mega_fs_append_file","mega_fs_patch_file","mega_fs_replace_regex",
    "mega_fs_delete","mega_fs_copy","mega_fs_move","mega_fs_mkdir","mega_fs_touch","mega_fs_write_json","mega_fs_chmod",
    "mega_archive_create_zip","mega_archive_extract_zip","mega_archive_create_tar","mega_archive_extract_tar",
    "mega_archive_gzip","mega_archive_gunzip",
    "mega_sys_process_kill","mega_sys_process_start","mega_git_branch_create","mega_git_checkout",
    "mega_git_commit","mega_git_stash","mega_git_fetch","mega_git_pull","mega_git_add","mega_git_revert_file",
    "mega_py_pip_install","mega_py_venv",
    "mega_docker_exec","mega_docker_start","mega_docker_stop","mega_docker_restart",
    "mega_sqlite_execute","mega_llama_props_set","mega_llama_slot_save","mega_llama_slot_restore",
    "mega_vanguard_restart_service","mega_note_save","mega_note_delete","mega_todo_add","mega_todo_done",
    "mega_todo_remove","mega_task_create","mega_schedule_add","mega_schedule_remove",
    "mega_artifact_register","mega_artifact_bundle",
}

def register_mcp(tb, hub, lt):
    worker_mode = os.environ.get("VANGUARD_WORKER_MODE") == "1"
    for full, sname, tname, desc, schema in hub.tool_defs():
        if worker_mode and sname in {"orchestrator","planner"}: continue
        def make(sname=sname, tname=tname, full=full):
            def fn(**args):
                if full == "code_run_python":
                    why = hard_block(args.get("code",""))
                    if why: return f"BLOCKED: refusing to run this code ({why})."
                timeout = 120
                if tname == "run_python": timeout = int(args.get("timeout", 60)) + 30
                elif tname in ("install_package","verify_command","task_run","web_research","deep_research_bundle",
                               "web_fetch","web_extract","browser_download","browser_evaluate",
                               "py_pip_install","py_unittest","net_trace_route","docker_exec"):
                    timeout = 900 if tname in ("install_package","py_pip_install","py_unittest") else 400
                text, is_err = hub.servers[sname].call_tool(tname, args, timeout)
                text = redact(text)
                return ("ERROR: " + text) if is_err else text
            return fn
        short = desc.strip()
        short = short if len(short) <= 700 else short[:700] + "..."
        tb.add(Tool(full, short, schema, make(), SERVER_GROUP.get(sname, "mcp"), full in MCP_MUTATING))

DEFAULT_SYSTEM = ("You are Vanguard Ultra, a persistent autonomous agent. Execute the user's task end-to-end. "
                  "Tool arguments MUST be valid JSON matching the schema exactly. NEVER turn paths, URLs, queries, filenames "
                  "or commands into numbers, hashes, IDs or coordinates. Prefer literal absolute POSIX paths under /workspace.")

SUMMARY_SYS = "You compress agent transcripts. Write a dense summary (max ~500 words) preserving: goal, decisions, files (absolute paths), commands, results, errors, TODO, facts."
SUB_INSTRUCTIONS = "## Sub-agent role\nYou are a sub-agent working on one delegated task with a fresh context. You cannot ask the user questions. Work autonomously, then reply with a concise report."
PLAN_INSTRUCTIONS = "## Mode: PLAN (read-only)\nYou may read, search and think, keep the todo list, but cannot change files or run commands. Produce a concrete step-by-step plan and stop."
LEAK_RX = re.compile(r"<\|?tool_call|tool_call\|?>|\"arguments\"\s*:\s*\{|^\s*call:\s*\w+\s*[{(]", re.M)
SUB_PROFILES = {
    "research": (["web","rag","memory","util","fs","docs","verify"], True),
    "deep_research": (["web","rag","memory","util","fs","docs","verify","browser"], True),
    "coder": (["fs","shell","code","util","git","workspace","verify","docs"], False),
    "browser": (["web","browser","docs","workspace","verify","util"], False),
    "data": (["fs","data","docs","code","util","verify","workspace"], False),
    "ops": (["fs","shell","workspace","git","control","verify","util"], False),
    "critic": (["web","fs","docs","data","git","verify","util"], True),
    "readonly": (["fs","rag","memory","util","docs","data","git","verify"], True),
}

class SubUI(BaseUI):
    def __init__(self, parent): self.parent = parent; self.interactive = False; self.verbose = getattr(parent, "verbose", True)
    def tool_call(self, name, args):
        if self.verbose and not isinstance(self.parent, EventUI): eprint(dim("    " + BULLET + f" [sub] {name} ") + dim(preview(name, args, 90)))
        elif isinstance(self.parent, EventUI): self.parent.tool_call("sub:" + name, args)
    def tool_result(self, name, text, ok):
        if isinstance(self.parent, EventUI): self.parent.tool_result("sub:" + name, text, ok)
    def diff_line(self, line, kind="ctx"):
        try:
            if hasattr(self.parent, "diff_line"): self.parent.diff_line("[sub] " + line, kind)
        except Exception: pass

class Agent:
    def __init__(self, llm, toolbox, ctx, ui, hub=None, groups=None, max_steps=40, readonly=False,
                 exclude=(), system_extra="", is_sub=False):
        self.llm, self.tb, self.ctx, self.ui, self.hub = llm, toolbox, ctx, ui, hub
        self.groups = groups or ["all"]; self.max_steps = max_steps; self.readonly = readonly
        self.exclude = set(exclude); self.system_extra = system_extra; self.is_sub = is_sub
        self.messages = []; self.title = ""; self._recent = []
        self.stats = {"steps":0, "tool_calls":0, "compactions":0}; self.session_id = ctx.session_id
    def active_tools(self):
        excl = set(self.exclude)
        if self.is_sub: excl |= {"delegate","ask_user"}
        return self.tb.select(self.groups, excl, self.readonly)
    def tool_schemas(self): return [t.schema() for t in self.active_tools()]
    def build_system(self):
        parts = []
        try:
            with open(os.path.join(CONFIG_DIR, "system_prompt.md"), encoding="utf-8") as f: parts.append(f.read().strip())
        except OSError: parts.append(DEFAULT_SYSTEM)
        parts.append(f"## Environment\nDate: {time.strftime('%Y-%m-%d (%A)', time.gmtime())} UTC\nWorking directory: {self.ctx.cwd}\nWorkspace root: {ROOT}\nApproval mode: {self.ctx.mode}")
        if self.ctx.mode == "plan": parts.append(PLAN_INSTRUCTIONS)
        lt = getattr(self.tb, "lt", None)
        if lt and "skill" in {t.name for t in self.active_tools()}:
            skills = lt._skills()
            if skills: parts.append("## Skills\n" + "\n".join(f"- {n}: {d}" for n, (d, _x) in skills.items()))
        if self.system_extra: parts.append(self.system_extra)
        return "\n\n".join(parts)
    def reset(self): self.messages = [{"role":"system","content":self.build_system()}]; self._recent = []; self.title = ""
    def ensure_system(self):
        if not self.messages or self.messages[0].get("role") != "system": self.messages.insert(0, {"role":"system","content":self.build_system()})
    def refresh_system(self): self.ensure_system(); self.messages[0]["content"] = self.build_system()
    def spawn_sub(self, profile, max_steps):
        groups, readonly = SUB_PROFILES.get(profile, SUB_PROFILES["research"])
        sub = Agent(self.llm, self.tb, self.ctx, SubUI(self.ui), self.hub, groups, max_steps, readonly,
                    system_extra=SUB_INSTRUCTIONS, is_sub=True)
        orig = sub.run
        def run_with_depth(task):
            self.ctx.depth += 1
            try: return orig(task)
            finally: self.ctx.depth -= 1
        sub.run = run_with_depth; sub.reset(); return sub
    def ctx_tokens(self): return est_tokens(self.messages) + est_tokens(self.tool_schemas())
    def maybe_compact(self):
        if self.ctx_tokens() > 0.72 * self.llm.n_ctx: self.compact()
    def _prune_tool_outputs(self, keep_tail, limit=300):
        pruned = 0
        for m in self.messages[1:max(1, len(self.messages) - keep_tail)]:
            if m.get("role") == "tool" and len(m.get("content") or "") > limit + 200:
                n = len(m["content"]); m["content"] = m["content"][:limit] + f"\n...[older tool output trimmed: {n} chars]"; pruned += 1
        return pruned
    def _transcript(self, msgs):
        lines = []
        for m in msgs:
            role = m.get("role"); c = str(m.get("content") or "")
            if role == "assistant" and m.get("tool_calls"):
                calls = "; ".join(f"{tc['function']['name']}({clip(tc['function']['arguments'], 160)})" for tc in m["tool_calls"])
                lines.append(f"ASSISTANT called: {calls}" + (f"\nASSISTANT said: {clip(c, 600)}" if c.strip() else ""))
            elif role == "tool": lines.append(f"TOOL RESULT: {clip(c, 500)}")
            else: lines.append(f"{str(role).upper()}: {clip(c, 1500)}")
        return head_tail("\n".join(lines), 22000)
    def summarize(self, msgs):
        try:
            r = self.llm.chat([{"role":"system","content":SUMMARY_SYS},
                               {"role":"user","content":"Transcript to summarize:\n\n" + self._transcript(msgs)}],
                              tools=None, stream=False, max_tokens=1200, temperature=0.1)
            if r["content"].strip(): return r["content"].strip()
        except Exception as e: self.ui.warn(f"summary call failed ({e})")
        users = [clip(str(m.get("content")), 300) for m in msgs if m.get("role") == "user"]
        return "User requests: " + " | ".join(users[-6:])
    def compact(self, force=False):
        limit = self.llm.n_ctx; keep = 4 if force else 8
        n = self._prune_tool_outputs(keep)
        if not force and self.ctx_tokens() < 0.6 * limit:
            if n: self.ui.status(f"[context] trimmed {n} old tool outputs")
            return
        cut = len(self.messages) - (4 if force else 6)
        while cut > 1 and self.messages[cut].get("role") == "tool": cut -= 1
        if cut <= 1: self._prune_tool_outputs(2, 200); return
        self.ui.status(f"[context] compacting {cut-1} messages")
        summary = self.summarize(self.messages[1:cut])
        head, tail = self.messages[0], self.messages[cut:]
        note = "[Summary of earlier conversation - your own notes]\n" + summary
        if tail and tail[0].get("role") == "user":
            tail[0] = {"role":"user","content": note + "\n\n[Current message]\n" + str(tail[0].get("content"))}
            self.messages = [head] + tail
        else:
            self.messages = [head, {"role":"user","content": note + "\n\nContinue with the task."}] + tail
        self.stats["compactions"] += 1
    def session_path(self, sid=None): return os.path.join(STATE_DIR, "sessions", f"{sid or self.session_id}.json")
    def save(self):
        if self.is_sub or len(self.messages) < 2: return
        if not self.title:
            for m in self.messages:
                if m.get("role") == "user": self.title = clip(str(m.get("content")).replace("\n", " "), 70); break
        try:
            with open(self.session_path(), "w", encoding="utf-8") as f:
                f.write(redact(json.dumps({"id": self.session_id, "updated": time.time(), "cwd": self.ctx.cwd,
                                            "mode": self.ctx.mode, "title": self.title, "messages": self.messages}, ensure_ascii=False)))
        except OSError: pass
    def load(self, sid):
        if sid == "last":
            files = sorted((os.path.join(STATE_DIR, "sessions", f) for f in os.listdir(os.path.join(STATE_DIR, "sessions")) if f.endswith(".json")), key=os.path.getmtime)
            if not files: raise FileNotFoundError("no saved sessions")
            path = files[-1]
        else: path = self.session_path(sid)
        with open(path, encoding="utf-8") as f: data = json.load(f)
        self.session_id = self.ctx.session_id = data["id"]; self.messages = data["messages"]; self.title = data.get("title", "")
        if data.get("cwd") and os.path.isdir(data["cwd"]): self.ctx.cwd = data["cwd"]
        return data
    @staticmethod
    def list_sessions(n=12):
        d = os.path.join(STATE_DIR, "sessions"); rows = []
        for fn in os.listdir(d) if os.path.isdir(d) else []:
            if fn.endswith(".json"):
                p = os.path.join(d, fn)
                try:
                    with open(p, encoding="utf-8") as f: j = json.load(f)
                    rows.append((os.path.getmtime(p), j.get("id"), j.get("title",""), len(j.get("messages", []))))
                except (OSError, ValueError): pass
        rows.sort(reverse=True); return rows[:n]
    def run(self, user_text):
        self.ensure_system(); self.messages.append({"role":"user","content":user_text}); return self._loop()
    def _result(self, final, steps, **extra):
        r = {"final": final, "steps": steps, "tool_calls": self.stats["tool_calls"], "usage": dict(self.llm.totals), "session": self.session_id}
        r.update(extra); return r
    def _normalize_calls(self, calls):
        out = []
        for i, tc in enumerate(calls):
            cid = tc.get("id") or f"call_{int(time.time()*1000)%10**8}_{i}"; raw = tc.get("arguments") or "{}"
            try:
                args = json.loads(raw) if isinstance(raw, str) else raw
                if not isinstance(args, dict): raise ValueError("not an object")
                out.append({"id":cid, "name":tc.get("name",""), "args":args, "raw":json.dumps(args), "bad":None})
            except ValueError:
                out.append({"id":cid, "name":tc.get("name",""), "args":{}, "raw":"{}",
                            "bad": f"arguments were not valid JSON: {clip(str(raw), 200)}"})
        return out
    def _exec_call(self, call, allowed):
        name, args = call["name"], call["args"]; self.ui.tool_call(name, args)
        if call["bad"]: text, ok = f"ERROR: {call['bad']}. Re-issue with valid JSON.", False
        else: text, ok = self.tb.execute(name, args, allowed)
        text = redact(text)
        if TOOL_OUTPUT_LIMIT > 0 and len(text) > TOOL_OUTPUT_LIMIT: text = head_tail(text, TOOL_OUTPUT_LIMIT)
        self.ui.tool_result(name, text, ok); self.stats["tool_calls"] += 1
        sig = name + json.dumps(args, sort_keys=True); self._recent = (self._recent + [sig])[-8:]
        reps = self._recent.count(sig)
        if reps >= 3 and ok: text += f"\n[NOTE: identical call x{reps}. Its result will not change.]"
        return text, reps
    def _repair_pending(self, calls, done_ids, why):
        for c in calls:
            if c["id"] not in done_ids: self.messages.append({"role":"tool","tool_call_id":c["id"],"content":why})
    # === FIX 5: detect schema-validation failures and inject a corrective turn ===
    _SCHEMA_ERR_RX = re.compile(r"Tool '[^']+' call rejected|Tool '[^']+' missing required argument|Tool '[^']+' argument '[^']+' must be", re.I)
    def _is_schema_failure(self, text):
        return bool(text) and text.startswith("ERROR:") and bool(self._SCHEMA_ERR_RX.search(text))
    def _loop(self):
        ui, llm = self.ui, self.llm
        steps, empty, leaks, ctx_retries = 0, 0, 0, 0
        allowed = {t.name for t in self.active_tools()}
        while steps < self.max_steps:
            steps += 1; self.stats["steps"] += 1; self.maybe_compact()
            try: resp = llm.chat(self.messages, self.tool_schemas(), on_text=ui.text, on_reasoning=ui.reasoning)
            except LLMError as e:
                ui.end_text()
                if e.kind == "context" and ctx_retries < 2:
                    ctx_retries += 1; ui.warn("context window exceeded - compacting")
                    self.compact(force=True); self._prune_tool_outputs(0, 150); steps -= 1; continue
                ui.warn(str(e)); return self._result(f"[error] {e}", steps, error=str(e))
            except KeyboardInterrupt: ui.end_text(); return self._result("[interrupted]", steps, interrupted=True)
            ui.end_text()
            content, calls = resp["content"], self._normalize_calls(resp["tool_calls"])
            msg = {"role":"assistant","content":content or ""}
            if calls: msg["tool_calls"] = [{"id":c["id"],"type":"function","function":{"name":c["name"],"arguments":c["raw"]}} for c in calls]
            self.messages.append(msg)
            if not calls:
                if not content.strip() and empty < 2:
                    empty += 1; self.messages.append({"role":"user","content":"(empty reply - continue or finalize)"}); continue
                if LEAK_RX.search(content) and leaks < 2:
                    leaks += 1; ui.warn("model wrote tool call as text")
                    self.messages.append({"role":"user","content":"Your tool call was not parsed. Call via tool interface with valid JSON."}); continue
                self.save(); return self._result(content.strip(), steps)
            done = set(); schema_failures = 0
            try:
                for c in calls:
                    text, reps = self._exec_call(c, allowed)
                    self.messages.append({"role":"tool","tool_call_id":c["id"],"content":text}); done.add(c["id"])
                    if self._is_schema_failure(text): schema_failures += 1
                    if reps >= 6:
                        self._repair_pending(calls, done, "skipped"); self.save()
                        return self._result("Stopped: same tool call x6 without progress.", steps)
                if schema_failures:
                    self.messages.append({"role":"user","content":
                        "One or more of your tool calls failed schema validation. "
                        "Re-issue the failed call with every required field present and correctly typed. "
                        "Paths are strings like '/workspace/...'; URLs are https strings; queries are plain text. "
                        "NEVER use numbers, -1, null, or the literal words 'path'/'url'/'query' as values."})
            except KeyboardInterrupt:
                self._repair_pending(calls, done, "interrupted"); ui.end_text(); self.save()
                return self._result("[interrupted]", steps, interrupted=True)
            self.save()
        self.messages.append({"role":"user","content":"Step limit reached. Summarize what you accomplished and any absolute paths of outputs."})
        try:
            resp = llm.chat(self.messages, None, on_text=ui.text); ui.end_text()
            self.messages.append({"role":"assistant","content":resp["content"]}); final = resp["content"].strip()
        except Exception as e: final = f"[step limit; wrap-up failed: {e}]"
        self.save(); return self._result(final, steps, step_limit=True)

def build_agent(ui, mode="auto", groups=None, max_steps=None, mcp_only=None, wait=60):
    hub = MCPHub(only=mcp_only).load()
    if hub.errors:
        for name, err in hub.errors.items(): ui.warn(f"MCP '{name}' failed: {err}")
    ctx = Ctx(ui, mode=mode); tb = Toolbox(ctx); lt = register_local(tb); tb.lt = lt
    register_mcp(tb, hub, lt)
    llm = LLM(); ok, msg = llm.wait_ready(seconds=wait)
    if not ok: ui.warn(f"llama-server did not answer /health within {wait}s ({msg}).")
    else: llm.refresh_ctx()
    agent = Agent(llm, tb, ctx, ui, hub, groups=groups or ["all"], max_steps=max_steps or int(os.environ.get("AGENT_MAX_STEPS", "120")))
    ctx.agent = agent; agent.reset(); return agent, hub, tb

SLASH_HELP = """Slash commands: /help /reset /mode auto|plan|yolo|ask /cwd [path] /tools /sessions /load <id|last> /undo /compact /stats /quit"""

def cmd_chat(args):
    ui = ConsoleUI(stream_text=not args.no_stream, verbose=not args.quiet)
    agent, hub, tb = build_agent(ui, mode=args.mode, max_steps=args.max_steps, wait=args.wait)
    eprint(bold(f"Vanguard v{VERSION}") + dim(f"  model={agent.llm.model}  mode={agent.ctx.mode}  tools={len(agent.active_tools())}"))
    eprint(dim("Type /help for commands, /quit to leave.\n"))
    try:
        while True:
            try: line = input(cyan("you> ")).strip()
            except EOFError: break
            if not line: continue
            if line in ("/quit", "/exit"): break
            if line == "/help": eprint(SLASH_HELP); continue
            if line == "/reset": agent.session_id = agent.ctx.session_id = now_ts(); agent.reset(); eprint(green("new session")); continue
            if line.startswith("/mode"):
                parts = line.split()
                if len(parts) == 2 and parts[1] in ("auto","plan","yolo","ask"): agent.ctx.mode = parts[1]; agent.refresh_system(); eprint(green(f"mode -> {parts[1]}"))
                else: eprint(f"mode: {agent.ctx.mode}")
                continue
            if line.startswith("/cwd"):
                parts = line.split(maxsplit=1)
                if len(parts) == 2 and os.path.isdir(parts[1]): agent.ctx.cwd = os.path.abspath(parts[1]); eprint(green(f"cwd -> {agent.ctx.cwd}"))
                else: eprint(agent.ctx.cwd)
                continue
            if line == "/tools": eprint(", ".join(sorted(t.name for t in agent.active_tools()))); continue
            if line == "/sessions":
                for ts, sid, title, n in Agent.list_sessions():
                    eprint(f"  {time.strftime('%Y-%m-%d %H:%M', time.localtime(ts))}  {sid}  ({n} msgs)  {title}")
                continue
            if line.startswith("/load"):
                parts = line.split(maxsplit=1); sid = parts[1] if len(parts) == 2 else "last"
                try: agent.load(sid); eprint(green(f"loaded {agent.session_id}"))
                except (OSError, ValueError, KeyError) as e: eprint(red(f"could not load '{sid}': {e}"))
                continue
            if line == "/undo": eprint(agent.tb.lt.undo()); continue
            if line == "/compact": agent.compact(force=True); continue
            if line == "/stats":
                eprint(json.dumps({**agent.stats, "usage": agent.llm.totals, "ctx_tokens": agent.ctx_tokens()}, indent=2)); continue
            result = agent.run(line)
            if result.get("final"): print(result["final"])
    except KeyboardInterrupt: eprint("\n" + dim("interrupted"))
    finally: hub.close()

def cmd_run(args):
    ui = QuietUI(verbose=not args.quiet, stream_text=False) if not args.json else EventUI()
    agent, hub, tb = build_agent(ui, mode=args.mode, max_steps=args.max_steps, wait=args.wait)
    try: result = agent.run(args.task)
    finally: hub.close()
    print(json.dumps(result, ensure_ascii=False) if args.json else result.get("final", ""))
    if result.get("error"): sys.exit(1)

def cmd_tools(args):
    ui = QuietUI(); agent, hub, tb = build_agent(ui, mode="plan", wait=args.wait)
    try:
        for t in sorted(tb.tools.values(), key=lambda t: (t.group, t.name)):
            flag = "*" if t.mutating else " "
            print(f"[{t.group:8s}]{flag} {t.name:34s} {t.description[:80]}")
        if hub.errors:
            eprint("\nMCP errors:")
            for name, err in hub.errors.items(): eprint(f"  {name}: {err}")
    finally: hub.close()

def cmd_doctor(args):
    print(bold(f"Vanguard doctor - v{VERSION}"))
    print(f"ROOT={ROOT}  BASE_URL={BASE_URL}  MODEL={MODEL}")
    llm = LLM(); ok, msg = llm.health()
    print(("[OK]  " if ok else "[FAIL]") + f" llama-server /health -> {msg or ok}")
    if ok:
        n = ((llm.props().get("default_generation_settings") or {}).get("n_ctx"))
        print(f"[OK]  context window: {n}")
    hub = MCPHub().load()
    for name, srv in hub.servers.items():
        print(f"[OK]  MCP '{name}' - {len(srv.tools)} tool(s)")
    for name, err in hub.errors.items(): print(f"[FAIL] MCP '{name}': {err}")
    hub.close()

def cmd_selftest(args):
    ui = QuietUI(verbose=False); agent, hub, tb = build_agent(ui, mode="yolo", wait=args.wait)
    lt = tb.lt; failures = []; probe = os.path.join(WORKSPACE, f".selftest_{now_ts()}.txt")
    try:
        r = lt.write_file(probe, "hello vanguard\n")
        if r.startswith("ERROR"): failures.append(f"write_file: {r}")
        if "hello vanguard" not in lt.read_file(probe): failures.append("read_file mismatch")
        if lt.edit_file(probe, "hello vanguard", "hello upgraded vanguard").startswith("ERROR"): failures.append("edit_file failed")
        if "MATCH" not in lt.bash(f"grep -q 'upgraded' {shlex.quote(probe)} && echo MATCH"): failures.append("bash/grep failed")
        if not hard_block("rm -rf /"): failures.append("hard_block missed 'rm -rf /'")
        bad, _ = validate_args(tb.tools["read_file"].parameters, {"path": -1}, tool_name="read_file")
        if bad is not None: failures.append("validate_args should have dropped -1 for required path")
        bad2, err2 = validate_args(tb.tools["read_file"].parameters, {}, tool_name="read_file")
        if bad2 is not None and "example" not in (err2 or "").lower():
            failures.append("validate_args error lacks an example")
    finally:
        try: os.remove(probe)
        except OSError: pass
        hub.close()
    if failures:
        eprint(red(f"SELFTEST FAILED ({len(failures)}):"))
        for f in failures: eprint("  - " + f)
        sys.exit(1)
    print(green("SELFTEST PASSED"))

def main():
    p = argparse.ArgumentParser(prog="vanguard")
    p.add_argument("--version", action="version", version=f"vanguard {VERSION}")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, default_mode, with_task in [("chat","auto",False),("run","yolo",True)]:
        sp = sub.add_parser(name)
        if with_task: sp.add_argument("task")
        sp.add_argument("--mode", default=default_mode, choices=["auto","plan","yolo","ask"])
        sp.add_argument("--max-steps", type=int, default=None); sp.add_argument("--wait", type=int, default=60)
        if name == "run": sp.add_argument("--json", action="store_true")
        sp.add_argument("--no-stream", action="store_true"); sp.add_argument("--quiet", action="store_true")
        sp.set_defaults(func=cmd_chat if name == "chat" else cmd_run)
    sp = sub.add_parser("tools"); sp.add_argument("--wait", type=int, default=20); sp.set_defaults(func=cmd_tools)
    sub.add_parser("doctor").set_defaults(func=cmd_doctor)
    sp = sub.add_parser("selftest"); sp.add_argument("--wait", type=int, default=30); sp.set_defaults(func=cmd_selftest)
    args = p.parse_args(); touch_activity()
    try: args.func(args)
    except LLMError as e: eprint(red(f"LLM error: {e}")); sys.exit(1)

if __name__ == "__main__":
    main()
