"""Vanguard Memory MCP - lazy-import build (fast handshake)."""
from __future__ import annotations
import hashlib, json, os, threading, time, traceback, uuid
from pathlib import Path
from typing import Optional
from fastmcp import FastMCP

STORE_DIR = Path(os.environ.get("MEMORY_STORAGE", "/workspace/memory"))
CHROMA_DIR = STORE_DIR / "chroma"
TODO_FILE = STORE_DIR / "todo.json"
META_FILE = STORE_DIR / "meta.json"
COLLECTION = "vanguard_workspace_memory"
EMBED_MODEL = os.environ.get("MEMORY_EMBED_MODEL", "BAAI/bge-small-en-v1.5")
EMBED_DEVICE = os.environ.get("MEMORY_EMBED_DEVICE", "auto")      # auto | cuda | cpu
EMBED_BATCH = int(os.environ.get("MEMORY_EMBED_BATCH", "64"))
INSERT_BATCH = int(os.environ.get("MEMORY_INSERT_BATCH", "500"))  # Chroma rejects very large single writes
BACKGROUND_BYTES = int(os.environ.get("MEMORY_BACKGROUND_BYTES", str(2 * 1024 * 1024)))
CHUNK_SIZE = int(os.environ.get("MEMORY_CHUNK_SIZE", "512"))
CHUNK_OVERLAP = int(os.environ.get("MEMORY_CHUNK_OVERLAP", "64"))
MAX_FILE_BYTES = int(os.environ.get("MEMORY_MAX_FILE_BYTES", str(50 * 1024 * 1024)))
SKIP_NAMES = {".git","node_modules","__pycache__",".venv","venv",".cache",
              "chroma","todo.json","meta.json",".DS_Store"}
TEXT_EXTENSIONS = {".txt",".md",".markdown",".rst",".py",".js",".ts",".tsx",
    ".jsx",".json",".yaml",".yml",".toml",".ini",".cfg",".conf",".csv",
    ".tsv",".html",".htm",".xml",".css",".scss",".sh",".bash",".zsh",
    ".fish",".c",".h",".cpp",".hpp",".cc",".go",".rs",".java",".kt",
    ".swift",".rb",".php",".sql",".r",".m",".scala",".lua",".pl",".ps1",
    ".dockerfile",".gitignore",".env.example",".log",".out",".err"}

mcp = FastMCP("memory")

_embed = None
_splitter = None

def _ensure_dirs():
    STORE_DIR.mkdir(parents=True, exist_ok=True)
    CHROMA_DIR.mkdir(parents=True, exist_ok=True)

def _load_json(path, default):
    _ensure_dirs()
    if not path.exists(): return default
    try: return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError): return default

def _save_json(path, data):
    _ensure_dirs()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)

def _pick_device():
    """GPU if one is visible and has ~1 GB free (llama-server may hold most of it), else CPU."""
    if EMBED_DEVICE in ("cpu", "cuda"): return EMBED_DEVICE
    try:
        import torch
        if torch.cuda.is_available():
            free, _ = torch.cuda.mem_get_info()
            if free > 1024 ** 3: return "cuda"
    except Exception:
        pass
    return "cpu"

def _ensure_embed():
    global _embed
    if _embed is None:
        from llama_index.core import Settings
        from llama_index.embeddings.huggingface import HuggingFaceEmbedding
        _embed = HuggingFaceEmbedding(model_name=EMBED_MODEL, device=_pick_device(),
                                      embed_batch_size=EMBED_BATCH)
        Settings.embed_model = _embed
    return _embed

def _ensure_splitter():
    global _splitter
    if _splitter is None:
        from llama_index.core.node_parser import SentenceSplitter
        _splitter = SentenceSplitter(chunk_size=CHUNK_SIZE,
                                     chunk_overlap=CHUNK_OVERLAP)
    return _splitter

def _get_chroma():
    import chromadb
    from chromadb.config import Settings as ChromaSettings
    _ensure_dirs()
    client = chromadb.PersistentClient(
        path=str(CHROMA_DIR),
        settings=ChromaSettings(anonymized_telemetry=False))
    return client.get_or_create_collection(
        name=COLLECTION, metadata={"hnsw:space": "cosine"})

