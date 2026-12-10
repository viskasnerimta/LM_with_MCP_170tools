import os, json, base64, requests
from pathlib import Path
from fastmcp import FastMCP
mcp = FastMCP("router")
ROOT = Path(os.getenv("VANGUARD_ROOT","/workspace")).resolve()
CFG = Path(os.getenv("ROUTER_CONFIG", str(ROOT/"vanguard_state"/"model_router.json")))
def load_cfg():
    try: return json.loads(CFG.read_text(encoding="utf-8"))
    except Exception: return {}
def choose(kind):
    routes = load_cfg().get("routes", {})
    aliases = {"general":"primary","reasoning":"reasoning","coding":"coding","fast":"fast","vision":"vision","embedding":"embedding"}
    return routes.get(aliases.get(kind, kind)) or routes.get("primary") or {}
def _is_local(url):
    from urllib.parse import urlparse
    return (urlparse(url).hostname or "") in ("127.0.0.1", "localhost", "::1")
def call(route, messages, max_tokens=2048, temperature=0.1):
    url = str(route.get("url","")).rstrip("/")
    if not url: raise RuntimeError("no route configured")
    model = route.get("model") or os.getenv("VANGUARD_MODEL","local-model")
    headers = {"Content-Type":"application/json"}
    key = route.get("api_key") or (os.getenv(route.get("api_key_env","")) if route.get("api_key_env") else "")
    if not key and _is_local(url):   # the local llama-server always runs with VANGUARD_API_KEY
        key = os.getenv("VANGUARD_API_KEY", "")
    if key: headers["Authorization"] = "Bearer " + key
    r = requests.post(url+"/v1/chat/completions", headers=headers,
                      json={"model":model,"messages":messages,"temperature":float(temperature),
                            "max_tokens":max(1,min(int(max_tokens),32768)),"stream":False},
                      timeout=int(route.get("timeout",900)))
    r.raise_for_status(); return r.json()
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def model_routes() -> str: return json.dumps(load_cfg(), ensure_ascii=False, indent=2)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": False, "openWorldHint": True})
def route_task(kind: str, prompt: str, max_tokens: int = 2048, temperature: float = 0.1) -> str:
    d = call(choose(kind), [{"role":"user","content":prompt}], max_tokens, temperature)
    msg = ((d.get("choices") or [{}])[0].get("message") or {})
    return json.dumps({"route":kind,"model":d.get("model"),"text":msg.get("content","")}, ensure_ascii=False)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": False, "openWorldHint": True})
def vision_analyze(path: str, prompt: str = "Analyze this image in detail.", max_tokens: int = 2048) -> str:
    p = Path(path).expanduser().resolve(); p.relative_to(ROOT)
    data = base64.b64encode(p.read_bytes()).decode("ascii")
    mime = {".png":"image/png",".jpg":"image/jpeg",".jpeg":"image/jpeg",".webp":"image/webp",".gif":"image/gif"}.get(p.suffix.lower(),"application/octet-stream")
    msg = {"role":"user","content":[{"type":"text","text":prompt},{"type":"image_url","image_url":{"url":f"data:{mime};base64,{data}"}}]}
    d = call(choose("vision"), [msg], max_tokens, 0.1)
    out = ((d.get("choices") or [{}])[0].get("message") or {}).get("content","")
    return json.dumps({"model":d.get("model"),"text":out}, ensure_ascii=False)
if __name__ == "__main__": mcp.run(transport="stdio")
