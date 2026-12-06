#!/usr/bin/env python3
from __future__ import annotations
import json, os, re, sqlite3, subprocess, threading, time, uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import requests

ROOT=Path(os.environ.get("VANGUARD_ROOT","/workspace")).resolve()
BIND=os.environ.get("MISSION_BIND","127.0.0.1"); PORT=int(os.environ.get("MISSION_PORT","8790"))
DB=Path(os.environ.get("VANGUARD_STATE_DB",str(ROOT/"vanguard_state"/"vanguard.db"))).resolve()
WORKERS=Path(os.environ.get("WORKER_ROOT",str(ROOT/"workers"))).resolve()
MAX_WORKERS=max(1,int(os.environ.get("MAX_WORKERS","4")))
DEFAULT_STEPS=max(10,int(os.environ.get("MISSION_MAX_STEPS","120")))
WORKER_TIMEOUT=max(60,int(os.environ.get("WORKER_TIMEOUT","86400")))
MAX_ATTEMPTS=max(1,int(os.environ.get("MISSION_MAX_ATTEMPTS","3")))
WORKERS.mkdir(parents=True,exist_ok=True); DB.parent.mkdir(parents=True,exist_ok=True)

def conn():
    c=sqlite3.connect(DB,timeout=60); c.row_factory=sqlite3.Row; c.execute("PRAGMA journal_mode=WAL"); return c
def init():
    with conn() as c:
        c.executescript("""CREATE TABLE IF NOT EXISTS missions(id TEXT PRIMARY KEY,goal TEXT,plan TEXT,status TEXT,priority INTEGER,created REAL,updated REAL,started REAL,finished REAL,result TEXT,error TEXT,max_steps INTEGER);
CREATE TABLE IF NOT EXISTS mission_steps(id TEXT PRIMARY KEY,mission_id TEXT,title TEXT,task TEXT,profile TEXT,depends_on TEXT,priority INTEGER,verification TEXT,status TEXT,result TEXT,error TEXT,worker_dir TEXT,attempts INTEGER DEFAULT 0,started REAL,finished REAL);
CREATE INDEX IF NOT EXISTS idx_mission_steps ON mission_steps(mission_id,status,priority);""")
        c.execute("UPDATE missions SET status='queued',updated=? WHERE status='running'", (time.time(),))
        c.execute("UPDATE mission_steps SET status='retry' WHERE status='running' AND attempts < ?", (MAX_ATTEMPTS,))
        c.execute("UPDATE mission_steps SET status='blocked' WHERE status='running' AND attempts >= ?", (MAX_ATTEMPTS,))

def event(kind,**data):
    try:
        p=ROOT/"run"/"missions"/"events.jsonl"; p.parent.mkdir(parents=True,exist_ok=True)
        with p.open("a",encoding="utf-8") as f: f.write(json.dumps({"ts":time.time(),"event":kind,**data},ensure_ascii=False)+"\n")
    except OSError: pass

def planner(goal):
    url=os.getenv("VANGUARD_URL",f"http://127.0.0.1:{os.getenv('LLAMA_PORT','10100')}").rstrip('/')
    h={"Content-Type":"application/json"}; k=os.getenv("VANGUARD_API_KEY","")
    if k:h["Authorization"]="Bearer "+k
    r=requests.post(url+"/v1/chat/completions",headers=h,
                    json={"model":os.getenv("VANGUARD_MODEL","local-model"),
                          "messages":[{"role":"system","content":"You are a strict mission planner."},
                                      {"role":"user","content":"Plan this mission into 2-12 dependency-aware specialist tasks. Return ONLY JSON with mission_goal and steps. Profiles: research, deep_research, coder, browser, data, ops, critic, readonly.\n\nGoal:\n"+goal}],
                          "temperature":0.1,"max_tokens":5000,"stream":False},timeout=900)
    r.raise_for_status()
    raw=((r.json().get("choices") or [{}])[0].get("message") or {}).get("content","")
    m=re.search(r'\{.*\}',raw,re.S)
    if not m:raise RuntimeError("planner produced no JSON")
    return json.loads(m.group(0)).get("steps",[])

