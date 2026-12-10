#!/usr/bin/env python3
from __future__ import annotations
import base64, csv, datetime as dt, difflib, fnmatch, gzip, hashlib, io, json, math, mimetypes
import os, platform, re, shlex, shutil, socket, sqlite3, statistics, subprocess, sys, tarfile, tempfile, time, traceback, urllib.parse, urllib.request, zipfile
from pathlib import Path

def _default_root():
    if os.environ.get("VANGUARD_ROOT"): return os.environ["VANGUARD_ROOT"]
    if os.path.isdir("/workspace") and os.access("/workspace", os.W_OK): return "/workspace"
    return os.path.join(os.path.expanduser("~"), ".vanguard", "workspace")
ROOT = Path(_default_root()).resolve()
ROOT.mkdir(parents=True, exist_ok=True)
MAX_OUTPUT = int(os.environ.get("MEGA_MCP_MAX_OUTPUT", "60000"))
LOG = Path(os.environ.get("MEGA_MCP_LOG", str(ROOT/"logs"/"mega-mcp.log")))
LOG.parent.mkdir(parents=True, exist_ok=True)

def clip(s, n=MAX_OUTPUT):
    s = "" if s is None else str(s)
    return s if len(s) <= n else s[:n] + f"\n...[{len(s)-n} chars omitted]"

def redact(s):
    s = str(s)
    vals = []
    for k,v in os.environ.items():
        if v and len(v) >= 12 and any(x in k.upper() for x in ("TOKEN","KEY","SECRET","PASSWORD")):
            vals.append(v)
    for v in vals:
        s = s.replace(v, "[REDACTED]")
    return s

def log(msg):
    try:
        with LOG.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S")+" "+redact(msg)+"\n")
    except Exception:
        pass

def path(s, must=False):
    if not isinstance(s, str) or not s.strip():
        raise ValueError("path must be a non-empty string")
    p = Path(s).expanduser()
    if not p.is_absolute(): p = ROOT / p
    p = p.resolve()
    try: p.relative_to(ROOT)
    except ValueError: raise ValueError(f"path outside {ROOT}: {p}")
    if must and not p.exists(): raise FileNotFoundError(str(p))
    return p

def run(cmd, cwd=ROOT, timeout=120, env=None, shell=False):
    if isinstance(cmd, str) and not shell:
        cmd = ["bash","-lc",cmd]
    p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                       timeout=max(1,min(int(timeout),3600)), env=env, shell=shell)
    return f"exit_code={p.returncode}\nstdout:\n{clip(p.stdout)}\nstderr:\n{clip(p.stderr)}"

def http(method, url, headers=None, body=None, timeout=30):
    data = None
    if body is not None:
        if isinstance(body, (dict,list)):
            data = json.dumps(body).encode()
            headers = dict(headers or {})
            headers.setdefault("Content-Type","application/json")
        else:
            data = str(body).encode()
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=max(1,min(int(timeout),120))) as r:
        raw = r.read()
        txt = raw.decode("utf-8","replace")
        return r.status, r.headers, txt

def json_or_text(txt):
    try: return json.loads(txt)
    except Exception: return txt

def serper(endpoint, query, num=10, page=1):
    key=os.environ.get("SERPER_API_KEY","").strip()
    if not key: raise RuntimeError("SERPER_API_KEY is not configured")
    payload={"q":query,"num":max(1,min(int(num),20)),"page":max(1,min(int(page),100))}
    status,_,txt=http("POST",f"https://google.serper.dev/{endpoint}",
                      {"X-API-KEY":key,"Content-Type":"application/json"},payload,30)
    if status >= 400: raise RuntimeError(f"Serper HTTP {status}: {txt[:1000]}")
    return json.loads(txt)

def hash_file(p, algo="sha256"):
    h=hashlib.new(algo)
    with p.open("rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""): h.update(b)
    return h.hexdigest()

def tool_fs_list_dir(a):
    p=path(a.get("path","/workspace"),True); depth=max(0,min(int(a.get("depth",2)),20))
    rows=[]
    base_parts=len(p.parts)
    for x in sorted(p.iterdir(), key=lambda q:(not q.is_dir(),q.name.lower())):
        d=len(x.parts)-base_parts
        if d>depth: continue
        try: st=x.stat()
        except OSError: continue
        rows.append({"path":str(x),"type":"dir" if x.is_dir() else "file","size":st.st_size})
    return json.dumps(rows,ensure_ascii=False)

def tool_fs_tree(a):
    p=path(a.get("path","/workspace"),True); max_items=max(1,min(int(a.get("max_items",1000)),10000))
    ignore=set(str(x) for x in a.get("ignore",[".git","node_modules","__pycache__",".venv","venv",".cache"]))
    out=[] 
    for dp,dns,fns in os.walk(p):
        dns[:] = [d for d in dns if d not in ignore]
        rel=os.path.relpath(dp,p)
        out.append(("." if rel=="." else rel)+"/")
        for fn in sorted(fns):
            out.append(os.path.join(rel,fn))
            if len(out)>=max_items: return "\n".join(out)
    return "\n".join(out[:max_items])

def tool_fs_read_file(a):
    p=path(a["path"],True); max_chars=max(1,min(int(a.get("max_chars",40000)),1000000))
    data=p.read_text(encoding=a.get("encoding","utf-8"),errors="replace")
    start=max(0,int(a.get("start",0))); end=start+max_chars
    return data[start:end]

def tool_fs_read_text_range(a):
    p=path(a["path"],True); start=max(1,int(a.get("start_line",1))); end=max(start,min(int(a.get("end_line",start+200)),100000))
    lines=p.read_text(encoding="utf-8",errors="replace").splitlines()
    return "\n".join(f"{i+1}: {lines[i]}" for i in range(start-1,min(end,len(lines))))

def tool_fs_tail(a):
    p=path(a["path"],True); n=max(1,min(int(a.get("lines",100)),5000))
    return "\n".join(p.read_text(encoding="utf-8",errors="replace").splitlines()[-n:])

def tool_fs_head(a):
    p=path(a["path"],True); n=max(1,min(int(a.get("lines",100)),5000))
    return "\n".join(p.read_text(encoding="utf-8",errors="replace").splitlines()[:n])

def tool_fs_write_file(a):
    p=path(a["path"]); p.parent.mkdir(parents=True,exist_ok=True)
    data=str(a.get("content",""))
    mode=a.get("mode","overwrite")
    if mode=="append": p.open("a",encoding="utf-8").write(data)
    else: p.write_text(data,encoding="utf-8")
    return json.dumps({"path":str(p),"bytes":p.stat().st_size})

def tool_fs_append_file(a):
    p=path(a["path"]); p.parent.mkdir(parents=True,exist_ok=True)
    with p.open("a",encoding="utf-8") as f: f.write(str(a.get("content","")))
    return str(p)

def tool_fs_patch_file(a):
    p=path(a["path"],True); txt=p.read_text(encoding="utf-8",errors="replace")
    old=str(a["old"]); new=str(a["new"]); count=int(a.get("count",1))
    if old not in txt: raise ValueError("old text not found")
    out=txt.replace(old,new,count if count>=0 else -1)
    p.write_text(out,encoding="utf-8")
    return json.dumps({"replacements": txt.count(old) if count<0 else min(txt.count(old),count), "path":str(p)})

def tool_fs_replace_regex(a):
    p=path(a["path"],True); txt=p.read_text(encoding="utf-8",errors="replace")
    out,n=re.subn(str(a["pattern"]),str(a.get("replacement","")),txt,count=max(0,int(a.get("count",0))),flags=re.M)
    p.write_text(out,encoding="utf-8")
    return json.dumps({"replacements":n,"path":str(p)})

def tool_fs_delete(a):
    p=path(a["path"],True)
    if p.is_dir(): shutil.rmtree(p)
    else: p.unlink()
    return f"deleted {p}"

def tool_fs_copy(a):
    s=path(a["src"],True); d=path(a["dst"])
    d.parent.mkdir(parents=True,exist_ok=True)
    if s.is_dir(): shutil.copytree(s,d,dirs_exist_ok=True)
    else: shutil.copy2(s,d)
    return str(d)

def tool_fs_move(a):
    s=path(a["src"],True); d=path(a["dst"]); d.parent.mkdir(parents=True,exist_ok=True)
    shutil.move(str(s),str(d)); return str(d)

def tool_fs_mkdir(a):
    p=path(a["path"]); p.mkdir(parents=True,exist_ok=True); return str(p)

def tool_fs_touch(a):
    p=path(a["path"]); p.parent.mkdir(parents=True,exist_ok=True); p.touch(exist_ok=True); return str(p)

def tool_fs_stat(a):
    p=path(a["path"],True); st=p.stat()
    return json.dumps({"path":str(p),"type":"dir" if p.is_dir() else "file","size":st.st_size,"mtime":st.st_mtime,"mode":oct(st.st_mode & 0o7777)})

def tool_fs_hash(a):
    p=path(a["path"],True); return hash_file(p,a.get("algorithm","sha256"))

def tool_fs_find(a):
    root=path(a.get("path","/workspace"),True); pat=str(a.get("pattern","*")); limit=max(1,min(int(a.get("limit",500)),5000))
    out=[]
    for p in root.rglob("*"):
        if p.name in {".git","node_modules","__pycache__"}: continue
        if fnmatch.fnmatch(p.name,pat) or fnmatch.fnmatch(str(p.relative_to(root)),pat):
            out.append(str(p))
            if len(out)>=limit: break
    return "\n".join(out)

def tool_fs_glob(a):
    root=path(a.get("path","/workspace"),True); pat=str(a.get("pattern","**/*")); limit=max(1,min(int(a.get("limit",500)),5000))
    return "\n".join(str(x) for x in list(root.glob(pat))[:limit])

def tool_fs_grep(a):
    root=path(a.get("path","/workspace"),True); pat=re.compile(str(a["pattern"]), re.I if a.get("ignore_case",False) else 0)
    limit=max(1,min(int(a.get("limit",200)),5000)); out=[]
    files=[root] if root.is_file() else []
    if root.is_dir():
        for dp,dns,fns in os.walk(root):
            dns[:] = [d for d in dns if d not in {".git","node_modules","__pycache__",".venv","venv"}]
            for fn in fns:
                fp=Path(dp)/fn
                try:
                    if fp.stat().st_size>20*1024*1024: continue
                    fp.read_bytes()[:4096].decode("utf-8")
                    files.append(fp)
                except Exception: pass
    for fp in files:
        try:
            for i,l in enumerate(fp.read_text(encoding="utf-8",errors="replace").splitlines(),1):
                if pat.search(l):
                    out.append(f"{fp}:{i}:{l}")
                    if len(out)>=limit: return "\n".join(out)
        except Exception: pass
    return "\n".join(out)

def tool_fs_diff(a):
    p1=path(a["path_a"],True); p2=path(a["path_b"],True)
    a1=p1.read_text(encoding="utf-8",errors="replace").splitlines(True)
    b1=p2.read_text(encoding="utf-8",errors="replace").splitlines(True)
    return "".join(difflib.unified_diff(a1,b1,fromfile=str(p1),tofile=str(p2)))

def tool_fs_read_json(a):
    return json.dumps(json.loads(path(a["path"],True).read_text(encoding="utf-8")),ensure_ascii=False,indent=2)

def tool_fs_write_json(a):
    p=path(a["path"]); p.parent.mkdir(parents=True,exist_ok=True)
    obj=a.get("value")
    if isinstance(obj,str):
        obj=json.loads(obj)
    p.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+"\n",encoding="utf-8"); return str(p)