def _get_index():
    from llama_index.core import StorageContext, VectorStoreIndex
    from llama_index.vector_stores.chroma import ChromaVectorStore
    _ensure_embed()
    store = ChromaVectorStore(chroma_collection=_get_chroma())
    return VectorStoreIndex.from_vector_store(
        store,
        storage_context=StorageContext.from_defaults(vector_store=store))

def _file_fingerprint(path):
    st = path.stat(); h = hashlib.sha256()
    h.update(str(path).encode())
    h.update(str(st.st_mtime_ns).encode())
    h.update(str(st.st_size).encode())
    return h.hexdigest()[:16]

def _is_text_file(path):
    if path.suffix.lower() in TEXT_EXTENSIONS: return True
    if path.name.lower() in ("makefile","dockerfile","readme","license","changelog"):
        return True
    try:
        with open(path, "rb") as f: sample = f.read(4096)
        if b"\x00" in sample: return False
        sample.decode("utf-8"); return True
    except (OSError, UnicodeDecodeError): return False

def _read_text(path):
    if path.stat().st_size > MAX_FILE_BYTES: return None
    try: return path.read_text(encoding="utf-8", errors="replace")
    except OSError: return None

def _iter_files(root):
    if root.is_file(): return [root] if _is_text_file(root) else []
    if not root.is_dir(): return []
    out = []
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP_NAMES and not d.startswith(".")]
        for fn in fns:
            if fn in SKIP_NAMES or fn.startswith("."): continue
            p = Path(dp) / fn
            if _is_text_file(p): out.append(p)
    return out

def _delete_by_source(source):
    collection = _get_chroma()
    try:
        ids = (collection.get(where={"source": source}, include=[]).get("ids") or [])
    except Exception:
        ids = []
    for i in range(0, len(ids), 500):
        collection.delete(ids=ids[i:i+500])
    meta = _load_json(META_FILE, {})
    if source in meta.get("sources", {}):
        del meta["sources"][source]; _save_json(META_FILE, meta)
    return len(ids)

_WRITE_LOCK = threading.Lock()
_JOBS = {}

def _index_documents(docs, progress=None):
    if not docs: return 0, []
    index = _get_index()
    nodes = _ensure_splitter().get_nodes_from_documents(docs)
    for n in nodes:
        if not n.node_id: n.node_id = uuid.uuid4().hex
    with _WRITE_LOCK:
        for i in range(0, len(nodes), INSERT_BATCH):
            index.insert_nodes(nodes[i:i + INSERT_BATCH])
            if progress: progress(min(i + INSERT_BATCH, len(nodes)), len(nodes))
    return len(nodes), [n.node_id for n in nodes]

def _index_files(files, tag_list, reindex=False, progress=None):
    meta = _load_json(META_FILE, {"sources": {}})
    indexed, skipped, total_chunks = [], [], 0
    for fp in files:
        try:
            fp_str = str(fp); fingerprint = _file_fingerprint(fp)
            prev = meta.get("sources", {}).get(fp_str, {})
            if not reindex and prev.get("fingerprint") == fingerprint:
                skipped.append(f"{fp_str}: already indexed and unchanged (use reindex=true to force)"); continue
            body = _read_text(fp)
            if body is None:
                skipped.append(f"{fp_str}: larger than MEMORY_MAX_FILE_BYTES or unreadable"); continue
            if reindex or prev: _delete_by_source(fp_str)
            from llama_index.core import Document
            doc = Document(text=body, metadata={
                "source": fp_str, "title": fp.name,
                "tags": ",".join(tag_list), "kind": "file",
                "indexed_at": time.time(), "fingerprint": fingerprint})
            n, ids = _index_documents([doc], progress)
            total_chunks += n; indexed.append(fp_str)
            meta = _load_json(META_FILE, {"sources": {}})
            meta.setdefault("sources", {})[fp_str] = {
                "chunks": n, "ids": ids, "tags": tag_list,
                "kind": "file", "indexed_at": time.time(),
                "fingerprint": fingerprint, "title": fp.name,
                "bytes": fp.stat().st_size}
            _save_json(META_FILE, meta)
        except Exception as e:
            skipped.append(f"{fp}: {type(e).__name__}: {e}")
    lines = [f"Indexed {len(indexed)} source(s), {total_chunks} chunk(s).",
             f"Collection: {COLLECTION}", f"Storage: {STORE_DIR}", f"Embedding device: {_pick_device()}"]
    if skipped:
        lines.append(f"Skipped {len(skipped)}:")
        lines += [f"  - {x}" for x in skipped[:20]]
    return "\n".join(lines)

