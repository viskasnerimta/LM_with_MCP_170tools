#!/usr/bin/env python3
"""Vanguard Ultra control plane: browser worker, durable state, scheduler, artifacts, KG."""
from __future__ import annotations
import hashlib, json, os, queue, re, sqlite3, subprocess, threading, time, uuid
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

ROOT = Path(os.environ.get("VANGUARD_ROOT", "/workspace")).resolve()
PORT = int(os.environ.get("CONTROL_PORT", "8788"))
BIND = os.environ.get("CONTROL_BIND", "127.0.0.1")
DB = Path(os.environ.get("VANGUARD_STATE_DB", str(ROOT/"vanguard_state"/"vanguard.db"))).resolve()
MEDIA = Path(os.environ.get("MEDIA_DIR", str(ROOT/"media"))).resolve()
DOWNLOADS = Path(os.environ.get("DOWNLOAD_DIR", str(ROOT/"downloads"))).resolve()
ARTIFACTS = Path(os.environ.get("ARTIFACT_DIR", str(ROOT/"artifacts"))).resolve()
PROFILE = Path(os.environ.get("BROWSER_PROFILE", str(ROOT/"vanguard_state"/"browser_profile"))).resolve()
MAX_BODY = 80_000

for p in (DB.parent, MEDIA, DOWNLOADS, ARTIFACTS, PROFILE): p.mkdir(parents=True, exist_ok=True)

def db():
    c = sqlite3.connect(DB, timeout=30); c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA foreign_keys=ON"); return c