def tool_fs_disk_usage(a):
    p=path(a.get("path","/workspace"),True); du=shutil.disk_usage(p)
    return json.dumps({"path":str(p),"total":du.total,"used":du.used,"free":du.free})

def tool_fs_chmod(a):
    p=path(a["path"],True); os.chmod(p,int(str(a["mode"]),8)); return oct(p.stat().st_mode & 0o7777)

def tool_text_regex_search(a):
    flags=re.I if a.get("ignore_case",False) else 0
    m=list(re.finditer(a["pattern"],a.get("text",""),flags))[:1000]
    return json.dumps([{"start":x.start(),"end":x.end(),"match":x.group(0),"groups":list(x.groups())} for x in m],ensure_ascii=False)

def tool_text_regex_replace(a):
    flags=re.I if a.get("ignore_case",False) else 0
    out,n=re.subn(a["pattern"],a.get("replacement",""),a.get("text",""),count=max(0,int(a.get("count",0))),flags=flags)
    return json.dumps({"text":clip(out),"replacements":n},ensure_ascii=False)

def tool_text_split(a):
    text=a.get("text",""); sep=a.get("separator","\n")
    parts=text.split(sep); size=max(1,min(int(a.get("chunk_size",100)),100000))
    return json.dumps([sep.join(parts[i:i+size]) for i in range(0,len(parts),size)],ensure_ascii=False)

def tool_text_join(a):
    return str(a.get("separator","\n")).join(str(x) for x in a.get("items",[]))

def tool_text_word_count(a):
    t=a.get("text",""); return json.dumps({"chars":len(t),"words":len(re.findall(r"\b\w+\b",t)),"lines":len(t.splitlines())})

def tool_text_extract_urls(a):
    return json.dumps(sorted(set(re.findall(r"https?://[^\s<>\"]+",a.get("text","")))))