@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def index_memory(path: str = "", text: str = "", tags: str = "", title: str = "",
                 reindex: bool = False, recursive: bool = True,
                 background: Optional[bool] = None) -> str:
    """Index a file/folder (path=) or a note (text=) into the workspace memory RAG.
    Files over ~2 MB are indexed in the background by default; poll memory_index_status."""
    _ensure_dirs()
    tag_list = [t.strip() for t in tags.split(",") if t.strip()]
    indexed_sources, total_chunks, skipped = [], 0, []
    meta = _load_json(META_FILE, {"sources": {}})
    if text.strip():
        from llama_index.core import Document
        source = f"note://{title or uuid.uuid4().hex[:10]}"
        if reindex: _delete_by_source(source)
        doc = Document(text=text.strip(), metadata={
            "source": source, "title": title or "note",
            "tags": ",".join(tag_list), "kind": "note",
            "indexed_at": time.time()})
        n, ids = _index_documents([doc])
        total_chunks += n; indexed_sources.append(source)
        meta.setdefault("sources", {})[source] = {
            "chunks": n, "ids": ids, "tags": tag_list,
            "kind": "note", "indexed_at": time.time(),
            "title": title or "note"}
    elif path.strip():
        root = Path(path).expanduser()
        root = (STORE_DIR / root).resolve() if not root.is_absolute() else root.resolve()
        files = (_iter_files(root) if recursive or root.is_dir()
                 else ([root] if root.is_file() else []))
        if not files:
            if not root.exists(): return f"ERROR: path does not exist: {root}"
            return f"ERROR: no indexable text files found at {root}"
        total_bytes = sum(f.stat().st_size for f in files)
        if background is None: background = total_bytes > BACKGROUND_BYTES
        if background:
            job = uuid.uuid4().hex[:8]
            _JOBS[job] = {"state": "running", "path": str(root), "files": len(files),
                          "bytes": total_bytes, "done_chunks": 0, "total_chunks": None,
                          "started": time.time(), "result": ""}
            def run():
                try:
                    def prog(d, t): _JOBS[job].update(done_chunks=d, total_chunks=t)
                    _JOBS[job]["result"] = _index_files(files, tag_list, reindex, prog)
                    _JOBS[job]["state"] = "done"
                except Exception:
                    _JOBS[job].update(state="error", result=traceback.format_exc()[-3000:])
            threading.Thread(target=run, daemon=True).start()
            return (f"Started background indexing job {job}: {len(files)} file(s), "
                    f"{total_bytes/1e6:.1f} MB from {root}. "
                    f"Check progress with memory_index_status(job='{job}'); search works when it is done.")
        return _index_files(files, tag_list, reindex)
    else:
        return "ERROR: provide path= and/or text= to index."
    _save_json(META_FILE, meta)
    lines = [f"Indexed {len(indexed_sources)} source(s), {total_chunks} chunk(s).",
             f"Collection: {COLLECTION}", f"Storage: {STORE_DIR}"]
    return "\n".join(lines)