def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, title TEXT, task TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued', priority INTEGER NOT NULL DEFAULT 50,
            parent_id TEXT, depends_on TEXT NOT NULL DEFAULT '[]', result TEXT, error TEXT,
            created REAL NOT NULL, updated REAL NOT NULL, started REAL, finished REAL);
        CREATE TABLE IF NOT EXISTS schedules(id TEXT PRIMARY KEY, kind TEXT NOT NULL, task TEXT NOT NULL,
            cron TEXT, interval_seconds INTEGER, next_run REAL NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
            max_steps INTEGER NOT NULL DEFAULT 80, last_run REAL, last_status TEXT, created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY, path TEXT NOT NULL, sha256 TEXT,
            size INTEGER, kind TEXT, meta TEXT, created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL,
            kind TEXT, payload TEXT);
        CREATE TABLE IF NOT EXISTS knowledge_nodes(id TEXT PRIMARY KEY, label TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'entity', props TEXT, created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS knowledge_edges(id TEXT PRIMARY KEY, src TEXT NOT NULL, rel TEXT NOT NULL,
            dst TEXT NOT NULL, props TEXT, created REAL NOT NULL);
        """)

def safe_path(s, must_exist=False):
    p = Path(str(s)).expanduser()
    if not p.is_absolute(): p = ROOT / p
    p = p.resolve()
    try: p.relative_to(ROOT)
    except ValueError: raise ValueError(f"path outside /workspace: {p}")
    if must_exist and not p.exists(): raise FileNotFoundError(p)
    return p

def sha256(p):
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""): h.update(b)
    return h.hexdigest()

class BrowserWorker:
    def __init__(self):
        self.q = queue.Queue(); self.pages = {}; self.seq = 0
        self.ready = threading.Event(); self.err = ""
        threading.Thread(target=self._run, daemon=True).start()
        self.ready.wait(timeout=45)
    def _run(self):
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as pw:
                self.pw = pw
                self.browser = pw.chromium.launch_persistent_context(
                    user_data_dir=str(PROFILE), headless=True,
                    args=["--disable-dev-shm-usage","--no-first-run","--no-default-browser-check"])
                self.ready.set()
                while True:
                    job = self.q.get()
                    if job is None: break
                    fn, out = job
                    try: out["value"] = fn()
                    except Exception as e: out["error"] = f"{type(e).__name__}: {e}"
                    finally: out["done"].set()
        except Exception as e:
            self.err = f"{type(e).__name__}: {e}"; self.ready.set()
    def call(self, action, args, timeout=120):
        if self.err: return {"error": "browser unavailable: " + self.err}
        out = {"done": threading.Event(), "value": None, "error": None}
        self.q.put(((lambda: self._action(action, args)), out))
        if not out["done"].wait(timeout=max(1, min(int(timeout), 600))):
            return {"error": "browser operation timed out"}
        if out["error"]: return {"error": out["error"]}
        return {"result": out["value"]}
    def _page(self, pid=""):
        if pid and pid in self.pages: return self.pages[pid]
        if self.pages: return next(iter(self.pages.values()))
        self.seq += 1; p = self.browser.new_page(); self.pages[f"p{self.seq}"] = p; return p
    def _id(self, page):
        for k, v in self.pages.items():
            if v == page: return k
        self.seq += 1; k = f"p{self.seq}"; self.pages[k] = page; return k
    def _action(self, a, x):
        t = max(1000, min(int(x.get("timeout", 30000)), 120000))
        if a == "open":
            page = self._page(x.get("page_id")); page.goto(x["url"], wait_until=x.get("wait_until","domcontentloaded"), timeout=t)
            return {"page_id": self._id(page), "url": page.url, "title": page.title()}
        if a == "list_pages":
            return [{"page_id": self._id(p), "url": p.url, "title": p.title()} for p in self.browser.pages]
        page = self._page(x.get("page_id"))
        if a == "goto":
            page.goto(x["url"], wait_until="domcontentloaded", timeout=t)
            return {"page_id": self._id(page), "url": page.url, "title": page.title()}
        if a == "click":
            page.locator(x["selector"]).first.click(timeout=t); return {"page_id": self._id(page), "url": page.url}
        if a == "type":
            loc = page.locator(x["selector"]).first
            if x.get("clear", True): loc.fill(x.get("text",""), timeout=t)
            else: loc.type(x.get("text",""), timeout=t)
            return {"page_id": self._id(page)}
        if a == "upload":
            p = safe_path(x["path"], True); page.locator(x["selector"]).first.set_input_files(str(p), timeout=t)
            return {"page_id": self._id(page), "uploaded": str(p)}
        if a == "select":
            page.locator(x["selector"]).first.select_option(x["value"], timeout=t); return {"page_id": self._id(page)}
        if a == "wait_for":
            page.locator(x["selector"]).first.wait_for(state=x.get("state","visible"), timeout=t)
            return {"page_id": self._id(page)}
        if a == "press":
            page.locator(x["selector"]).first.press(x["key"], timeout=t); return {"page_id": self._id(page)}
        if a == "scroll":
            page.mouse.wheel(0, int(x.get("pixels", 1200))); return {"page_id": self._id(page)}
        if a == "text":
            sel = x.get("selector")
            content = page.locator(sel).inner_text(timeout=t) if sel else page.locator("body").inner_text(timeout=t)
            return {"page_id": self._id(page), "text": content[:MAX_BODY], "truncated": len(content) > MAX_BODY}
        if a == "html":
            sel = x.get("selector")
            content = page.locator(sel).inner_html(timeout=t) if sel else page.content()
            return {"page_id": self._id(page), "html": content[:MAX_BODY]}
        if a == "links":
            items = page.eval_on_selector_all("a", "els => els.map(a => ({text:(a.innerText||'').trim(), href:a.href})).filter(x=>x.href)")
            return {"page_id": self._id(page), "links": items[:500]}
        if a == "screenshot":
            out = safe_path(str(MEDIA/"screenshots"/(x.get("path") or f"shot-{int(time.time())}.png")))
            out.parent.mkdir(parents=True, exist_ok=True); page.screenshot(path=str(out), full_page=bool(x.get("full_page",False)))
            return {"page_id": self._id(page), "path": str(out)}
        if a == "pdf":
            out = safe_path(str(MEDIA/"pdf"/(x.get("path") or f"page-{int(time.time())}.pdf")))
            out.parent.mkdir(parents=True, exist_ok=True); page.pdf(path=str(out))
            return {"page_id": self._id(page), "path": str(out)}
        if a == "download":
            out = safe_path(str(DOWNLOADS/(x.get("path") or "download.bin"))); out.parent.mkdir(parents=True, exist_ok=True)
            with page.expect_download(timeout=t) as info:
                page.locator(x["selector"]).first.click(timeout=t)
            info.value.save_as(str(out)); return {"page_id": self._id(page), "path": str(out)}
        if a == "close":
            pid = x.get("page_id"); self._page(pid).close()
            if pid: self.pages.pop(pid, None)
            return {"closed": pid or "active"}
        if a == "evaluate":
            return {"page_id": self._id(page), "value": page.evaluate(x["expression"])}
        raise ValueError(f"unknown action {a}")

class _LazyBrowser:
    _inst = None; _lock = threading.Lock()
    def _get(self):
        if self._inst is None:
            with self._lock:
                if self._inst is None: self._inst = BrowserWorker()
        return self._inst
    def call(self, *a, **k): return self._get().call(*a, **k)
    @property
    def err(self): return self._inst.err if self._inst else ""

BROWSER = _LazyBrowser()

def event(kind, payload):
    with db() as c: c.execute("INSERT INTO events(ts,kind,payload) VALUES(?,?,?)",
                              (time.time(), kind, json.dumps(payload, ensure_ascii=False)))

def create_task(x):
    now = time.time(); tid = "t_" + uuid.uuid4().hex[:10]
    with db() as c:
        c.execute("INSERT INTO tasks(id,title,task,status,priority,parent_id,depends_on,created,updated) VALUES(?,?,?,?,?,?,?,?,?)",
                  (tid, x.get("title", tid), x["task"], "queued", int(x.get("priority",50)),
                   x.get("parent_id"), json.dumps(x.get("depends_on",[])), now, now))
    event("task.created", {"id": tid}); return tid

def task_rows(where="", args=(), limit=100):
    with db() as c:
        q = "SELECT * FROM tasks" + (" WHERE " + where if where else "") + " ORDER BY priority ASC, created ASC LIMIT ?"
        return [dict(r) for r in c.execute(q, (*args, limit))]

def run_agent_task(task, max_steps=80):
    cmd = [str(ROOT/"bin"/"vanguard"), "run", task, "--mode", "yolo", "--max-steps", str(max_steps), "--json"]
    env = dict(os.environ); env["VANGUARD_ROOT"] = str(ROOT)
    p = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=24*3600)
    raw = (p.stdout or "").strip(); err = (p.stderr or "").strip()
    if p.returncode != 0: return {"ok": False, "returncode": p.returncode, "stderr": err[-20000:]}
    try: return {"ok": True, "result": json.loads(raw)}
    except Exception: return {"ok": True, "stdout": raw[-60000:]}

def scheduler_loop():
    while True:
        try:
            now = time.time()
            with db() as c:
                rows = [dict(r) for r in c.execute("SELECT * FROM schedules WHERE enabled=1 AND next_run<=? ORDER BY next_run LIMIT 8", (now,))]
            for r in rows:
                with db() as c: c.execute("UPDATE schedules SET last_run=?, last_status='running' WHERE id=?", (now, r["id"]))
                res = run_agent_task(r["task"], r["max_steps"])
                status = "ok" if res.get("ok") else "failed"
                nxt = None
                if r.get("cron"):
                    try:
                        from croniter import croniter; nxt = croniter(r["cron"], now).get_next(float)
                    except Exception: nxt = now + 3600
                elif r.get("interval_seconds"): nxt = now + max(1, int(r["interval_seconds"]))
                else:
                    with db() as c: c.execute("UPDATE schedules SET enabled=0 WHERE id=?", (r["id"],))
                if nxt:
                    with db() as c: c.execute("UPDATE schedules SET next_run=?, last_status=? WHERE id=?", (nxt, status, r["id"]))
        except Exception as e: event("scheduler.error", {"error": repr(e)})
        time.sleep(2)

def notify(message, title="Vanguard"):
    import requests; sent = []
    if os.environ.get("NTFY_TOPIC"):
        try:
            r = requests.post("https://ntfy.sh/"+os.environ["NTFY_TOPIC"], data=message.encode(),
                              headers={"Title": title}, timeout=15); sent.append(f"ntfy:{r.status_code}")
        except Exception as e: sent.append(f"ntfy:{e}")
    if os.environ.get("DISCORD_WEBHOOK_URL"):
        try:
            r = requests.post(os.environ["DISCORD_WEBHOOK_URL"], json={"content": message}, timeout=15); sent.append(f"discord:{r.status_code}")
        except Exception as e: sent.append(f"discord:{e}")
    return "; ".join(sent) if sent else "No notification backend configured."

def artifact_register(path, kind="", meta=None):
    p = safe_path(path, True); h = sha256(p); aid = "a_" + h[:12]
    with db() as c:
        c.execute("INSERT OR REPLACE INTO artifacts(id,path,sha256,size,kind,meta,created) VALUES(?,?,?,?,?,?,?)",
                  (aid, str(p), h, p.stat().st_size, kind, json.dumps(meta or {}), time.time()))
    return {"id": aid, "path": str(p), "sha256": h, "size": p.stat().st_size}

def dispatch(tool, args):
    if tool == "browser": return BROWSER.call(args.pop("action"), args, max(1, int(args.pop("timeout",120))))
    if tool == "task_create": return {"id": create_task(args)}
    if tool == "task_list": return task_rows(args.get("where",""), tuple(args.get("params",[])), int(args.get("limit",100)))
    if tool == "task_get":
        rows = task_rows("id=?", (args["id"],), 1); return rows[0] if rows else {"error": "not found"}
    if tool == "task_update":
        fields = {k: args[k] for k in ("status","result","error","title","priority") if k in args}; fields["updated"] = time.time()
        with db() as c: c.execute(f"UPDATE tasks SET {', '.join(f'{k}=?' for k in fields)} WHERE id=?", (*fields.values(), args["id"]))
        return dispatch("task_get", {"id": args["id"]})
    if tool == "task_run": return run_agent_task(args["task"], int(args.get("max_steps",80)))
    if tool == "schedule_create":
        sid = "s_" + uuid.uuid4().hex[:10]; now = time.time()
        interval = int(args.get("interval_seconds",0) or 0); cron = args.get("cron") or None
        if args.get("at") is not None: nxt = float(args["at"])
        elif cron:
            from croniter import croniter; nxt = croniter(cron, now).get_next(float)
        elif interval: nxt = now + interval
        else: raise ValueError("provide at, cron, or interval_seconds")
        with db() as c:
            c.execute("INSERT INTO schedules(id,kind,task,cron,interval_seconds,next_run,max_steps,created) VALUES(?,?,?,?,?,?,?,?)",
                      (sid, args.get("kind","agent"), args["task"], cron, interval, nxt, int(args.get("max_steps",80)), now))
        return {"id": sid, "next_run": nxt}
    if tool == "schedule_list":
        with db() as c: return [dict(r) for r in c.execute("SELECT * FROM schedules ORDER BY next_run")]
    if tool == "schedule_cancel":
        with db() as c: c.execute("UPDATE schedules SET enabled=0 WHERE id=?", (args["id"],))
        return {"cancelled": args["id"]}
    if tool == "artifact_register": return artifact_register(args["path"], args.get("kind",""), args.get("meta"))
    if tool == "artifact_verify":
        p = safe_path(args["path"], True); h = sha256(p); expected = args.get("sha256")
        return {"path": str(p), "sha256": h, "matches": (expected is None or h.lower() == expected.lower())}
    if tool == "artifact_list":
        with db() as c: return [dict(r) for r in c.execute("SELECT * FROM artifacts ORDER BY created DESC LIMIT ?", (int(args.get("limit",100)),))]
    if tool == "knowledge_add":
        now = time.time(); nid = args.get("id") or "n_"+uuid.uuid4().hex[:10]
        with db() as c:
            c.execute("INSERT OR REPLACE INTO knowledge_nodes(id,label,kind,props,created) VALUES(?,?,?,?,?)",
                      (nid, args["label"], args.get("kind","entity"), json.dumps(args.get("props",{})), now))
            if args.get("src") and args.get("rel") and args.get("dst"):
                eid = "e_"+uuid.uuid4().hex[:10]
                c.execute("INSERT INTO knowledge_edges(id,src,rel,dst,props,created) VALUES(?,?,?,?,?,?)",
                          (eid, args["src"], args["rel"], args["dst"], json.dumps(args.get("edge_props",{})), now))
        return {"node_id": nid}
    if tool == "knowledge_query":
        term = args.get("query","")
        with db() as c:
            ns = [dict(r) for r in c.execute("SELECT * FROM knowledge_nodes WHERE label LIKE ? ORDER BY created DESC LIMIT ?", ("%"+term+"%", int(args.get("limit",50))))]
        return {"nodes": ns}
    if tool == "notify": return {"status": notify(args["message"], args.get("title","Vanguard"))}
    if tool == "health": return {"ok": True, "db": str(DB), "browser": not bool(BROWSER.err), "control_port": PORT}
    if tool == "db_query":
        sql = args["sql"].strip()
        if not re.match(r"^(SELECT|WITH|EXPLAIN|PRAGMA\s+(table_info|database_list))\b", sql, re.I):
            raise ValueError("read-only SQL only")
        with db() as c: return [dict(r) for r in c.execute(sql).fetchmany(int(args.get("limit",500)))]
    raise ValueError("unknown control tool: " + tool)

class H(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Type","application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        if urlparse(self.path).path == "/health": return self._send(200, dispatch("health", {}))
        return self._send(404, {"error": "not found"})
    def do_POST(self):
        if urlparse(self.path).path != "/rpc": return self._send(404, {"error": "not found"})
        try:
            n = int(self.headers.get("Content-Length","0")); data = json.loads(self.rfile.read(n) or b"{}")
            return self._send(200, dispatch(data.get("tool",""), data.get("args") or {}))
        except Exception as e: return self._send(400, {"error": f"{type(e).__name__}: {e}"})
    def log_message(self, fmt, *a): print("[control] " + (fmt % a), flush=True)

if __name__ == "__main__":
    init_db(); threading.Thread(target=scheduler_loop, daemon=True).start()
    print(f"Vanguard control plane on {BIND}:{PORT}", flush=True)
    ThreadingHTTPServer((BIND, PORT), H).serve_forever()
