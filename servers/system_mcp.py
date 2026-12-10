import os, json, platform, subprocess, time
from fastmcp import FastMCP
mcp=FastMCP("system")
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def system_info()->str:
    """Return platform, CPU/RAM/disk and visible NVIDIA GPU state."""
    out={"platform":platform.platform(),"python":platform.python_version(),"cpu":os.cpu_count()}
    try:
        import psutil
        vm=psutil.virtual_memory(); du=psutil.disk_usage("/workspace")
        out["memory"]={"total":vm.total,"available":vm.available,"percent":vm.percent}
        out["workspace_disk"]={"total":du.total,"free":du.free,"percent":du.percent}
    except Exception as e: out["psutil_error"]=str(e)
    try:
        r=subprocess.run(["nvidia-smi","--query-gpu=name,memory.total,memory.used,utilization.gpu,temperature.gpu","--format=csv,noheader,nounits"],capture_output=True,text=True,timeout=15)
        out["gpus"]=[x.strip() for x in r.stdout.splitlines() if x.strip()]
    except Exception as e: out["gpus_error"]=str(e)
    return json.dumps(out,ensure_ascii=False,indent=2)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def process_list(pattern:str="",limit:int=100)->str:
    """List processes, optionally filtered by a case-insensitive substring."""
    import psutil
    pat=pattern.lower().strip(); rows=[]
    for pr in psutil.process_iter(["pid","name","cmdline","cpu_percent","memory_info"]):
        try:
            name=pr.info.get("name") or ""; cmd=" ".join(pr.info.get("cmdline") or [])
            if pat and pat not in (name+" "+cmd).lower(): continue
            mi=pr.info.get("memory_info")
            rows.append({"pid":pr.info["pid"],"name":name,"cmd":cmd[:1000],"rss":getattr(mi,"rss",None)})
        except Exception: pass
        if len(rows)>=max(1,min(int(limit),500)): break
    return json.dumps(rows,ensure_ascii=False)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def service_status()->str:
    """Check Vanguard processes and local health endpoints."""
    import requests
    root=os.getenv("VANGUARD_ROOT","/workspace"); out={}
    for name in ("llama","control","mission"):
        pf=os.path.join(root,"run",name+".pid")
        try:
            pid=int(open(pf).read().strip()); os.kill(pid,0); out[name]={"pid":pid,"alive":True}
        except Exception: out[name]={"alive":False}
    urls={"llama_health":f"http://127.0.0.1:{os.getenv('LLAMA_PORT','10100')}/health",
          "control_health":f"http://{os.getenv('CONTROL_BIND','127.0.0.1')}:{os.getenv('CONTROL_PORT','8788')}/health",
          "mission_health":f"http://{os.getenv('MISSION_BIND','127.0.0.1')}:{os.getenv('MISSION_PORT','8790')}/health"}
    for k,u in urls.items():
        try:
            r=requests.get(u,timeout=5); out[k]={"status":r.status_code,"body":r.text[:2000]}
        except Exception as e: out[k]={"error":str(e)}
    return json.dumps(out,ensure_ascii=False,indent=2)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def sleep_seconds(seconds:float=1.0)->str:
    """Sleep briefly for external processes to settle."""
    n=max(0,min(float(seconds),60)); time.sleep(n); return f"slept {n:.2f}s"
if __name__=="__main__": mcp.run(transport="stdio")
