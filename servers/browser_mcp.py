import os,json,inspect,requests
from typing import Optional
from fastmcp import FastMCP
mcp=FastMCP("browser")
BASE=f"http://{os.getenv('CONTROL_BIND','127.0.0.1')}:{os.getenv('CONTROL_PORT','8788')}"
def call(action,**kwargs):
    rpc_timeout=max(10,min(int(kwargs.pop("rpc_timeout",180)),600))
    r=requests.post(BASE+"/rpc",json={"tool":"browser","args":{"action":action,**kwargs}},
                    timeout=rpc_timeout)
    r.raise_for_status(); d=r.json(); return d.get("result",d)

for _n,_a,_kw in [
    ("browser_open",    "open",   {"url":"url","page_id":"page_id","wait_until":"wait_until","timeout":"timeout"}),
    ("browser_goto",    "goto",   {"url":"url","page_id":"page_id","timeout":"timeout"}),
    ("browser_click",   "click",  {"selector":"selector","page_id":"page_id","timeout":"timeout"}),
    ("browser_type",    "type",   {"selector":"selector","text":"text","page_id":"page_id","clear":"clear","timeout":"timeout"}),
    ("browser_upload",  "upload", {"selector":"selector","path":"path","page_id":"page_id","timeout":"timeout"}),
    ("browser_select",  "select", {"selector":"selector","value":"value","page_id":"page_id","timeout":"timeout"}),
    ("browser_wait_for","wait_for",{"selector":"selector","page_id":"page_id","state":"state","timeout":"timeout"}),
    ("browser_press",   "press",  {"selector":"selector","key":"key","page_id":"page_id","timeout":"timeout"}),
    ("browser_scroll",  "scroll", {"pixels":"pixels","page_id":"page_id"}),
    ("browser_text",    "text",   {"page_id":"page_id","selector":"selector","timeout":"timeout"}),
    ("browser_html",    "html",   {"page_id":"page_id","selector":"selector","timeout":"timeout"}),
    ("browser_links",   "links",  {"page_id":"page_id"}),
    ("browser_screenshot","screenshot",{"page_id":"page_id","path":"path","full_page":"full_page"}),
    ("browser_pdf",     "pdf",    {"page_id":"page_id","path":"path"}),
    ("browser_download","download",{"selector":"selector","page_id":"page_id","path":"path","timeout":"timeout"}),
    ("browser_close",   "close",  {"page_id":"page_id"}),
    ("browser_evaluate","evaluate",{"expression":"expression","page_id":"page_id"}),
]:
    def mk(action=_a, params=_kw):
        def f(**kw):
            payload = {param: kw[arg] for arg, param in params.items() if arg in kw}
            return json.dumps(call(action, **payload), ensure_ascii=False)
        f.__name__ = _n
        f.__doc__ = f"Playwright browser: {action}."
        # FastMCP rejects **kwargs tools: expose an explicit keyword-only signature.
        _types = {"timeout": int, "pixels": int, "clear": bool, "full_page": bool}
        f.__signature__ = inspect.Signature([
            inspect.Parameter(a, inspect.Parameter.KEYWORD_ONLY,
                              default=None, annotation=Optional[_types.get(a, str)])
            for a in params])
        f.__annotations__ = {a: Optional[_types.get(a, str)] for a in params}
        return f
    mcp.tool(mk())

@mcp.tool
def browser_list_pages()->str:return json.dumps(call("list_pages"),ensure_ascii=False)

if __name__=="__main__": mcp.run(transport="stdio")
