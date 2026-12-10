import os,shutil,hashlib,fnmatch,zipfile,tarfile
from pathlib import Path
from fastmcp import FastMCP
mcp=FastMCP("workspace"); ROOT=Path(os.getenv("VANGUARD_ROOT","/workspace")).resolve()
def pth(s,must=False):
    p=Path(s).expanduser(); p=(ROOT/p if not p.is_absolute() else p).resolve(); p.relative_to(ROOT)
    if must and not p.exists(): raise FileNotFoundError(p)
    return p
def sha(p):
    h=hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""): h.update(b)
    return h.hexdigest()
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def file_stat(path:str)->str:
    p=pth(path,True); st=p.stat()
    return str({"path":str(p),"type":"dir" if p.is_dir() else "file","size":st.st_size,"sha256":None if p.is_dir() else sha(p)})
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def file_hash(path:str)->str:return sha(pth(path,True))
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def make_dir(path:str)->str:p=pth(path); p.mkdir(parents=True,exist_ok=True); return str(p)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False})
def copy_file(src:str,dst:str)->str:
    s=pth(src,True); d=pth(dst); d.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(s,d); return str(d)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False})
def move_file(src:str,dst:str)->str:
    s=pth(src,True); d=pth(dst); d.parent.mkdir(parents=True,exist_ok=True); shutil.move(s,d); return str(d)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False})
def delete_path(path:str)->str:p=pth(path,True); (shutil.rmtree(p) if p.is_dir() else p.unlink()); return f"deleted {p}"
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def find_files(pattern:str,path:str="/workspace",limit:int=500)->str:
    root=pth(path,True); hits=[]
    for x in root.rglob("*"):
        if len(hits)>=min(int(limit),5000): break
        if any(q in x.parts for q in (".git","node_modules","venv",".venv","__pycache__","chroma")): continue
        if fnmatch.fnmatch(x.name,pattern) or fnmatch.fnmatch(str(x.relative_to(root)),pattern): hits.append(str(x))
    return "\n".join(hits)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False})
def archive_create(path:str,archive_path:str,format:str="zip")->str:
    src=pth(path,True); out=pth(archive_path); out.parent.mkdir(parents=True,exist_ok=True)
    if format=="zip":
        base=out.with_suffix(""); shutil.make_archive(str(base),"zip",root_dir=str(src.parent),base_dir=src.name); return str(base)+".zip"
    with tarfile.open(out,"w:gz") as t: t.add(src,arcname=src.name); return str(out)
if __name__=="__main__": mcp.run(transport="stdio")