def create(goal,plan_json,max_steps,priority):
    mid="m_"+uuid.uuid4().hex[:12]; now=time.time()
    if plan_json.strip():
        obj=json.loads(plan_json); steps=obj.get("steps",obj) if isinstance(obj,(dict,list)) else []
    else: steps=planner(goal)
    if not isinstance(steps,list) or not steps: raise ValueError("empty plan")
    with conn() as c:
        c.execute("INSERT INTO missions VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",(mid,goal,json.dumps(steps,ensure_ascii=False),"queued",int(priority),now,now,None,None,None,None,int(max_steps)))
        for i,s in enumerate(steps):
            sid=str(s.get("id") or f"s{i+1}")
            c.execute("INSERT INTO mission_steps VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (mid+":"+sid,mid,s.get("title",sid),s.get("task",goal),s.get("profile","research"),
                       json.dumps(s.get("depends_on",[])),int(s.get("priority",50)),
                       s.get("verification","Verify independently."),"queued",None,None,None,0,None,None))
    event("mission.created",mission_id=mid,steps=len(steps)); return mid

def get(mid):
    with conn() as c:
        m=c.execute("SELECT * FROM missions WHERE id=?",(mid,)).fetchone()
        s=c.execute("SELECT * FROM mission_steps WHERE mission_id=? ORDER BY priority,id",(mid,)).fetchall()
    return {"mission":dict(m) if m else None,"steps":[dict(x) for x in s]}

def ready(s,steps):
    deps=json.loads(s["depends_on"] or "[]")
    by={x["id"].split(":",1)[1]:x for x in steps}
    return all(by.get(d,{}).get("status")=="done" for d in deps)

def run_worker(s,mid,max_steps):
    worker_id=uuid.uuid4().hex[:10]; wdir=WORKERS/(mid+"_"+worker_id); wdir.mkdir(parents=True,exist_ok=True)
    task=(f"You are a Vanguard specialist worker ({s['profile']}).\nMission: {mid}\nTask: {s['task']}\n"
          f"Verification criterion: {s['verification']}\nWork primarily in {wdir}. Preserve important artifacts in /workspace/artifacts. Return exact evidence, paths, commands, verification status.")
    env=os.environ.copy(); env.update({"VANGUARD_ROOT":str(ROOT),"VANGUARD_WORKER_MODE":"1","VANGUARD_WORKDIR":str(wdir),"AGENT_MAX_STEPS":str(max_steps)})
    cmd=[str(ROOT/"bin"/"vanguard"),"run",task,"--mode","yolo","--max-steps",str(max_steps),"--json"]
    started=time.time()
    try:
        p=subprocess.run(cmd,cwd=str(ROOT),env=env,capture_output=True,text=True,timeout=WORKER_TIMEOUT)
        out=(p.stdout or "").strip(); err=(p.stderr or "").strip()
        try: data=json.loads(out)
        except Exception: data={"final":out[-60000:]}
        return {"ok":p.returncode==0,"step":s["id"],"worker_dir":str(wdir),"result":data,"stderr":err[-20000:],"elapsed":time.time()-started}
    except subprocess.TimeoutExpired:
        return {"ok":False,"step":s["id"],"worker_dir":str(wdir),"error":"timeout","elapsed":time.time()-started}
    except Exception as e:
        return {"ok":False,"step":s["id"],"worker_dir":str(wdir),"error":repr(e),"elapsed":time.time()-started}

