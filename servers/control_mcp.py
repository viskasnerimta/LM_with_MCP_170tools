import os,json,requests
from typing import Optional
from fastmcp import FastMCP
mcp=FastMCP("control")
BASE=f"http://{os.getenv('CONTROL_BIND','127.0.0.1')}:{os.getenv('CONTROL_PORT','8788')}"
def call(tool,**kwargs):
    r=requests.post(BASE+"/rpc",json={"tool":tool,"args":kwargs},
                    timeout=max(15,min(int(kwargs.pop("rpc_timeout",600)),3600)))
    r.raise_for_status(); return json.dumps(r.json(),ensure_ascii=False,indent=2)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False})
def task_create(task:str,title:str="",priority:int=50,parent_id:str="",depends_on:Optional[list]=None)->str:
    return call("task_create",task=task,title=title,priority=priority,parent_id=parent_id,depends_on=depends_on or [])
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def task_list(limit:int=100)->str:return call("task_list",limit=limit)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def task_get(id:str)->str:return call("task_get",id=id)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False})
def task_update(id:str,status:str="",title:str="",priority:Optional[int]=None,result:str="",error:str="")->str:
    x={"id":id}
    for k,v in (("status",status),("title",title),("result",result),("error",error),("priority",priority)):
        if v not in ("",None):x[k]=v
    return call("task_update",**x)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True})
def task_run(task:str,max_steps:int=80)->str:return call("task_run",task=task,max_steps=max_steps)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False})
def schedule_create(task:str,cron:str="",interval_seconds:int=0,at:Optional[float]=None,kind:str="agent",max_steps:int=80)->str:
    return call("schedule_create",task=task,cron=cron or None,interval_seconds=interval_seconds,at=at,kind=kind,max_steps=max_steps)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def schedule_list()->str:return call("schedule_list")
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False})
def schedule_cancel(id:str)->str:return call("schedule_cancel",id=id)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def artifact_register(path:str,kind:str="",meta:Optional[dict]=None)->str:
    return call("artifact_register",path=path,kind=kind,meta=meta or {})
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def artifact_verify(path:str,sha256:str="")->str:return call("artifact_verify",path=path,sha256=sha256 or None)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def artifact_list(limit:int=100)->str:return call("artifact_list",limit=limit)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False})
def knowledge_add(label:str,kind:str="entity",id:str="",props:Optional[dict]=None,src:str="",rel:str="",dst:str="",edge_props:Optional[dict]=None)->str:
    return call("knowledge_add",label=label,kind=kind,id=id or None,props=props or {},src=src,rel=rel,dst=dst,edge_props=edge_props or {})
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def knowledge_query(query:str,limit:int=50)->str:return call("knowledge_query",query=query,limit=limit)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": True})
def notify(message:str,title:str="Vanguard")->str:return call("notify",message=message,title=title)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def control_health()->str:return call("health")
if __name__=="__main__": mcp.run(transport="stdio")
