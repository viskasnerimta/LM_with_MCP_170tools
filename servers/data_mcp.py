import os,re,json
from pathlib import Path
from fastmcp import FastMCP
mcp=FastMCP("data"); ROOT=Path(os.getenv("VANGUARD_ROOT","/workspace")).resolve()
def path(s):
    p=Path(s).expanduser(); p=(ROOT/p if not p.is_absolute() else p).resolve(); p.relative_to(ROOT); return p
def source(p):
    e=p.suffix.lower().replace("."," ").strip(); q=str(p).replace("'","''")
    if e in ("csv","tsv"):return f"read_csv_auto('{q}', header=true, auto_detect=true)"
    if e in ("parquet",):return f"read_parquet('{q}')"
    if e in ("json","jsonl","ndjson"):return f"read_json_auto('{q}', maximum_object_size=1073741824)"
    raise ValueError("supported: csv, tsv, parquet, json/jsonl")
def chk(sql):
    s=sql.strip()
    if not re.match(r"^(SELECT|WITH|DESCRIBE|SUMMARIZE|EXPLAIN)\b",s,re.I):raise ValueError("read-only SQL only")
    if re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|COPY|ATTACH|INSTALL|LOAD|CALL)\b",s,re.I):raise ValueError("mutating blocked")
    return s
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def data_profile(pathname:str)->str:
    import duckdb
    p=path(pathname); con=duckdb.connect(); rel=source(p)
    rows=con.execute(f"DESCRIBE SELECT * FROM {rel}").fetchall()
    sample=con.execute(f"SELECT * FROM {rel} LIMIT 10").fetchdf()
    return json.dumps({"file":str(p),"schema":[list(r) for r in rows],"sample":sample.to_dict(orient="records")},
                      default=str,ensure_ascii=False,indent=2)[:80000]
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def data_query(pathname:str,sql:str,limit:int=500)->str:
    import duckdb
    p=path(pathname); s=chk(sql); rel=source(p)
    q=f"WITH data AS (SELECT * FROM {rel}) {s}" if re.match(r"^SELECT|^WITH",s,re.I) else s
    if not re.search(r"\bdata\b",q,re.I): q="SELECT * FROM data LIMIT 10"
    con=duckdb.connect(); con.execute("SET threads=4")
    return con.execute(q).fetchdf().head(max(1,min(int(limit),5000))).to_json(orient="records",force_ascii=False)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def data_sample(pathname:str,limit:int=50)->str:
    import duckdb
    p=path(pathname); con=duckdb.connect()
    return con.execute(f"SELECT * FROM {source(p)} LIMIT ?",[max(1,min(int(limit),500))]).fetchdf().to_json(orient="records",force_ascii=False)
if __name__=="__main__": mcp.run(transport="stdio")