def run_mission(mid):
    with conn() as c: c.execute("UPDATE missions SET status='running',started=COALESCE(started,?),updated=? WHERE id=?",(time.time(),time.time(),mid))
    while True:
        with conn() as c:
            m=c.execute("SELECT * FROM missions WHERE id=?",(mid,)).fetchone()
            steps=c.execute("SELECT * FROM mission_steps WHERE mission_id=? ORDER BY priority,id",(mid,)).fetchall()
        if not m or m["status"]=="cancelled": return
        pending=[s for s in steps if s["status"] in ("queued","retry") and ready(s,steps)]
        if not pending:
            if all(s["status"]=="done" for s in steps):
                with conn() as c: c.execute("UPDATE missions SET status='done',finished=?,updated=?,result=? WHERE id=?",(time.time(),time.time(),json.dumps({"steps":len(steps)}),mid))
                event("mission.done",mission_id=mid); return
            blocked=[s["id"] for s in steps if s["status"] not in ("done","cancelled")]
            with conn() as c: c.execute("UPDATE missions SET status='blocked',error=?,updated=? WHERE id=?",(json.dumps(blocked),time.time(),mid))
            event("mission.blocked",mission_id=mid,blocked=blocked); return
        with conn() as c:
            for s in pending: c.execute("UPDATE mission_steps SET status='running',attempts=attempts+1,started=? WHERE id=?",(time.time(),s["id"]))
        with ThreadPoolExecutor(max_workers=min(MAX_WORKERS,len(pending))) as ex:
            for f in as_completed([ex.submit(run_worker,s,mid,int(m["max_steps"] or DEFAULT_STEPS)) for s in pending]):
                r=f.result(); ok=bool(r.get("ok")); sid=r["step"]
                with conn() as c:
                    row=c.execute("SELECT attempts FROM mission_steps WHERE id=?",(sid,)).fetchone()
                    attempts=int(row[0] if row else 1)
                    status="done" if ok else ("retry" if attempts < MAX_ATTEMPTS else "blocked")
                    c.execute("UPDATE mission_steps SET status=?,result=?,error=?,worker_dir=?,finished=? WHERE id=?",
                              (status,json.dumps(r.get("result"),ensure_ascii=False) if ok else None,
                               (r.get("error") or r.get("stderr")) if not ok else None,r.get("worker_dir"),time.time(),sid))
                event("mission.step",mission_id=mid,step=sid,ok=ok,status=status)

def start(mid): threading.Thread(target=run_mission,args=(mid,),daemon=True).start()

def dispatch(tool,a):
    if tool=="mission_start":
        mid=create(a["goal"],a.get("plan_json","") or "",int(a.get("max_steps",DEFAULT_STEPS)),int(a.get("priority",50)))
        start(mid); return {"mission_id":mid,"status":"queued"}
    if tool=="mission_status": return get(a["mission_id"])
    if tool=="mission_list":
        with conn() as c: return [dict(x) for x in c.execute("SELECT * FROM missions ORDER BY updated DESC LIMIT ?",(max(1,min(int(a.get("limit",50)),200)),))]
    if tool=="mission_cancel":
        with conn() as c:
            c.execute("UPDATE missions SET status='cancelled',updated=? WHERE id=?",(time.time(),a["mission_id"]))
            c.execute("UPDATE mission_steps SET status='cancelled' WHERE mission_id=? AND status IN ('queued','retry','running')",(a["mission_id"],))
        return {"cancelled":a["mission_id"]}
    if tool=="mission_resume":
        with conn() as c:
            c.execute("UPDATE missions SET status='queued',updated=? WHERE id=?",(time.time(),a["mission_id"]))
            c.execute("UPDATE mission_steps SET status='retry' WHERE mission_id=? AND status IN ('running','retry','queued')",(a["mission_id"],))
        start(a["mission_id"]); return {"resumed":a["mission_id"]}
    if tool=="mission_checkpoint":
        p=ROOT/"run"/"checkpoints"/(a["mission_id"]+".json"); p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(json.dumps(get(a["mission_id"]),ensure_ascii=False,indent=2),encoding="utf-8")
        return {"checkpoint":str(p)}
    if tool=="worker_status":
        with conn() as c: return {"max_workers":MAX_WORKERS,"running":[dict(x) for x in c.execute("SELECT id,mission_id,status,profile,worker_dir FROM mission_steps WHERE status='running'")]}
    raise ValueError(tool)

class Handler(BaseHTTPRequestHandler):
    def send_json(self,code,obj):
        b=json.dumps(obj,ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path=="/health": return self.send_json(200,{"ok":True,"mission_supervisor":True,"port":PORT})
        if self.path=="/missions": return self.send_json(200,dispatch("mission_list",{"limit":100}))
        return self.send_json(404,{"error":"not found"})
    def do_POST(self):
        if self.path!="/rpc": return self.send_json(404,{"error":"not found"})
        try:
            n=int(self.headers.get("Content-Length","0")); d=json.loads(self.rfile.read(n) or b"{}")
            return self.send_json(200,dispatch(d["tool"],d.get("args") or {}))
        except Exception as e: return self.send_json(400,{"error":f"{type(e).__name__}: {e}"})
    def log_message(self,fmt,*a): event("http",message=fmt%a)

if __name__=="__main__":
    init(); print(f"Vanguard mission supervisor on {BIND}:{PORT}",flush=True)
    ThreadingHTTPServer((BIND,PORT),Handler).serve_forever()
