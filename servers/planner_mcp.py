import os, json, re, requests
from fastmcp import FastMCP
mcp=FastMCP("planner")
URL=os.getenv("VANGUARD_URL",f"http://127.0.0.1:{os.getenv('LLAMA_PORT','10100')}").rstrip('/')
def plan_call(prompt, tokens=5000):
    headers={"Content-Type":"application/json"}; key=os.getenv("VANGUARD_API_KEY","")
    if key:headers["Authorization"]="Bearer "+key
    r=requests.post(URL+"/v1/chat/completions",headers=headers,
                    json={"model":os.getenv("VANGUARD_MODEL","local-model"),
                          "messages":[{"role":"system","content":"You are a mission planner. Output ONLY valid JSON."},
                                      {"role":"user","content":prompt}],
                          "temperature":0.1,"max_tokens":tokens,"stream":False},timeout=900)
    r.raise_for_status()
    return ((r.json().get("choices") or [{}])[0].get("message") or {}).get("content","")
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": False, "openWorldHint": True})
def create_plan(goal: str, context: str = "", max_steps: int = 12) -> str:
    n=max(2,min(int(max_steps),20))
    schema='{"mission_goal":"...","steps":[{"id":"s1","title":"...","task":"...","profile":"research|deep_research|coder|browser|data|ops|critic|readonly","depends_on":[],"priority":50,"verification":"..."}]}'
    raw=plan_call(f"Goal:\n{goal}\nContext:\n{context}\nCreate {n} or fewer dependency-aware steps. Use parallel steps where independent. Each step needs an explicit verification criterion. JSON schema: {schema}")
    m=re.search(r'\{.*\}',raw,re.S)
    if not m:return json.dumps({"error":"planner returned no JSON","raw":raw[-10000:]})
    try:return json.dumps(json.loads(m.group(0)),ensure_ascii=False,indent=2)
    except Exception as e:return json.dumps({"error":str(e),"raw":raw[-10000:]})
if __name__=="__main__":mcp.run(transport="stdio")