def tool_text_extract_emails(a):
    return json.dumps(sorted(set(re.findall(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",a.get("text","")))))

def tool_text_b64e(a): return base64.b64encode(str(a.get("text","")).encode()).decode()
def tool_text_b64d(a): return base64.b64decode(str(a.get("data",""))).decode("utf-8","replace")
def tool_text_url_encode(a): return urllib.parse.quote(str(a.get("text","")),safe="")
def tool_text_url_decode(a): return urllib.parse.unquote(str(a.get("text","")))
def tool_text_json_format(a): return json.dumps(json.loads(a.get("text","")),ensure_ascii=False,indent=2)
def tool_text_json_minify(a): return json.dumps(json.loads(a.get("text","")),ensure_ascii=False,separators=(",",":"))
def tool_text_yaml_parse(a):
    try:
        import yaml
    except Exception: return "ERROR: PyYAML unavailable"
    return json.dumps(yaml.safe_load(a.get("text","")),ensure_ascii=False,indent=2,default=str)
def tool_text_csv_profile(a):
    text=a.get("text",""); rows=list(csv.reader(io.StringIO(text)))
    if not rows:return "{}"
    return json.dumps({"rows":len(rows)-1,"columns":len(rows[0]),"headers":rows[0],"sample":rows[1:6]},ensure_ascii=False)
def tool_text_csv_to_json(a):
    rows=list(csv.DictReader(io.StringIO(a.get("text",""))))
    return json.dumps(rows,ensure_ascii=False)
def tool_text_csv_filter(a):
    rows=list(csv.DictReader(io.StringIO(a.get("text",""))))
    col=a["column"]; val=str(a.get("equals",""))
    return json.dumps([r for r in rows if str(r.get(col,""))==val],ensure_ascii=False)
def tool_text_markdown_toc(a):
    out=[]
    for m in re.finditer(r"^(#{1,6})\s+(.+?)\s*$",a.get("text",""),re.M):
        title=m.group(2).strip(); slug=re.sub(r"[^\w\s-]","",title.lower()); slug=re.sub(r"[-\s]+","-",slug).strip("-")
        out.append("  "*(len(m.group(1))-1)+f"- [{title}](#{slug})")
    return "\n".join(out)
def tool_text_markdown_strip(a):
    t=a.get("text",""); t=re.sub(r"```.*?```","",t,flags=re.S); t=re.sub(r"`([^`]*)`",r"\1",t); t=re.sub(r"!\[[^\]]*\]\([^)]*\)", "", t); t=re.sub(r"\[([^\]]+)\]\([^)]*\)",r"\1",t)
    t=re.sub(r"[*_>#~-]","",t); return re.sub(r"\n{3,}","\n\n",t)
def tool_text_html_to_text(a):
    t=re.sub(r"(?is)<script.*?</script>|<style.*?</style>","",a.get("html","")); t=re.sub(r"<[^>]+>"," ",t); return re.sub(r"\s+"," ",re.sub(r"&nbsp;"," ",t)).strip()
def tool_text_diff(a):
    return "".join(difflib.unified_diff(a.get("a","").splitlines(True),a.get("b","").splitlines(True),fromfile="a",tofile="b"))
def tool_text_similarity(a):
    return f"{difflib.SequenceMatcher(None,a.get('a',''),a.get('b','')).ratio():.6f}"
def tool_text_stats(a):
    t=a.get("text",""); words=re.findall(r"\b\w+\b",t.lower()); counts={}
    for w in words: counts[w]=counts.get(w,0)+1
    return json.dumps({"unique_words":len(counts),"total_words":len(words),"top":sorted(counts.items(),key=lambda x:-x[1])[:int(a.get("top",20))]},ensure_ascii=False)

def tool_archive_list(a):
    p=path(a["path"],True); 
    if zipfile.is_zipfile(p): names=zipfile.ZipFile(p).namelist()
    elif tarfile.is_tarfile(p): names=tarfile.open(p).getnames()
    else: raise ValueError("unsupported archive")
    return "\n".join(names[:5000])
def tool_archive_create_zip(a):
    src=path(a["src"],True); dst=path(a["archive_path"])
    dst.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(dst,"w",zipfile.ZIP_DEFLATED) as z:
        if src.is_file(): z.write(src,src.name)
        else:
            for p in src.rglob("*"):
                if p.is_file(): z.write(p,p.relative_to(src.parent))
    return str(dst)
def tool_archive_extract_zip(a):
    src=path(a["path"],True); dst=path(a.get("destination","/workspace/extracted")); dst.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(src) as z:
        for n in z.namelist():
            target=(dst/n).resolve()
            target.relative_to(dst)
        z.extractall(dst)
    return str(dst)
def tool_archive_create_tar(a):
    src=path(a["src"],True); dst=path(a["archive_path"]); dst.parent.mkdir(parents=True,exist_ok=True)
    mode={"gz":"w:gz","bz2":"w:bz2","xz":"w:xz","tar":"w"}.get(a.get("compression","gz"),"w:gz")
    with tarfile.open(dst,mode) as t: t.add(src,arcname=src.name)
    return str(dst)
def tool_archive_extract_tar(a):
    src=path(a["path"],True); dst=path(a.get("destination","/workspace/extracted")); dst.mkdir(parents=True,exist_ok=True)
    with tarfile.open(src) as t:
        for m in t.getmembers():
            target=(dst/m.name).resolve(); target.relative_to(dst)
        t.extractall(dst)
    return str(dst)
def tool_archive_gzip(a):
    src=path(a["src"],True); dst=path(a["dst"])
    with src.open("rb") as fi,gzip.open(dst,"wb",compresslevel=max(1,min(int(a.get("level",6)),9))) as fo: shutil.copyfileobj(fi,fo)
    return str(dst)
def tool_archive_gunzip(a):
    src=path(a["src"],True); dst=path(a["dst"])
    with gzip.open(src,"rb") as fi,dst.open("wb") as fo: shutil.copyfileobj(fi,fo)
    return str(dst)
def tool_archive_manifest(a):
    root=path(a.get("path","/workspace"),True); out=[]
    for p in root.rglob("*"):
        if p.is_file():
            try: out.append({"path":str(p.relative_to(root)),"size":p.stat().st_size,"sha256":hash_file(p)})
            except Exception: pass
            if len(out)>=int(a.get("limit",10000)): break
    return json.dumps(out,ensure_ascii=False)

def tool_net_http_get(a):
    s,h,t=http("GET",a["url"],{"User-Agent":"VanguardMega/1.0"},timeout=int(a.get("timeout",30)))
    return json.dumps({"status":s,"content_type":h.get("content-type"),"body":clip(t,int(a.get("max_chars",30000)))},ensure_ascii=False)
def tool_net_http_head(a):
    s,h,_=http("HEAD",a["url"],{"User-Agent":"VanguardMega/1.0"},timeout=int(a.get("timeout",30)))
    return json.dumps({"status":s,"headers":dict(h)},ensure_ascii=False)
def tool_net_http_json(a):
    s,h,t=http(a.get("method","GET"),a["url"],a.get("headers") or {},json.loads(a["body"]) if isinstance(a.get("body"),str) and a.get("body","").strip().startswith(("{","[")) else a.get("body"),int(a.get("timeout",30)))
    return json.dumps({"status":s,"data":json_or_text(t)},ensure_ascii=False)
def tool_net_http_download(a):
    src=a["url"]; dst=path(a["path"]); dst.parent.mkdir(parents=True,exist_ok=True)
    req=urllib.request.Request(src,headers={"User-Agent":"VanguardMega/1.0"})
    with urllib.request.urlopen(req,timeout=int(a.get("timeout",120))) as r, dst.open("wb") as f: shutil.copyfileobj(r,f)
    return json.dumps({"path":str(dst),"bytes":dst.stat().st_size})
def tool_net_dns_lookup(a):
    return json.dumps(socket.getaddrinfo(a["host"],a.get("port",80),proto=socket.IPPROTO_TCP),default=str)
def tool_net_dns_reverse(a):
    return json.dumps(socket.gethostbyaddr(a["ip"]))
def tool_net_tcp_check(a):
    with socket.create_connection((a["host"],int(a["port"])),timeout=max(1,min(int(a.get("timeout",5)),30))): return "open"
def tool_net_port_scan_local(a):
    host=a.get("host","127.0.0.1"); start=max(1,int(a.get("start",1))); end=min(65535,int(a.get("end",1024))); out=[]
    for port in range(start,end+1):
        try:
            with socket.create_connection((host,port),timeout=0.05): out.append(port)
        except Exception: pass
    return json.dumps(out)
def tool_net_url_parse(a): return json.dumps(urllib.parse.urlparse(a["url"])._asdict(),ensure_ascii=False)
def tool_net_url_join(a): return urllib.parse.urljoin(a["base"],a["relative"])
def tool_net_ping(a):
    return run(["bash","-lc",f"ping -c {max(1,min(int(a.get('count',3)),10))} -W 2 {shlex.quote(a['host'])}"],timeout=30)
def tool_net_trace_route(a):
    cmd="traceroute" if shutil.which("traceroute") else "tracepath"
    if not shutil.which(cmd): return "ERROR: traceroute/tracepath unavailable"
    return run([cmd,a["host"]],timeout=60)
def tool_net_public_ip(a):
    _,_,t=http("GET","https://api.ipify.org?format=json",{"User-Agent":"VanguardMega/1.0"},15); return t
def tool_net_fetch_text(a):
    s,h,t=http("GET",a["url"],{"User-Agent":"Mozilla/5.0 VanguardMega/1.0"},int(a.get("timeout",30)))
    t=tool_text_html_to_text({"html":t}); return clip(t,int(a.get("max_chars",50000)))
def tool_net_search(a):
    d=serper("search",a["query"],a.get("num_results",10),a.get("page",1))
    return json.dumps(d,ensure_ascii=False)[:MAX_OUTPUT]
def tool_net_news(a):
    d=serper("news",a["query"],a.get("num_results",10),a.get("page",1)); return json.dumps(d,ensure_ascii=False)[:MAX_OUTPUT]
def tool_net_places(a):
    d=serper("places",a["query"],a.get("num_results",10),a.get("page",1)); return json.dumps(d,ensure_ascii=False)[:MAX_OUTPUT]
def tool_net_links(a):
    _,_,t=http("GET",a["url"],{"User-Agent":"VanguardMega/1.0"},int(a.get("timeout",30)))
    links=sorted(set(re.findall(r'href=["\']([^"\']+)["\']',t,re.I)))
    return "\n".join(urllib.parse.urljoin(a["url"],x) for x in links[:int(a.get("limit",500))])
def tool_net_sitemap(a):
    _,_,t=http("GET",a["url"],{"User-Agent":"VanguardMega/1.0"},int(a.get("timeout",30)))
    return "\n".join(re.findall(r"<loc>\s*(.*?)\s*</loc>",t,re.I|re.S))[:MAX_OUTPUT]

def tool_sys_info(a):
    return json.dumps({"platform":platform.platform(),"python":platform.python_version(),
                     "cpu":os.cpu_count(),"cwd":str(Path.cwd()),
                     "root":str(ROOT),"disk":shutil.disk_usage(ROOT)._asdict()},default=str)

def tool_sys_gpu_info(a):
    if not shutil.which("nvidia-smi"): return "nvidia-smi unavailable"
    q="index,name,driver_version,memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu,power.draw"
    return run(["nvidia-smi",f"--query-gpu={q}","--format=csv,noheader,nounits"],timeout=20)
def tool_sys_gpu_processes(a):
    if not shutil.which("nvidia-smi"): return "nvidia-smi unavailable"
    return run(["nvidia-smi","pmon","-c",str(max(1,min(int(a.get("samples",1)),10)))],timeout=30)
def tool_sys_cpu_info(a):
    return run(["bash","-lc","nproc && lscpu"],timeout=20)
def tool_sys_memory_info(a):
    return run(["bash","-lc","free -h && cat /proc/meminfo | head -40"],timeout=20)
def tool_sys_disk_info(a): return tool_fs_disk_usage(a)
def tool_sys_env_list(a):
    pat=str(a.get("pattern","")).lower(); out={}
    for k,v in os.environ.items():
        if pat and pat not in k.lower(): continue
        if any(x in k.upper() for x in ("TOKEN","KEY","SECRET","PASSWORD")): out[k]="[REDACTED]"
        else: out[k]=v
    return json.dumps(out,ensure_ascii=False)
def tool_sys_env_get(a):
    k=a["name"]; v=os.environ.get(k)
    return "[REDACTED]" if v and any(x in k.upper() for x in ("TOKEN","KEY","SECRET","PASSWORD")) else (v if v is not None else "")
def tool_sys_process_list(a):
    pat=str(a.get("pattern","")).lower(); limit=max(1,min(int(a.get("limit",200)),1000))
    return run(["bash","-lc",f"ps -eo pid,ppid,%cpu,%mem,rss,etime,stat,comm,args --sort=-%cpu | head -{limit+1} | grep -i -E {shlex.quote(pat)}" if pat else f"ps -eo pid,ppid,%cpu,%mem,rss,etime,stat,comm,args --sort=-%cpu | head -{limit+1}"],timeout=20)
def tool_sys_process_kill(a):
    pid=int(a["pid"]); sig=int(a.get("signal",15)); os.kill(pid,sig); return f"sent signal {sig} to {pid}"
def tool_sys_process_start(a):
    p=subprocess.Popen(["bash","-lc",a["command"]],cwd=str(path(a.get("cwd","/workspace"),True)),
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                       start_new_session=True)
    return str(p.pid)
def tool_sys_service_status(a):
    ports=[10100,8788,8790]
    out={}
    for port in ports:
        s=socket.socket(); s.settimeout(.2)
        try: s.connect(("127.0.0.1",port)); out[port]=True
        except Exception: out[port]=False
        finally: s.close()
    return json.dumps(out)
def tool_sys_port_listen(a):
    return run(["bash","-lc","ss -lntup"],timeout=20)
def tool_sys_uptime(a):
    try: return (Path("/proc/uptime").read_text().split()[0]+" seconds")
    except Exception:return run(["uptime"])
def tool_sys_kernel(a): return run(["uname","-a"])
def tool_sys_load(a):
    try: return json.dumps(os.getloadavg())
    except Exception:return "load unavailable"
def tool_sys_sleep(a):
    seconds=max(0,min(float(a.get("seconds",1)),600)); time.sleep(seconds); return f"slept {seconds}s"
def tool_sys_watch_file(a):
    p=path(a["path"],True); before=hash_file(p); deadline=time.time()+max(1,min(int(a.get("timeout",60)),600))
    while time.time()<deadline:
        time.sleep(max(.2,min(float(a.get("interval",1)),10)))
        try:
            now=hash_file(p)
            if now!=before:return json.dumps({"changed":True,"sha256":now})
        except FileNotFoundError:return json.dumps({"changed":True,"missing":True})
    return json.dumps({"changed":False})

def git(a,args): return run(["git",*args],cwd=path(a.get("path","/workspace"),True),timeout=int(a.get("timeout",120)))
def tool_git_status(a): return git(a,["status","--short","--branch"])
def tool_git_diff(a): return git(a,["diff","--cached"] if a.get("cached",False) else ["diff"])
def tool_git_log(a): return git(a,["log","--oneline","--decorate","-n",str(max(1,min(int(a.get("count",30)),500)))])
def tool_git_show(a): return git(a,["show","--stat","--oneline",a.get("ref","HEAD")])
def tool_git_branches(a): return git(a,["branch","-a","-vv"])
def tool_git_branch_create(a): return git(a,["switch","-c",a["name"],a.get("start_point","HEAD")])
def tool_git_checkout(a): return git(a,["checkout",a["branch"]])
def tool_git_commit(a): return git(a,["commit","-am",a["message"]])
def tool_git_stash(a): return git(a,["stash",a.get("action","push")])
def tool_git_fetch(a): return git(a,["fetch","--all","--prune"])
def tool_git_pull(a): return git(a,["pull","--ff-only"])
def tool_git_add(a): return git(a,["add",*a.get("files",[])])
def tool_git_remotes(a): return git(a,["remote","-v"])
def tool_git_tags(a): return git(a,["tag","--sort=-creatordate"] )
def tool_git_blame(a): return git(a,["blame","-L",str(max(1,int(a.get("start",1)))),f"+{max(1,int(a.get('lines',20)))}",a["file"]])
def tool_git_revert_file(a): return git(a,["checkout","--",a["file"]])

def tool_py_run(a):
    p=path(a.get("cwd","/workspace"),True); code=str(a.get("code","")); timeout=max(1,min(int(a.get("timeout",60)),900))
    return run([sys.executable,"-I","-c",code],cwd=p,timeout=timeout)
def tool_py_compile(a):
    p=path(a["path"],True); return run([sys.executable,"-m","py_compile",str(p)],cwd=p.parent,timeout=60)
def tool_py_unittest(a):
    p=path(a.get("path","/workspace"),True); return run([sys.executable,"-m","unittest", "discover", "-s", str(p), "-v"],cwd=p,timeout=int(a.get("timeout",300)))
def tool_py_pip_install(a):
    pkg=a["package"]; return run([sys.executable,"-m","pip","install","--no-input",pkg],cwd=ROOT,timeout=900)
def tool_py_pip_list(a): return run([sys.executable,"-m","pip","list","--format=json"],timeout=120)
def tool_py_venv(a):
    p=path(a["path"]); p.parent.mkdir(parents=True,exist_ok=True); return run([sys.executable,"-m","venv",str(p)],cwd=p.parent,timeout=300)
def tool_py_module_check(a):
    try: __import__(a["module"]); return json.dumps({"module":a["module"],"ok":True})
    except Exception as e: return json.dumps({"module":a["module"],"ok":False,"error":f"{type(e).__name__}: {e}"})
def tool_py_ast(a):
    import ast
    tree=ast.parse(a.get("code","")); return json.dumps({"syntax_ok":True,"node_count":sum(1 for _ in ast.walk(tree))})
def tool_py_eval(a):
    import ast,operator as op
    OPS={ast.Add:op.add,ast.Sub:op.sub,ast.Mult:op.mul,ast.Div:op.truediv,ast.Pow:op.pow,ast.Mod:op.mod,ast.USub:op.neg,ast.UAdd:op.pos}
    def ev(n):
        if isinstance(n,ast.Constant) and isinstance(n.value,(int,float)): return n.value
        if isinstance(n,ast.BinOp) and type(n.op) in OPS:return OPS[type(n.op)](ev(n.left),ev(n.right))
        if isinstance(n,ast.UnaryOp) and type(n.op) in OPS:return OPS[type(n.op)](ev(n.operand))
        raise ValueError("only numeric arithmetic allowed")
    return str(ev(ast.parse(a["expression"],mode="eval").body))

def docker(args):
    if not shutil.which("docker"): return "ERROR: docker unavailable"
    return run(["docker",*args],timeout=180)
def tool_docker_ps(a): return docker(["ps","-a","--format","{{json .}}"])
def tool_docker_images(a): return docker(["images","--format","{{json .}}"])
def tool_docker_exec(a): return docker(["exec",a["container"],"bash","-lc",a["command"]])
def tool_docker_logs(a): return docker(["logs","--tail",str(max(1,min(int(a.get("lines",200)),5000))),a["container"]])
def tool_docker_inspect(a): return docker(["inspect",a["container"]])
def tool_docker_start(a): return docker(["start",a["container"]])
def tool_docker_stop(a): return docker(["stop","-t",str(max(1,min(int(a.get("timeout",10)),120))),a["container"]])
def tool_docker_restart(a): return docker(["restart","-t",str(max(1,min(int(a.get("timeout",10)),120))),a["container"]])

def sqlite_conn(p): return sqlite3.connect(str(p),timeout=30)
def tool_sqlite_tables(a):
    p=path(a["path"],True)
    with sqlite_conn(p) as c:
        return "\n".join(r[0] for r in c.execute("select name from sqlite_master where type='table' order by name"))
def tool_sqlite_schema(a):
    p=path(a["path"],True)
    with sqlite_conn(p) as c:
        rows=c.execute("select sql from sqlite_master where sql is not null order by name").fetchall()
    return "\n\n".join(r[0] for r in rows)
def tool_sqlite_query(a):
    p=path(a["path"],True); q=a["sql"].strip()
    if re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|VACUUM|ATTACH|DETACH)\b",q,re.I): raise ValueError("read-only query tool")
    with sqlite_conn(p) as c:
        cur=c.execute(q); cols=[d[0] for d in cur.description or []]; rows=[dict(zip(cols,r)) for r in cur.fetchmany(max(1,min(int(a.get("limit",500)),5000)))]
    return json.dumps(rows,ensure_ascii=False,default=str)
def tool_sqlite_execute(a):
    p=path(a["path"],True); q=a["sql"].strip()
    with sqlite_conn(p) as c:
        cur=c.execute(q); c.commit()
    return json.dumps({"rowcount":cur.rowcount})
def tool_csv_sql(a):
    text=a.get("csv","")
    fd,p=tempfile.mkstemp(suffix=".csv"); os.close(fd)
    Path(p).write_text(text,encoding="utf-8")
    try:
        try: import duckdb
        except Exception: return "ERROR: duckdb unavailable"
        q=a.get("sql","select * from read_csv_auto(?) limit 100")
        with duckdb.connect() as c: return c.execute(q,[p]).fetchdf().to_json(orient="records",force_ascii=False)
    finally:
        try: os.remove(p)
        except OSError: pass
def tool_json_sql(a):
    try: import duckdb
    except Exception:return "ERROR: duckdb unavailable"
    raw=a.get("data","[]"); obj=json.loads(raw) if isinstance(raw,str) else raw
    with duckdb.connect() as c:
        c.register("data",obj)
        return c.execute(a.get("sql","select * from data limit 100")).fetchdf().to_json(orient="records",force_ascii=False)
def tool_data_profile(a):
    p=path(a["path"],True)
    try: import pandas as pd
    except Exception:return "ERROR: pandas unavailable"
    df=pd.read_csv(p) if p.suffix.lower()==".csv" else pd.read_json(p)
    return df.describe(include="all").to_json()
def tool_parquet_profile(a):
    try: import pandas as pd
    except Exception:return "ERROR: pandas unavailable"
    df=pd.read_parquet(path(a["path"],True)); return json.dumps({"rows":len(df),"cols":len(df.columns),"columns":list(df.columns),"describe":json.loads(df.describe(include="all").to_json())},default=str)

def llama_headers(extra=None):
    h=dict(extra or {}); key=os.environ.get("VANGUARD_API_KEY","").strip()
    if key: h["Authorization"]="Bearer "+key
    return h
def llama_get(a,endpoint):
    port=os.environ.get("LLAMA_PORT","10100"); url=f"http://127.0.0.1:{port}{endpoint}"
    s,h,t=http("GET",url,llama_headers(),None,int(a.get("timeout",20))); return json.dumps({"status":s,"body":json_or_text(t)},ensure_ascii=False)[:MAX_OUTPUT]
def llama_post(a,endpoint,payload):
    port=os.environ.get("LLAMA_PORT","10100"); url=f"http://127.0.0.1:{port}{endpoint}"
    s,h,t=http("POST",url,llama_headers({"Content-Type":"application/json"}),payload,int(a.get("timeout",60))); return json.dumps({"status":s,"body":json_or_text(t)},ensure_ascii=False)[:MAX_OUTPUT]
def tool_llama_health(a): return llama_get(a,"/health")
def tool_llama_props(a): return llama_get(a,"/props")
def tool_llama_slots(a): return llama_get(a,"/slots")
def tool_llama_models(a): return llama_get(a,"/v1/models")
def tool_llama_tools(a): return llama_get(a,"/tools")
def tool_llama_tokenize(a): return llama_post(a,"/tokenize",{"content":a["text"]})
def tool_llama_detokenize(a): return llama_post(a,"/detokenize",{"tokens":a["tokens"]})
def tool_llama_chat_test(a):
    payload={"model":a.get("model",os.environ.get("VANGUARD_MODEL","local-model")),
             "messages":[{"role":"user","content":a["prompt"]}],"temperature":0,"max_tokens":max(1,min(int(a.get("max_tokens",128)),2048))}
    return llama_post(a,"/v1/chat/completions",payload)
def tool_llama_completion_test(a):
    payload={"prompt":a["prompt"],"temperature":0,"n_predict":max(1,min(int(a.get("max_tokens",128)),2048))}
    return llama_post(a,"/completion",payload)
def tool_llama_props_set(a):
    return llama_post(a,"/props",a.get("props") if isinstance(a.get("props"),dict) else json.loads(a.get("props","{}")))
def tool_llama_slot_save(a):
    return llama_post(a,"/slots/"+str(a["slot_id"])+"?action=save",{"filename":a["filename"]})
def tool_llama_slot_restore(a):
    return llama_post(a,"/slots/"+str(a["slot_id"])+"?action=restore",{"filename":a["filename"]})

def vanguard_file(name): return ROOT/"run"/name
def tool_vanguard_status(a):
    out={}
    for name in ("llama","control","mission","watchdog"):
        f=vanguard_file(name+".pid")
        try:
            pid=int(f.read_text().strip()); os.kill(pid,0); out[name]={"pid":pid,"alive":True}
        except Exception: out[name]={"alive":False}
    return json.dumps(out,ensure_ascii=False)
def tool_vanguard_logs(a):
    name=a.get("service","llama"); name = "llama-server" if name == "llama" else name; p=ROOT/"logs"/f"{name}.log"
    return tool_fs_tail({"path":str(p),"lines":a.get("lines",200)}) if p.exists() else "log missing"
def tool_vanguard_doctor(a):
    checks={}
    checks["llama"]=json_or_text(tool_llama_health({}))
    checks["tools"]=json_or_text(tool_llama_tools({}))
    checks["disk"]=shutil.disk_usage(ROOT)._asdict()
    checks["python"]=sys.version
    return json.dumps(checks,ensure_ascii=False,default=str)[:MAX_OUTPUT]
def tool_vanguard_selftest(a):
    checks={}
    for n,fn,args in [("health",tool_llama_health,{}),("tools",tool_llama_tools,{}),("filesystem",tool_fs_stat,{"path":"/workspace"})]:
        try: checks[n]={"ok":True,"result":clip(fn(args),5000)}
        except Exception as e: checks[n]={"ok":False,"error":str(e)}
    return json.dumps(checks,ensure_ascii=False)
def tool_vanguard_state(a):
    return json.dumps({"root":str(ROOT),"config":os.environ.get("VANGUARD_CONFIG_DIR"),
                       "ctx":os.environ.get("CTX_SIZE"),"model":os.environ.get("VANGUARD_MODEL")},ensure_ascii=False)
def tool_vanguard_restart_service(a):
    name=a.get("service","control")
    if name not in {"control","mission"}: return "Only control/mission restart is supported safely from a live model server."
    script=ROOT/"control"/"control.py" if name=="control" else ROOT/"maximum"/"mission_supervisor.py"
    venv=ROOT/"vanguard_advanced_venv" if name=="control" else ROOT/"vanguard_max_venv"
    pidf=ROOT/"run"/f"{name}.pid"
    try:
        pid=int(pidf.read_text()); os.kill(pid,15)
    except Exception: pass
    return run(["bash","-lc",f"nohup {shlex.quote(str(venv/'bin/python'))} {shlex.quote(str(script))} >/workspace/logs/{name}.log 2>&1 & echo $! > {shlex.quote(str(pidf))}"],timeout=30)

STATE_FILE=ROOT/"vanguard_state"/"mega_state.json"
def load_state():
    STATE_FILE.parent.mkdir(parents=True,exist_ok=True)
    try:return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:return {"notes":[],"todo":[],"tasks":[],"schedules":[]}
def save_state(s): STATE_FILE.write_text(json.dumps(s,ensure_ascii=False,indent=2),encoding="utf-8")
def tool_note_save(a):
    s=load_state(); x={"id":hashlib.sha1((str(time.time())+a["text"]).encode()).hexdigest()[:10],"title":a.get("title","note"),"text":a["text"],"tags":a.get("tags",""),"created":time.time()}; s["notes"].append(x); save_state(s); return json.dumps(x,ensure_ascii=False)
def tool_note_list(a):
    s=load_state(); return json.dumps(s["notes"][-max(1,min(int(a.get("limit",50)),500)):],ensure_ascii=False)
def tool_note_delete(a):
    s=load_state(); old=len(s["notes"]); s["notes"]=[x for x in s["notes"] if x["id"]!=a["id"]]; save_state(s); return f"deleted {old-len(s['notes'])}"
def tool_todo_add(a):
    s=load_state(); x={"id":hashlib.sha1((str(time.time())+a["item"]).encode()).hexdigest()[:10],"item":a["item"],"status":"open","created":time.time()}; s["todo"].append(x); save_state(s); return json.dumps(x,ensure_ascii=False)
def tool_todo_list(a): return json.dumps(load_state()["todo"],ensure_ascii=False)
def tool_todo_done(a):
    s=load_state()
    for x in s["todo"]:
        if x["id"]==a["id"]: x["status"]="done"
    save_state(s); return "ok"
def tool_todo_remove(a):
    s=load_state(); s["todo"]=[x for x in s["todo"] if x["id"]!=a["id"]]; save_state(s); return "ok"
def tool_task_create(a):
    s=load_state(); x={"id":hashlib.sha1((str(time.time())+a["task"]).encode()).hexdigest()[:10],"task":a["task"],"status":"queued","priority":a.get("priority",50),"created":time.time()}; s["tasks"].append(x); save_state(s); return json.dumps(x)
def tool_task_list(a): return json.dumps(load_state()["tasks"],ensure_ascii=False)
def tool_task_get(a):
    for x in load_state()["tasks"]:
        if x["id"]==a["id"]: return json.dumps(x)
    return "not found"
def tool_schedule_add(a):
    s=load_state(); x={"id":hashlib.sha1((str(time.time())+a["task"]).encode()).hexdigest()[:10],"task":a["task"],"interval_seconds":int(a.get("interval_seconds",3600)),"enabled":True,"created":time.time()}; s["schedules"].append(x); save_state(s); return json.dumps(x)
def tool_schedule_list(a): return json.dumps(load_state()["schedules"],ensure_ascii=False)
def tool_schedule_remove(a):
    s=load_state(); s["schedules"]=[x for x in s["schedules"] if x["id"]!=a["id"]]; save_state(s); return "ok"
def tool_artifact_register(a):
    p=path(a["path"],True); meta={"id":hashlib.sha1(str(time.time()).encode()).hexdigest()[:10],"path":str(p),"sha256":hash_file(p),"size":p.stat().st_size,"kind":a.get("kind","file"),"created":time.time()}
    s=load_state(); s.setdefault("artifacts",[]).append(meta); save_state(s); return json.dumps(meta)
def tool_artifact_verify(a):
    p=path(a["path"],True); actual=hash_file(p); expected=a.get("sha256",""); return json.dumps({"actual":actual,"expected":expected,"matches":bool(expected and actual.lower()==expected.lower())})
def tool_artifact_list(a): return json.dumps(load_state().get("artifacts",[])[-max(1,min(int(a.get("limit",100)),500)):],ensure_ascii=False)
def tool_artifact_manifest(a): return tool_archive_manifest(a)
def tool_artifact_bundle(a):
    return tool_archive_create_zip({"src":a["path"],"archive_path":a["archive_path"]})

TOOLS={}
def S(t,desc,default=None,enum=None):
    if isinstance(t,list):
        d={"anyOf":[{"type":x} for x in t],"description":desc}
    else:
        d={"type":t,"description":desc}
    if default is not None:d["default"]=default
    if enum is not None:d["enum"]=enum
    return d
# Explicit MCP tool annotations (readOnly / destructive / idempotent / openWorld) for every tool.
ANNOTATIONS = {
    "fs_list_dir": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "fs_tree": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "fs_read_file": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "fs_read_text_range": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "fs_head": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "fs_tail": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "fs_write_file": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "fs_append_file": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
    "fs_patch_file": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
    "fs_replace_regex": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
    "fs_delete": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "fs_copy": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "fs_move": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
    "fs_mkdir": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "fs_touch": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "fs_stat": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "fs_hash": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "fs_find": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "fs_glob": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "fs_grep": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "fs_diff": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "fs_read_json": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "fs_write_json": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "fs_disk_usage": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "fs_chmod": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "text_regex_search": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_regex_replace": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_split": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_join": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_word_count": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_stats": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_extract_urls": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_extract_emails": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_base64_encode": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_base64_decode": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_url_encode": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_url_decode": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_json_format": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_json_minify": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_yaml_parse": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_csv_profile": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_csv_to_json": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_csv_filter": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_markdown_toc": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_markdown_strip": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_html_to_text": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_diff": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "text_similarity": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "archive_list": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "archive_create_zip": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "archive_extract_zip": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "archive_create_tar": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "archive_extract_tar": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "archive_gzip": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "archive_gunzip": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "archive_manifest": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "net_http_get": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    "net_http_head": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    "net_http_json": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    "net_http_download": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
    "net_dns_lookup": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    "net_dns_reverse": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    "net_tcp_check": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    "net_port_scan_local": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "net_url_parse": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "net_url_join": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "net_ping": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    "net_trace_route": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    "net_public_ip": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    "net_fetch_text": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    "net_search": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    "net_news": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    "net_places": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    "net_links": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    "net_sitemap": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    "sys_info": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "sys_gpu_info": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "sys_gpu_processes": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "sys_cpu_info": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "sys_memory_info": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "sys_disk_info": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "sys_env_list": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "sys_env_get": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "sys_process_list": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "sys_process_kill": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "sys_process_start": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
    "sys_service_status": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "sys_port_listen": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "sys_uptime": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "sys_kernel": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "sys_load": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "sys_sleep": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "sys_watch_file": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "git_status": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "git_diff": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "git_log": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "git_show": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "git_branches": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "git_branch_create": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
    "git_checkout": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
    "git_commit": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
    "git_stash": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
    "git_fetch": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    "git_pull": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
    "git_add": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
    "git_remotes": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "git_tags": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "git_blame": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "git_revert_file": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "py_run": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
    "py_compile": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "py_unittest": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
    "py_pip_install": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    "py_pip_list": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "py_venv": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "py_module_check": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "py_ast_check": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "py_eval": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
    "docker_ps": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "docker_images": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "docker_exec": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
    "docker_logs": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "docker_inspect": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "docker_start": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "docker_stop": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "docker_restart": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "sqlite_tables": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "sqlite_schema": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "sqlite_query": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "sqlite_execute": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
    "csv_sql": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "json_sql": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "data_profile": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "parquet_profile": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "llama_health": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "llama_props": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "llama_slots": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "llama_models": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "llama_tools": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "llama_tokenize": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "llama_detokenize": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "llama_chat_test": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "llama_completion_test": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "llama_props_set": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "llama_slot_save": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "llama_slot_restore": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "vanguard_status": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "vanguard_logs": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "vanguard_doctor": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "vanguard_selftest": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "vanguard_state": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "vanguard_restart_service": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "note_save": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
    "note_list": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "note_delete": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "todo_add": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
    "todo_list": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "todo_done": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "todo_remove": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "task_create": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
    "task_list": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "task_get": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "schedule_add": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
    "schedule_list": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "schedule_remove": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    "artifact_register": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "artifact_verify": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "artifact_list": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "artifact_manifest": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "artifact_bundle": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
}

def reg(name,desc,props,required,fn):
    if name not in ANNOTATIONS: raise KeyError(f"missing annotations for tool {name}")
    TOOLS[name]={"name":name,"description":desc,"inputSchema":{"type":"object","properties":props,"required":required,"additionalProperties":False},
                 "annotations":dict(ANNOTATIONS[name]),"fn":fn}

# Filesystem / text / archive
reg("fs_list_dir","List direct children of a workspace path.",{"path":S("string","Workspace path.","/workspace"),"depth":S("integer","Depth cap.",2)},[],tool_fs_list_dir)
reg("fs_tree","Return a compact recursive tree.",{"path":S("string","Workspace path.","/workspace"),"max_items":S("integer","Maximum entries.",1000),"ignore":S("array","Directory names to skip.")},[],tool_fs_tree)
reg("fs_read_file","Read UTF-8 text from a workspace file.",{"path":S("string","File path."),"start":S("integer","Character offset.",0),"max_chars":S("integer","Maximum characters.",40000)},["path"],tool_fs_read_file)
reg("fs_read_text_range","Read numbered source lines.",{"path":S("string","File path."),"start_line":S("integer","First line.",1),"end_line":S("integer","Last line.",200)},["path"],tool_fs_read_text_range)
reg("fs_head","Read the first N lines.",{"path":S("string","File path."),"lines":S("integer","Line count.",100)},["path"],tool_fs_head)
reg("fs_tail","Read the last N lines.",{"path":S("string","File path."),"lines":S("integer","Line count.",100)},["path"],tool_fs_tail)
reg("fs_write_file","Write or append text.",{"path":S("string","Destination path."),"content":S("string","Text content."),"mode":S("string","overwrite or append.","overwrite",["overwrite","append"])},["path","content"],tool_fs_write_file)
reg("fs_append_file","Append text to a file.",{"path":S("string","Destination path."),"content":S("string","Text to append.")},["path","content"],tool_fs_append_file)
reg("fs_patch_file","Replace exact text in a file.",{"path":S("string","File path."),"old":S("string","Exact old text."),"new":S("string","Replacement text."),"count":S("integer","Max replacements; 0 means all.",1)},["path","old","new"],tool_fs_patch_file)
reg("fs_replace_regex","Regex replacement in a file.",{"path":S("string","File path."),"pattern":S("string","Python regex."),"replacement":S("string","Replacement."),"count":S("integer","Max replacements; 0 means all.",0)},["path","pattern","replacement"],tool_fs_replace_regex)
reg("fs_delete","Delete a file or directory.",{"path":S("string","Workspace path.")},["path"],tool_fs_delete)
reg("fs_copy","Copy a file or directory.",{"src":S("string","Source path."),"dst":S("string","Destination path.")},["src","dst"],tool_fs_copy)
reg("fs_move","Move a file or directory.",{"src":S("string","Source path."),"dst":S("string","Destination path.")},["src","dst"],tool_fs_move)
reg("fs_mkdir","Create a directory tree.",{"path":S("string","Directory path.")},["path"],tool_fs_mkdir)
reg("fs_touch","Create or update a file timestamp.",{"path":S("string","File path.")},["path"],tool_fs_touch)
reg("fs_stat","Return file metadata.",{"path":S("string","Workspace path.")},["path"],tool_fs_stat)
reg("fs_hash","Hash a file.",{"path":S("string","File path."),"algorithm":S("string","Hash algorithm.","sha256",["sha256","sha1","md5"])},["path"],tool_fs_hash)
reg("fs_find","Find files by glob-like basename/path.",{"path":S("string","Search root.","/workspace"),"pattern":S("string","Pattern.","*"),"limit":S("integer","Result cap.",500)},[],tool_fs_find)
reg("fs_glob","Run pathlib glob.",{"path":S("string","Search root.","/workspace"),"pattern":S("string","Glob pattern.","**/*"),"limit":S("integer","Result cap.",500)},[],tool_fs_glob)
reg("fs_grep","Regex search across workspace text files.",{"path":S("string","File or directory.","/workspace"),"pattern":S("string","Regex."),"ignore_case":S("boolean","Case-insensitive.",False),"limit":S("integer","Result cap.",200)},["pattern"],tool_fs_grep)
reg("fs_diff","Unified diff between two files.",{"path_a":S("string","First file."),"path_b":S("string","Second file.")},["path_a","path_b"],tool_fs_diff)
reg("fs_read_json","Read and pretty-print JSON.",{"path":S("string","JSON file.")},["path"],tool_fs_read_json)
reg("fs_write_json","Write a JSON value.",{"path":S("string","JSON file."),"value":S(["object","array","string","number","boolean","null"],"JSON value.")},["path","value"],tool_fs_write_json)
reg("fs_disk_usage","Return filesystem usage.",{"path":S("string","Path.","/workspace")},[],tool_fs_disk_usage)
reg("fs_chmod","Change POSIX mode bits.",{"path":S("string","File path."),"mode":S("string","Octal mode, e.g. 755.")},["path","mode"],tool_fs_chmod)

reg("text_regex_search","Find regex matches in text.",{"text":S("string","Input text."),"pattern":S("string","Regex."),"ignore_case":S("boolean","Ignore case.",False)},["text","pattern"],tool_text_regex_search)
reg("text_regex_replace","Regex replacement in text.",{"text":S("string","Input text."),"pattern":S("string","Regex."),"replacement":S("string","Replacement."),"count":S("integer","Max replacements; 0 means all.",0),"ignore_case":S("boolean","Ignore case.",False)},["text","pattern","replacement"],tool_text_regex_replace)
reg("text_split","Split text into groups.",{"text":S("string","Text."),"separator":S("string","Separator.","\\n"),"chunk_size":S("integer","Items per chunk.",100)},["text"],tool_text_split)
reg("text_join","Join strings with a separator.",{"items":S("array","Strings to join."),"separator":S("string","Separator.","\\n")},["items"],tool_text_join)
reg("text_word_count","Count chars, words and lines.",{"text":S("string","Text.")},["text"],tool_text_word_count)
reg("text_stats","Return word frequency statistics.",{"text":S("string","Text."),"top":S("integer","Top terms.",20)},["text"],tool_text_stats)
reg("text_extract_urls","Extract URLs from text.",{"text":S("string","Text.")},["text"],tool_text_extract_urls)
reg("text_extract_emails","Extract email addresses.",{"text":S("string","Text.")},["text"],tool_text_extract_emails)
reg("text_base64_encode","Base64 encode UTF-8 text.",{"text":S("string","Text.")},["text"],tool_text_b64e)
reg("text_base64_decode","Base64 decode UTF-8 text.",{"data":S("string","Base64 data.")},["data"],tool_text_b64d)
reg("text_url_encode","Percent-encode text.",{"text":S("string","Text.")},["text"],tool_text_url_encode)
reg("text_url_decode","Percent-decode text.",{"text":S("string","Encoded text.")},["text"],tool_text_url_decode)
reg("text_json_format","Pretty-print JSON.",{"text":S("string","JSON text.")},["text"],tool_text_json_format)
reg("text_json_minify","Minify JSON.",{"text":S("string","JSON text.")},["text"],tool_text_json_minify)
reg("text_yaml_parse","Parse YAML to JSON.",{"text":S("string","YAML text.")},["text"],tool_text_yaml_parse)
reg("text_csv_profile","Profile CSV text.",{"text":S("string","CSV text.")},["text"],tool_text_csv_profile)
reg("text_csv_to_json","Convert CSV text to JSON.",{"text":S("string","CSV text.")},["text"],tool_text_csv_to_json)
reg("text_csv_filter","Filter CSV rows by exact value.",{"text":S("string","CSV text."),"column":S("string","Column name."),"equals":S("string","Exact value.")},["text","column","equals"],tool_text_csv_filter)
reg("text_markdown_toc","Build a Markdown table of contents.",{"text":S("string","Markdown text.")},["text"],tool_text_markdown_toc)
reg("text_markdown_strip","Strip common Markdown markup.",{"text":S("string","Markdown text.")},["text"],tool_text_markdown_strip)
reg("text_html_to_text","Strip HTML to readable text.",{"html":S("string","HTML text.")},["html"],tool_text_html_to_text)
reg("text_diff","Diff two text strings.",{"a":S("string","First text."),"b":S("string","Second text.")},["a","b"],tool_text_diff)
reg("text_similarity","Measure SequenceMatcher similarity.",{"a":S("string","First text."),"b":S("string","Second text.")},["a","b"],tool_text_similarity)

reg("archive_list","List files in zip/tar archives.",{"path":S("string","Archive path.")},["path"],tool_archive_list)
reg("archive_create_zip","Create a ZIP archive.",{"src":S("string","File or directory."),"archive_path":S("string","Destination ZIP.")},["src","archive_path"],tool_archive_create_zip)
reg("archive_extract_zip","Extract a ZIP inside workspace.",{"path":S("string","ZIP path."),"destination":S("string","Output directory.","/workspace/extracted")},["path"],tool_archive_extract_zip)
reg("archive_create_tar","Create a tar archive.",{"src":S("string","File or directory."),"archive_path":S("string","Destination archive."),"compression":S("string","tar, gz, bz2 or xz.","gz",["tar","gz","bz2","xz"])},["src","archive_path"],tool_archive_create_tar)
reg("archive_extract_tar","Extract a tar archive.",{"path":S("string","Tar path."),"destination":S("string","Output directory.","/workspace/extracted")},["path"],tool_archive_extract_tar)
reg("archive_gzip","Gzip a file.",{"src":S("string","Source file."),"dst":S("string","Destination .gz."),"level":S("integer","Compression level.",6)},["src","dst"],tool_archive_gzip)
reg("archive_gunzip","Decompress a .gz file.",{"src":S("string","Source .gz."),"dst":S("string","Destination.")},["src","dst"],tool_archive_gunzip)
reg("archive_manifest","Create a SHA-256 manifest.",{"path":S("string","Root path.","/workspace"),"limit":S("integer","File cap.",10000)},[],tool_archive_manifest)

# network
reg("net_http_get","HTTP GET and return body.",{"url":S("string","HTTP(S) URL."),"timeout":S("integer","Timeout seconds.",30),"max_chars":S("integer","Response cap.",30000)},["url"],tool_net_http_get)
reg("net_http_head","HTTP HEAD request.",{"url":S("string","HTTP(S) URL."),"timeout":S("integer","Timeout seconds.",30)},["url"],tool_net_http_head)
reg("net_http_json","General JSON/text HTTP request.",{"url":S("string","HTTP(S) URL."),"method":S("string","HTTP method.","GET"),"headers":S("object","HTTP headers.",{}),"body":S(["object","array","string","null"],"Optional body."),"timeout":S("integer","Timeout seconds.",30)},["url"],tool_net_http_json)
reg("net_http_download","Download a URL to workspace.",{"url":S("string","HTTP(S) URL."),"path":S("string","Destination path."),"timeout":S("integer","Timeout seconds.",120)},["url","path"],tool_net_http_download)
reg("net_dns_lookup","Resolve a hostname.",{"host":S("string","Hostname."),"port":S(["integer","string"],"Port.",80)},["host"],tool_net_dns_lookup)
reg("net_dns_reverse","Reverse-resolve an IP.",{"ip":S("string","IP address.")},["ip"],tool_net_dns_reverse)
reg("net_tcp_check","Check one TCP port.",{"host":S("string","Hostname or IP."),"port":S("integer","TCP port."),"timeout":S("integer","Timeout.",5)},["host","port"],tool_net_tcp_check)
reg("net_port_scan_local","Scan a local TCP range.",{"host":S("string","Target host.","127.0.0.1"),"start":S("integer","First port.",1),"end":S("integer","Last port.",1024)},[],tool_net_port_scan_local)
reg("net_url_parse","Parse a URL.",{"url":S("string","URL.")},["url"],tool_net_url_parse)
reg("net_url_join","Resolve a relative URL.",{"base":S("string","Base URL."),"relative":S("string","Relative URL.")},["base","relative"],tool_net_url_join)
reg("net_ping","Ping a host.",{"host":S("string","Host."),"count":S("integer","Ping count.",3)},["host"],tool_net_ping)
reg("net_trace_route","Trace route to a host.",{"host":S("string","Host.")},["host"],tool_net_trace_route)
reg("net_public_ip","Return the public IPv4 address.",{},[],tool_net_public_ip)
reg("net_fetch_text","Fetch a webpage and strip HTML.",{"url":S("string","HTTP(S) URL."),"timeout":S("integer","Timeout.",30),"max_chars":S("integer","Text cap.",50000)},["url"],tool_net_fetch_text)
reg("net_search","Search Google via Serper.",{"query":S("string","Search query."),"num_results":S("integer","Result count.",10),"page":S("integer","Result page.",1)},["query"],tool_net_search)
reg("net_news","Search current news via Serper.",{"query":S("string","News query."),"num_results":S("integer","Result count.",10),"page":S("integer","Result page.",1)},["query"],tool_net_news)
reg("net_places","Search places via Serper.",{"query":S("string","Places query."),"num_results":S("integer","Result count.",10),"page":S("integer","Result page.",1)},["query"],tool_net_places)
reg("net_links","Extract links from a webpage.",{"url":S("string","HTTP(S) URL."),"limit":S("integer","Result cap.",500)},["url"],tool_net_links)
reg("net_sitemap","Extract URLs from a sitemap.",{"url":S("string","Sitemap URL.")},["url"],tool_net_sitemap)

# system
reg("sys_info","Return platform and disk facts.",{},[],tool_sys_info)
reg("sys_gpu_info","Return NVIDIA GPU telemetry.",{},[],tool_sys_gpu_info)
reg("sys_gpu_processes","Return NVIDIA GPU processes.",{"samples":S("integer","pmon sample count.",1)},[],tool_sys_gpu_processes)
reg("sys_cpu_info","Return CPU topology.",{},[],tool_sys_cpu_info)
reg("sys_memory_info","Return RAM statistics.",{},[],tool_sys_memory_info)
reg("sys_disk_info","Return workspace disk usage.",{"path":S("string","Path.","/workspace")},[],tool_sys_disk_info)
reg("sys_env_list","List environment variables with secrets redacted.",{"pattern":S("string","Optional substring.")},[],tool_sys_env_list)
reg("sys_env_get","Read one environment variable.",{"name":S("string","Variable name.")},["name"],tool_sys_env_get)
reg("sys_process_list","List running processes.",{"pattern":S("string","Optional filter."),"limit":S("integer","Result cap.",200)},[],tool_sys_process_list)
reg("sys_process_kill","Send a signal to a process.",{"pid":S("integer","PID."),"signal":S("integer","POSIX signal.",15)},["pid"],tool_sys_process_kill)
reg("sys_process_start","Start a detached shell command.",{"command":S("string","Shell command."),"cwd":S("string","Workspace working directory.","/workspace")},["command"],tool_sys_process_start)
reg("sys_service_status","Probe core Vanguard ports.",{},[],tool_sys_service_status)
reg("sys_port_listen","Show listening sockets.",{},[],tool_sys_port_listen)
reg("sys_uptime","Return host uptime.",{},[],tool_sys_uptime)
reg("sys_kernel","Return kernel information.",{},[],tool_sys_kernel)
reg("sys_load","Return system load averages.",{},[],tool_sys_load)
reg("sys_sleep","Sleep for a short interval.",{"seconds":S("number","Seconds.",1)},[],tool_sys_sleep)
reg("sys_watch_file","Wait for a file hash to change.",{"path":S("string","File path."),"timeout":S("integer","Timeout seconds.",60),"interval":S("number","Poll interval.",1)},["path"],tool_sys_watch_file)

# git
reg("git_status","Show Git status.",{"path":S("string","Repository path.","/workspace"),"timeout":S("integer","Timeout.",120)},[],tool_git_status)
reg("git_diff","Show Git diff.",{"path":S("string","Repository path.","/workspace"),"cached":S("boolean","Show staged diff.",False)},[],tool_git_diff)
reg("git_log","Show recent Git commits.",{"path":S("string","Repository path.","/workspace"),"count":S("integer","Commit count.",30)},[],tool_git_log)
reg("git_show","Show one Git revision.",{"path":S("string","Repository path.","/workspace"),"ref":S("string","Revision.","HEAD")},[],tool_git_show)
reg("git_branches","List Git branches.",{"path":S("string","Repository path.","/workspace")},[],tool_git_branches)
reg("git_branch_create","Create a branch.",{"path":S("string","Repository path.","/workspace"),"name":S("string","Branch name."),"start_point":S("string","Starting ref.","HEAD")},["name"],tool_git_branch_create)
reg("git_checkout","Checkout a branch/ref.",{"path":S("string","Repository path.","/workspace"),"branch":S("string","Branch or ref.")},["branch"],tool_git_checkout)
reg("git_commit","Commit tracked changes.",{"path":S("string","Repository path.","/workspace"),"message":S("string","Commit message.")},["message"],tool_git_commit)
reg("git_stash","Run a Git stash action.",{"path":S("string","Repository path.","/workspace"),"action":S("string","Git stash action.","push")},[],tool_git_stash)
reg("git_fetch","Fetch all Git remotes.",{"path":S("string","Repository path.","/workspace")},[],tool_git_fetch)
reg("git_pull","Fast-forward pull.",{"path":S("string","Repository path.","/workspace")},[],tool_git_pull)
reg("git_add","Stage Git paths.",{"path":S("string","Repository path.","/workspace"),"files":S("array","Paths to stage.")},["files"],tool_git_add)
reg("git_remotes","List Git remotes.",{"path":S("string","Repository path.","/workspace")},[],tool_git_remotes)
reg("git_tags","List Git tags.",{"path":S("string","Repository path.","/workspace")},[],tool_git_tags)
reg("git_blame","Show line blame.",{"path":S("string","Repository path.","/workspace"),"file":S("string","Repository-relative file."),"start":S("integer","Start line.",1),"lines":S("integer","Line count.",20)},["file"],tool_git_blame)
reg("git_revert_file","Discard working changes to one file.",{"path":S("string","Repository path.","/workspace"),"file":S("string","Repository-relative file.")},["file"],tool_git_revert_file)

# Python
reg("py_run","Run isolated Python code.",{"code":S("string","Python code."),"cwd":S("string","Workspace cwd.","/workspace"),"timeout":S("integer","Timeout.",60)},["code"],tool_py_run)
reg("py_compile","Compile-check one Python file.",{"path":S("string","Python file.")},["path"],tool_py_compile)
reg("py_unittest","Run unittest discovery.",{"path":S("string","Test root.","/workspace"),"timeout":S("integer","Timeout.",300)},[],tool_py_unittest)
reg("py_pip_install","Install one pip requirement.",{"package":S("string","Package or requirement.")},["package"],tool_py_pip_install)
reg("py_pip_list","List installed pip packages.",{},[],tool_py_pip_list)
reg("py_venv","Create a Python virtualenv.",{"path":S("string","Virtualenv path.")},["path"],tool_py_venv)
reg("py_module_check","Check whether a Python module imports.",{"module":S("string","Module name.")},["module"],tool_py_module_check)
reg("py_ast_check","Parse Python source without running it.",{"code":S("string","Python source.")},["code"],tool_py_ast)
reg("py_eval","Evaluate safe numeric arithmetic.",{"expression":S("string","Arithmetic expression.")},["expression"],tool_py_eval)

# Docker
reg("docker_ps","List Docker containers.",{},[],tool_docker_ps)
reg("docker_images","List Docker images.",{},[],tool_docker_images)
reg("docker_exec","Run a command in a container.",{"container":S("string","Container name/id."),"command":S("string","Shell command.")},["container","command"],tool_docker_exec)
reg("docker_logs","Return container logs.",{"container":S("string","Container name/id."),"lines":S("integer","Line cap.",200)},["container"],tool_docker_logs)
reg("docker_inspect","Inspect a Docker object.",{"container":S("string","Container/image name/id.")},["container"],tool_docker_inspect)
reg("docker_start","Start a container.",{"container":S("string","Container name/id.")},["container"],tool_docker_start)
reg("docker_stop","Stop a container.",{"container":S("string","Container name/id."),"timeout":S("integer","Grace period.",10)},["container"],tool_docker_stop)
reg("docker_restart","Restart a container.",{"container":S("string","Container name/id."),"timeout":S("integer","Grace period.",10)},["container"],tool_docker_restart)

# Data
reg("sqlite_tables","List SQLite tables.",{"path":S("string","SQLite file.")},["path"],tool_sqlite_tables)
reg("sqlite_schema","Show SQLite schema.",{"path":S("string","SQLite file.")},["path"],tool_sqlite_schema)
reg("sqlite_query","Run a read-only SQLite query.",{"path":S("string","SQLite file."),"sql":S("string","SELECT/WITH query."),"limit":S("integer","Row cap.",500)},["path","sql"],tool_sqlite_query)
reg("sqlite_execute","Run a SQLite statement.",{"path":S("string","SQLite file."),"sql":S("string","SQL statement.")},["path","sql"],tool_sqlite_execute)
reg("csv_sql","Query CSV text with DuckDB.",{"csv":S("string","CSV text."),"sql":S("string","DuckDB SQL.","select * from read_csv_auto(?) limit 100")},["csv","sql"],tool_csv_sql)
reg("json_sql","Query JSON rows with DuckDB.",{"data":S("string","JSON array text."),"sql":S("string","DuckDB SQL.","select * from data limit 100")},["data","sql"],tool_json_sql)
reg("data_profile","Profile a CSV/JSON data file.",{"path":S("string","Data file.")},["path"],tool_data_profile)
reg("parquet_profile","Profile a Parquet file.",{"path":S("string","Parquet file.")},["path"],tool_parquet_profile)

# llama / Vanguard
reg("llama_health","Check llama-server health.",{},[],tool_llama_health)
reg("llama_props","Read llama-server properties.",{},[],tool_llama_props)
reg("llama_slots","Inspect llama-server slots.",{},[],tool_llama_slots)
reg("llama_models","List OpenAI-compatible models.",{},[],tool_llama_models)
reg("llama_tools","List all tools visible to llama-server.",{},[],tool_llama_tools)
reg("llama_tokenize","Tokenize text using llama-server.",{"text":S("string","Text.")},["text"],tool_llama_tokenize)
reg("llama_detokenize","Detokenize token IDs.",{"tokens":S("array","Token IDs.")},["tokens"],tool_llama_detokenize)
reg("llama_chat_test","Send a deterministic chat smoke test.",{"prompt":S("string","User prompt."),"max_tokens":S("integer","Generation cap.",128)},["prompt"],tool_llama_chat_test)
reg("llama_completion_test","Send a completion smoke test.",{"prompt":S("string","Prompt."),"max_tokens":S("integer","Generation cap.",128)},["prompt"],tool_llama_completion_test)
reg("llama_props_set","Change supported llama-server properties.",{"props":S("object","Properties object.")},["props"],tool_llama_props_set)
reg("llama_slot_save","Save a llama-server slot cache.",{"slot_id":S("integer","Slot id."),"filename":S("string","Save filename.")},["slot_id","filename"],tool_llama_slot_save)
reg("llama_slot_restore","Restore a llama-server slot cache.",{"slot_id":S("integer","Slot id."),"filename":S("string","Cache filename.")},["slot_id","filename"],tool_llama_slot_restore)
reg("vanguard_status","Check Vanguard service PIDs.",{},[],tool_vanguard_status)
reg("vanguard_logs","Tail one Vanguard service log.",{"service":S("string","Service log name.","llama"),"lines":S("integer","Line cap.",200)},[],tool_vanguard_logs)
reg("vanguard_doctor","Run a compact Vanguard diagnostic.",{},[],tool_vanguard_doctor)
reg("vanguard_selftest","Run WebUI/server/filesystem smoke tests.",{},[],tool_vanguard_selftest)
reg("vanguard_state","Return important Vanguard runtime state.",{},[],tool_vanguard_state)
reg("vanguard_restart_service","Restart the control or mission service.",{"service":S("string","Service name.","control",["control","mission"])},[],tool_vanguard_restart_service)

# durable state
reg("note_save","Save a persistent note.",{"text":S("string","Note text."),"title":S("string","Note title.","note"),"tags":S("string","Comma-separated tags.","")},["text"],tool_note_save)
reg("note_list","List recent persistent notes.",{"limit":S("integer","Note cap.",50)},[],tool_note_list)
reg("note_delete","Delete a note by id.",{"id":S("string","Note id.")},["id"],tool_note_delete)
reg("todo_add","Add a persistent todo item.",{"item":S("string","Todo text.")},["item"],tool_todo_add)
reg("todo_list","List persistent todos.",{},[],tool_todo_list)
reg("todo_done","Mark a todo done.",{"id":S("string","Todo id.")},["id"],tool_todo_done)
reg("todo_remove","Remove a todo.",{"id":S("string","Todo id.")},["id"],tool_todo_remove)
reg("task_create","Create a durable task record.",{"task":S("string","Task text."),"priority":S("integer","Priority.",50)},["task"],tool_task_create)
reg("task_list","List durable task records.",{},[],tool_task_list)
reg("task_get","Get a durable task.",{"id":S("string","Task id.")},["id"],tool_task_get)
reg("schedule_add","Persist a simple interval schedule.",{"task":S("string","Task text."),"interval_seconds":S("integer","Interval seconds.",3600)},["task"],tool_schedule_add)
reg("schedule_list","List interval schedules.",{},[],tool_schedule_list)
reg("schedule_remove","Remove an interval schedule.",{"id":S("string","Schedule id.")},["id"],tool_schedule_remove)
reg("artifact_register","Register a file artifact with SHA-256.",{"path":S("string","Artifact path."),"kind":S("string","Artifact kind.","file")},["path"],tool_artifact_register)
reg("artifact_verify","Verify an artifact hash.",{"path":S("string","Artifact path."),"sha256":S("string","Expected SHA-256.")},["path","sha256"],tool_artifact_verify)
reg("artifact_list","List registered artifacts.",{"limit":S("integer","Artifact cap.",100)},[],tool_artifact_list)
reg("artifact_manifest","Create a hash manifest for a directory.",{"path":S("string","Root path.","/workspace"),"limit":S("integer","File cap.",10000)},[],tool_artifact_manifest)
reg("artifact_bundle","Zip a file or directory.",{"path":S("string","Source path."),"archive_path":S("string","Destination zip.")},["path","archive_path"],tool_artifact_bundle)

# MCP server
def ok_result(text): return {"content":[{"type":"text","text":clip(redact(text))}]}
def err_result(text): return {"isError":True,"content":[{"type":"text","text":"ERROR: "+clip(redact(text))}]}

def dispatch(name,args):
    spec=TOOLS.get(name)
    if not spec: return err_result(f"unknown tool: {name}")
    try:
        return ok_result(spec["fn"](args or {}))
    except Exception as e:
        log(f"{name}: {type(e).__name__}: {e}")
        return err_result(f"{type(e).__name__}: {e}")

def send(obj):
    sys.stdout.write(json.dumps(obj,ensure_ascii=False,separators=(",",":"))+"\n"); sys.stdout.flush()

def main():
    log(f"mega MCP starting with {len(TOOLS)} tools")
    for line in sys.stdin:
        line=line.strip()
        if not line: continue
        try:
            req=json.loads(line)
            method=req.get("method","")
            rid=req.get("id")
            if method=="initialize":
                send({"jsonrpc":"2.0","id":rid,"result":{
                    "protocolVersion":req.get("params",{}).get("protocolVersion","2025-06-18"),
                    "capabilities":{"tools":{"listChanged":False}},
                    "serverInfo":{"name":"vanguard-mega","version":"7.0.0"}}})
            elif method=="notifications/initialized" or method=="notifications/cancelled":
                continue
            elif method=="ping":
                send({"jsonrpc":"2.0","id":rid,"result":{}})
            elif method=="tools/list":
                send({"jsonrpc":"2.0","id":rid,"result":{"tools":[{k:v for k,v in t.items() if k!="fn"} for t in TOOLS.values()]}})
            elif method=="tools/call":
                params=req.get("params",{})
                result=dispatch(params.get("name",""),params.get("arguments") or {})
                send({"jsonrpc":"2.0","id":rid,"result":result})
            else:
                if rid is not None:
                    send({"jsonrpc":"2.0","id":rid,"error":{"code":-32601,"message":"method not found"}})
        except Exception as e:
            if 'rid' in locals() and rid is not None:
                send({"jsonrpc":"2.0","id":rid,"error":{"code":-32603,"message":str(e)}})

if __name__=="__main__":
    main()

