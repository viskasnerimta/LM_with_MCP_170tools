import os, json, requests
from fastmcp import FastMCP
mcp=FastMCP("orchestrator")
BASE=f"http://{os.getenv('MISSION_BIND','127.0.0.1')}:{os.getenv('MISSION_PORT','8790')}"
def rpc(tool, **args):
    timeout=max(15,min(int(args.pop("rpc_timeout",900)),3600))
    r=requests.post(BASE+"/rpc",json={"tool":tool,"args":args},timeout=timeout); r.raise_for_status()
    return json.dumps(r.json(),ensure_ascii=False,indent=2)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": True})
def mission_start(goal: str, plan_json: str = "", max_steps: int = 120, priority: int = 50) -> str:
    """Start a persistent autonomous mission."""
    return rpc("mission_start",goal=goal,plan_json=plan_json,max_steps=max_steps,priority=priority)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def mission_status(mission_id: str) -> str:return rpc("mission_status",mission_id=mission_id)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def mission_list(limit: int = 50) -> str:return rpc("mission_list",limit=limit)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False})
def mission_cancel(mission_id: str) -> str:return rpc("mission_cancel",mission_id=mission_id)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": True})
def mission_resume(mission_id: str) -> str:return rpc("mission_resume",mission_id=mission_id)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False})
def mission_checkpoint(mission_id: str) -> str:return rpc("mission_checkpoint",mission_id=mission_id)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def worker_status() -> str:return rpc("worker_status")
if __name__ == "__main__": mcp.run(transport="stdio")
