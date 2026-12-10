import os,json,zipfile,tarfile
from pathlib import Path
from fastmcp import FastMCP
mcp=FastMCP("docs"); ROOT=Path(os.getenv("VANGUARD_ROOT","/workspace")).resolve()
def path(s,must=True):
    p=Path(s).expanduser(); p=(ROOT/p if not p.is_absolute() else p).resolve()
    try:p.relative_to(ROOT)
    except ValueError:raise ValueError(f"outside /workspace: {p}")
    if must and not p.exists():raise FileNotFoundError(p)
    return p
def clip(s,n=50000):return s if len(s)<=n else s[:n]+f"\n...[{len(s)-n} chars omitted]"
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def inspect_document(pathname:str,max_chars:int=50000)->str:
    """Extract text/metadata from PDF, DOCX, PPTX, XLSX, CSV/JSON/text files."""
    p=path(pathname); e=p.suffix.lower()
    if e==".pdf":
        import fitz; d=fitz.open(p); txt="\n\n".join(f"PAGE {i+1}\n{pg.get_text()}" for i,pg in enumerate(d))
        return json.dumps({"type":"pdf","pages":len(d),"text":clip(txt,max_chars)},ensure_ascii=False)
    if e==".docx":
        from docx import Document; return clip("\n".join(x.text for x in Document(p).paragraphs),max_chars)
    if e==".pptx":
        from pptx import Presentation; pr=Presentation(p); out=[]
        for i,s in enumerate(pr.slides,1):
            out.append(f"SLIDE {i}"); out += [sh.text for sh in s.shapes if hasattr(sh,"text") and sh.text]
        return clip("\n".join(out),max_chars)
    if e in (".xlsx",".xlsm"):
        import openpyxl; wb=openpyxl.load_workbook(p,read_only=True,data_only=True); out=[]
        for ws in wb.worksheets:
            out.append(f"SHEET {ws.title}")
            for row in ws.iter_rows(min_row=1,max_row=min(ws.max_row,100),values_only=True):
                out.append("\t".join("" if v is None else str(v) for v in row))
        return clip("\n".join(out),max_chars)
    return clip(p.read_text(encoding="utf-8",errors="replace"),max_chars)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def pdf_page_text(pathname:str,start_page:int=1,end_page:int=1)->str:
    import fitz; d=fitz.open(path(pathname)); a=max(1,int(start_page)); b=min(len(d),int(end_page))
    return "\n\n".join(f"PAGE {i}\n{d[i-1].get_text()}" for i in range(a,b+1))
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def pdf_render_page(pathname:str,page:int=1,out_path:str="")->str:
    import fitz
    p=path(pathname); d=fitz.open(p); pg=d[int(page)-1]; pix=pg.get_pixmap(matrix=fitz.Matrix(2,2),alpha=False)
    out=path(out_path or f"/workspace/media/pdf/{p.stem}-p{page}.png",False); out.parent.mkdir(parents=True,exist_ok=True)
    pix.save(out); return str(out)
@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False})
def archive_extract(pathname:str,destination:str="/workspace/extracted")->str:
    p=path(pathname); dst=path(destination,False); dst.mkdir(parents=True,exist_ok=True)
    def safe(base,name):
        t=(base/name).resolve(); t.relative_to(base.resolve()); return t
    if p.suffix.lower()==".zip":
        with zipfile.ZipFile(p) as z:
            for info in z.infolist():
                t=safe(dst,info.filename)
                if info.is_dir(): t.mkdir(parents=True,exist_ok=True); continue
                t.parent.mkdir(parents=True,exist_ok=True)
                with z.open(info) as src, open(t,"wb") as out: out.write(src.read())
    else:
        with tarfile.open(p,"r:*") as tf:
            for info in tf.getmembers():
                t=safe(dst,info.name)
                if info.isdir(): t.mkdir(parents=True,exist_ok=True); continue
                if not info.isfile(): continue
                t.parent.mkdir(parents=True,exist_ok=True)
                src=tf.extractfile(info)
                if src:
                    with open(t,"wb") as out: out.write(src.read())
    return str(dst)
@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def image_ocr(pathname:str,language:str="eng",timeout:int=60)->str:
    import subprocess
    r=subprocess.run(["tesseract",str(path(pathname)),"stdout","-l",language],capture_output=True,text=True,
                     timeout=max(5,min(int(timeout),180)))
    return f"exit={r.returncode}\n{r.stdout[:60000]}"
if __name__=="__main__": mcp.run(transport="stdio")
