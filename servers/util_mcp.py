import ast, datetime, json, operator as op
import requests
from fastmcp import FastMCP

mcp = FastMCP("util"); MAX_BODY = 12000
_OPS = {ast.Add: op.add, ast.Sub: op.sub, ast.Mult: op.mul, ast.Div: op.truediv,
        ast.Pow: op.pow, ast.Mod: op.mod, ast.FloorDiv: op.floordiv, ast.USub: op.neg, ast.UAdd: op.pos}

def _eval(n):
    if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)): return n.value
    if isinstance(n, ast.BinOp) and type(n.op) in _OPS: return _OPS[type(n.op)](_eval(n.left), _eval(n.right))
    if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS: return _OPS[type(n.op)](_eval(n.operand))
    raise ValueError("disallowed syntax")

@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def calculate(expression: str) -> str:
    """Evaluate a literal arithmetic expression (+ - * / // % ** and parentheses only)."""
    try: return str(_eval(ast.parse(expression, mode="eval").body))
    except Exception as e: return f"ERROR: {e}"

@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def datetime_now(tz_offset_hours: float = 0.0) -> str:
    """Return the current date/time. tz_offset_hours shifts from UTC."""
    now = datetime.datetime.utcnow() + datetime.timedelta(hours=tz_offset_hours)
    return now.strftime("%Y-%m-%d %H:%M:%S") + f" (UTC{tz_offset_hours:+.1f})"

@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True})
def http_request(url: str, method: str = "GET", headers: str = "", body: str = "", timeout: int = 20) -> str:
    """Make an HTTP request. headers is a JSON object string."""
    method = method.upper().strip()
    if method not in ("GET","POST","PUT","PATCH","DELETE","HEAD"): return f"ERROR: unsupported {method}"
    try:
        hdrs = json.loads(headers) if headers.strip() else {}
        if not isinstance(hdrs, dict): raise ValueError("headers must be object")
    except ValueError as e: return f"ERROR: {e}"
    try:
        resp = requests.request(method, url, headers=hdrs, data=body or None,
                                timeout=max(1, min(int(timeout), 60)), allow_redirects=True)
    except requests.RequestException as e: return f"ERROR: {e}"
    text = resp.text or ""
    return f"status: {resp.status_code}\n\nbody:\n{text[:MAX_BODY]}"

if __name__ == "__main__":
    mcp.run(transport="stdio")
