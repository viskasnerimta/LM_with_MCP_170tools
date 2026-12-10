import os,json,hashlib,subprocess,urllib.request
from pathlib import Path
from fastmcp import FastMCP
mcp=FastMCP("verify"); ROOT=Path(os.getenv("VANGUARD_ROOT","/workspace")).resolve()
def pth(s):
    p=Path(s).expanduser(); p=(ROOT/p if not p.is_absolute() else p).resolve(); p.relative_to(ROOT); return p
def digest(p):
    h=hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""): h.update(b)
    return h.hexdigest()
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def verify_file(path:str)->str:
    p=pth(path)
    return json.dumps({"exists":p.exists(),"is_file":p.is_file(),"size":p.stat().st_size if p.exists() else None,
                       "sha256":digest(p) if p.is_file() else None})
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def verify_hash(path:str,sha256:str)->str:
    return json.dumps({"actual":digest(pth(path)),"expected":sha256,"matches":digest(pth(path)).lower()==sha256.lower()})
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def verify_json(path:str)->str:
    p=pth(path); x=json.loads(p.read_text(encoding="utf-8"))
    return json.dumps({"valid":True,"type":type(x).__name__},ensure_ascii=False)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False})
def verify_command(command:str,path:str="/workspace",timeout:int=120)->str:
    p=pth(path); r=subprocess.run(["bash","-lc",command],cwd=p,capture_output=True,text=True,
                                  timeout=max(1,min(int(timeout),900)))
    return f"exit={r.returncode}\nstdout:\n{r.stdout[-40000:]}\nstderr:\n{r.stderr[-20000:]}"
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True})
def verify_url(url:str,timeout:int=20)->str:
    req=urllib.request.Request(url,headers={"User-Agent":"Vanguard verifier"})
    with urllib.request.urlopen(req,timeout=max(3,min(int(timeout),60))) as r:
        return json.dumps({"status":r.status,"url":r.geturl(),"content_type":r.headers.get("content-type")})
if __name__=="__main__": mcp.run(transport="stdio")
