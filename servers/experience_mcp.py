import os, sqlite3, time, json, re
from pathlib import Path
from fastmcp import FastMCP
mcp = FastMCP("experience")
ROOT = Path(os.getenv("VANGUARD_ROOT","/workspace")).resolve()
DB = Path(os.getenv("EXPERIENCE_DB", str(ROOT/"vanguard_state"/"experience.db")))
DB.parent.mkdir(parents=True, exist_ok=True)
def conn():
    c = sqlite3.connect(DB, timeout=30); c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE IF NOT EXISTS experiences(id INTEGER PRIMARY KEY, ts REAL, kind TEXT, title TEXT, problem TEXT, solution TEXT, result TEXT, tags TEXT)")
    try: c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS experiences_fts USING fts5(title,problem,solution,result,tags,content='experiences',content_rowid='id')")
    except sqlite3.OperationalError: pass
    return c
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False})
def experience_record(kind: str, title: str, problem: str, solution: str, result: str = "", tags: str = "") -> str:
    with conn() as c:
        cur = c.execute("INSERT INTO experiences(ts,kind,title,problem,solution,result,tags) VALUES(?,?,?,?,?,?,?)",
                        (time.time(),kind,title,problem,solution,result,tags)); rid = cur.lastrowid
        try: c.execute("INSERT INTO experiences_fts(rowid,title,problem,solution,result,tags) VALUES(?,?,?,?,?,?)",(rid,title,problem,solution,result,tags))
        except sqlite3.OperationalError: pass
    return json.dumps({"stored":True,"id":rid})
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def experience_search(query: str, limit: int = 12) -> str:
    q = re.sub(r'[^A-Za-z0-9_ -]',' ',query).strip()
    with conn() as c:
        rows = []
        try: rows = c.execute("SELECT e.* FROM experiences_fts f JOIN experiences e ON e.id=f.rowid WHERE experiences_fts MATCH ? ORDER BY e.ts DESC LIMIT ?",(q or '""', max(1,min(int(limit),100)))).fetchall()
        except sqlite3.OperationalError: pass
        if not rows:
            like = '%' + query + '%'
            rows = c.execute("SELECT * FROM experiences WHERE problem LIKE ? OR solution LIKE ? OR title LIKE ? ORDER BY ts DESC LIMIT ?", (like,like,like,max(1,min(int(limit),100)))).fetchall()
    return json.dumps([dict(r) for r in rows], ensure_ascii=False, indent=2)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def experience_stats() -> str:
    with conn() as c: return json.dumps(dict(c.execute("SELECT COUNT(*) AS count, MAX(ts) AS latest FROM experiences").fetchone()))
if __name__ == "__main__": mcp.run(transport="stdio")
