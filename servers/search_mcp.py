import os
import requests
from fastmcp import FastMCP

mcp = FastMCP("search")
SEARCH_URL = "https://google.serper.dev/search"
NEWS_URL = "https://google.serper.dev/news"

def call_serper(url, query, num_results):
    key = os.environ.get("SERPER_API_KEY")
    if not key: raise RuntimeError("SERPER_API_KEY is not configured")
    n = max(1, min(int(num_results), 20))
    r = requests.post(url, headers={"X-API-KEY": key, "Content-Type": "application/json"},
                      json={"q": query, "num": n}, timeout=30)
    r.raise_for_status(); return r.json()

@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True})
def web_search(query: str, num_results: int = 10) -> str:
    """Search the web. query is a literal human-readable search string."""
    data = call_serper(SEARCH_URL, query, num_results); lines = []
    answer = data.get("answerBox")
    if answer:
        lines.append("ANSWER BOX\nTitle: " + str(answer.get("title", "")) +
                     "\nAnswer: " + str(answer.get("answer", answer.get("snippet", ""))) + "\n")
    for i, item in enumerate(data.get("organic", []), start=1):
        lines.append(f"{i}. {item.get('title','')}\nURL: {item.get('link','')}\nSnippet: {item.get('snippet','')}\n")
    return "\n".join(lines) if lines else "No web results found."

@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True})
def web_news(query: str, num_results: int = 10) -> str:
    """Search current news. query is a literal human-readable search string."""
    data = call_serper(NEWS_URL, query, num_results); lines = []
    for i, item in enumerate(data.get("news", []), start=1):
        lines.append(f"{i}. {item.get('title','')}\nDate: {item.get('date','')}\nURL: {item.get('link','')}\nSnippet: {item.get('snippet','')}\n")
    return "\n".join(lines) if lines else "No news results found."

if __name__ == "__main__":
    mcp.run(transport="stdio")
