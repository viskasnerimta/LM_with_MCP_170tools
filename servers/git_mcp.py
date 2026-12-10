import os,subprocess
from pathlib import Path
from fastmcp import FastMCP
mcp=FastMCP("git"); ROOT=Path(os.getenv("VANGUARD_ROOT","/workspace")).resolve()
def cwd(s):
    p=Path(s or "/workspace").expanduser(); p=(ROOT/p if not p.is_absolute() else p).resolve()
    p.relative_to(ROOT); return p
def run(args,path="/workspace",timeout=120):
    p=cwd(path); r=subprocess.run(["git","-C",str(p),*args],capture_output=True,text=True,
                                  timeout=max(1,min(int(timeout),900)))
    return f"exit={r.returncode}\nSTDOUT:\n{r.stdout[-60000:]}\nSTDERR:\n{r.stderr[-20000:]}"
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def git_status(path:str="/workspace")->str:return run(["status","--short","--branch"],path)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def git_diff(path:str="/workspace",cached:bool=False)->str:return run(["diff","--cached" if cached else "--"],path)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def git_log(path:str="/workspace",n:int=30)->str:return run(["log","--oneline","--decorate","-n",str(max(1,min(int(n),200)))],path)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def git_show(ref:str="HEAD",path:str="/workspace")->str:return run(["show","--stat","--oneline",ref],path)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def git_branches(path:str="/workspace")->str:return run(["branch","-a","-vv"],path)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def git_remotes(path:str="/workspace")->str:return run(["remote","-v"],path)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False})
def git_checkout(branch:str,path:str="/workspace")->str:return run(["checkout",branch],path)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False})
def git_branch_create(name:str,path:str="/workspace",start_point:str="HEAD")->str:return run(["switch","-c",name,start_point],path)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False})
def git_commit(message:str,path:str="/workspace")->str:return run(["commit","-am",message],path)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False})
def git_stash(action:str="push",path:str="/workspace")->str:return run(["stash",action],path)
if __name__=="__main__": mcp.run(transport="stdio")
