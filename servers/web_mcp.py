import os, json, re
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from fastmcp import FastMCP
try: import trafilatura
except Exception: trafilatura=None
try: from bs4 import BeautifulSoup
except Exception: BeautifulSoup=None
try: from ddgs import DDGS
except Exception:
    try:
        from duckduckgo_search import DDGS
    except Exception:
        DDGS=None
mcp=FastMCP("web"); MAX=30000

def serper(ep,q,n=10):
    key=os.getenv("SERPER_API_KEY")
    if not key: return None
    r=requests.post("https://google.serper.dev/"+ep, headers={"X-API-KEY":key,"Content-Type":"application/json"},
                    json={"q":q,"num":max(1,min(int(n),20))}, timeout=30); r.raise_for_status(); return r.json()

@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True})
def web_search(query:str,num_results:int=10)->str:
    """High-quality web search with Serper and DuckDuckGo fallback."""
    d=serper("search",query,num_results)
    if d:
        out="\n\n".join(f"{i}. {x.get('title','')}\nURL: {x.get('link','')}\nSnippet: {x.get('snippet','')}"
                        for i,x in enumerate(d.get("organic",[]),1))
        if out: return out
    if DDGS:
        rows=list(DDGS().text(query,max_results=max(1,min(int(num_results),10))))
        return "\n\n".join(f"{i}. {r.get('title','')}\nURL: {r.get('href','')}\nSnippet: {r.get('body','')}"
                           for i,r in enumerate(rows,1)) or "No results."
    return "No web search backend available."

@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True})
def web_news(query:str,num_results:int=10)->str:
    d=serper("news",query,num_results)
    if not d: return "No news backend available."
    return "\n\n".join(f"{i}. {x.get('title','')}\nDate: {x.get('date','')}\nURL: {x.get('link','')}"
                       for i,x in enumerate(d.get('news',[]),1)) or "No news results."

@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True})
def web_fetch(url:str,timeout:int=30)->str:
    """Fetch a real web page; returns URL, final URL, content type and clipped body."""
    r=requests.get(url,headers={"User-Agent":"Vanguard/4.0"}, timeout=max(5,min(int(timeout),60)), allow_redirects=True)
    body=r.text or ""
    return f"status: {r.status_code}\nfinal_url: {r.url}\ncontent_type: {r.headers.get('content-type','')}\n\n{body[:MAX]}"

@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True})
def web_extract(url:str,timeout:int=30)->str:
    """Fetch and extract the main human-readable article/page content."""
    r=requests.get(url,headers={"User-Agent":"Mozilla/5.0 Vanguard"}, timeout=max(5,min(int(timeout),60)))
    html=r.text or ""; text=""
    if trafilatura: text=trafilatura.extract(html,include_comments=False,include_tables=True,output_format="txt") or ""
    if not text and BeautifulSoup:
        soup=BeautifulSoup(html,"html.parser")
        for t in soup(["script","style","noscript"]): t.decompose()
        text=soup.get_text("\n",strip=True)
    text=re.sub(r"\n{3,}","\n\n",text or "")
    return f"URL: {r.url}\n\n{text[:MAX]}"

@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True})
def deep_research_bundle(query:str,num_sources:int=8,max_chars_per_source:int=7000)->str:
    """Search, fetch and extract multiple sources in parallel; returns an evidence bundle."""
    d=serper("search",query,max(4,min(int(num_sources),12)))
    items=(d or {}).get("organic",[]); out=[]
    def one(x):
        try:
            r=requests.get(x.get("link",""),headers={"User-Agent":"Mozilla/5.0"},timeout=25)
            body=r.text or ""; main=trafilatura.extract(body,include_comments=False,include_tables=True) if trafilatura else body
            if not main and BeautifulSoup:
                s=BeautifulSoup(body,"html.parser"); [z.decompose() for z in s(["script","style","noscript"])]; main=s.get_text("\n",strip=True)
            return x.get("title",""),x.get("link",""),(main or x.get("snippet","")).strip()[:max_chars_per_source]
        except Exception as e: return x.get("title",""),x.get("link",""),f"FETCH ERROR: {e}"
    with ThreadPoolExecutor(max_workers=6) as ex:
        for i,f in enumerate(as_completed([ex.submit(one,x) for x in items[:int(num_sources)]]),1):
            t,u,b=f.result(); out.append(f"SOURCE {i}\nTITLE: {t}\nURL: {u}\n\n{b}")
    return "\n\n====================\n\n".join(out) or "No sources found."

if __name__=="__main__": mcp.run(transport="stdio")