@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def memory_search(query: str, top_k: int = 8, source_filter: str = "",
                  tags: str = "", min_score: float = 0.0) -> str:
    """Semantic search over the workspace memory RAG."""
    if not query.strip(): return "ERROR: query is required."
    top_k = max(1, min(int(top_k), 50))
    wanted_tags = {t.strip().lower() for t in tags.split(",") if t.strip()}
    nodes = _get_index().as_retriever(
        similarity_top_k=min(top_k * 3, 60)).retrieve(query)
    out = []
    for node in nodes:
        meta = node.metadata or {}
        source = str(meta.get("source", ""))
        if source_filter and source_filter not in source: continue
        node_tags = {t.strip().lower()
                     for t in str(meta.get("tags", "")).split(",") if t.strip()}
        if wanted_tags and not (wanted_tags & node_tags): continue
        score = float(getattr(node, "score", 0.0) or 0.0)
        if min_score and score < float(min_score): continue
        content = node.get_content() if hasattr(node, "get_content") else str(node.text)
        out.append(f"RESULT score={score:.4f}\nsource: {source}\n{content}\n")
        if len(out) >= top_k: break
    return "\n".join(out) or "No relevant memory found."

@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def index_status(job: str = "") -> str:
    """Progress of background indexing jobs started by index_memory (all jobs if job is empty)."""
    jobs = {job: _JOBS[job]} if job and job in _JOBS else _JOBS
    if not jobs: return "No indexing jobs in this server session."
    out = []
    for jid, j in jobs.items():
        el = int(time.time() - j["started"])
        prog = f"{j['done_chunks']}/{j['total_chunks']}" if j["total_chunks"] else "splitting/embedding..."
        out.append(f"job {jid}: {j['state']} | {prog} chunks | {el}s | {j['path']}" + (f"\n{j['result']}" if j['result'] else ""))
    return "\n\n".join(out)

@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def memory_stats() -> str:
    """Return memory RAG collection size and storage path."""
    collection = _get_chroma()
    return (f"Collection: {COLLECTION}\n"
            f"Vectors (chunks): {collection.count()}\n"
            f"Storage: {STORE_DIR}")

@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def memory_list(limit: int = 30, kind: str = "") -> str:
    """List indexed memory sources (most recently indexed first)."""
    meta = _load_json(META_FILE, {"sources": {}})
    items = [(info.get("indexed_at", 0), src, info)
             for src, info in meta.get("sources", {}).items()
             if not kind or info.get("kind") == kind]
    items.sort(reverse=True)
    items = items[:max(1, min(int(limit), 200))]
    return "\n".join(f"[{info.get('kind','?')}] {src}"
                     for _, src, info in items) or "No indexed sources."

@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False})
def memory_delete(source: str = "", id: str = "") -> str:
    """Delete memory by source path/id prefix or by exact chunk id."""
    collection = _get_chroma()
    if id.strip():
        collection.delete(ids=[id.strip()])
        return f"Deleted chunk id {id}."
    if source.strip():
        meta = _load_json(META_FILE, {"sources": {}})
        matches = [s for s in meta.get("sources", {})
                   if s == source or s.startswith(source)]
        deleted = sum(_delete_by_source(s) for s in matches) if matches else 0
        return f"Deleted {deleted} chunk(s)."
    return "ERROR: provide source= or id=."

@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False})
def todo(action: str = "list", item: str = "", id: str = "", status: str = "") -> str:
    """Manage a persistent todo list. action: add | list | done | remove | clear_done."""
    items = _load_json(TODO_FILE, [])
    action = action.strip().lower()
    if action == "add":
        if not item: return "ERROR: 'item' is required."
        tid = uuid.uuid4().hex[:6]
        items.append({"id": tid, "item": item,
                      "status": status or "open", "created": time.time()})
        _save_json(TODO_FILE, items)
        return f"Added todo {tid}: {item}"
    if action == "done":
        for t in items:
            if t["id"] == id: t["status"] = "done"
        _save_json(TODO_FILE, items); return f"Marked {id} done."
    if action == "remove":
        items = [t for t in items if t["id"] != id]
        _save_json(TODO_FILE, items); return f"Removed {id}."
    if action == "clear_done":
        items = [t for t in items if t.get("status") != "done"]
        _save_json(TODO_FILE, items); return "Cleared done items."
    if action == "list":
        return "\n".join(
            f"[{'x' if t.get('status')=='done' else ' '}] ({t['id']}) {t['item']}"
            for t in items) or "No todo items."
    return f"ERROR: unknown action '{action}'."

if __name__ == "__main__":
    mcp.run(transport="stdio")
