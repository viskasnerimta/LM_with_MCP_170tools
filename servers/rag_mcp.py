#!/usr/bin/env python3
"""Vanguard RAG MCP - fast shingle-based dedup over the memory store."""
from pathlib import Path
import re
from fastmcp import FastMCP

PRIMARY_DIR         = Path("/workspace/rag_storage")
PRIMARY_COLLECTION  = "vanguard_memory"
FALLBACK_DIR        = Path("/workspace/memory")
FALLBACK_COLLECTION = "vanguard_workspace_memory"
SHINGLE_K = 10
SHINGLE_STEP = 2

mcp = FastMCP("rag")
_store = None
_index = None

def _open(dir_path, coll_name):
    import chromadb
    from llama_index.vector_stores.chroma import ChromaVectorStore
    dir_path.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(dir_path / "chroma"))
    return ChromaVectorStore(
        chroma_collection=client.get_or_create_collection(coll_name))

def _count(store):
    try: return store._collection.count()
    except Exception: return 0

def get_store():
    global _store
    if _store is None:
        primary = _open(PRIMARY_DIR, PRIMARY_COLLECTION)
        if _count(primary) > 0:
            _store = primary
        else:
            fb = _open(FALLBACK_DIR, FALLBACK_COLLECTION)
            _store = fb if _count(fb) > 0 else primary
    return _store

def get_index():
    global _index
    if _index is None:
        from llama_index.core import Settings, StorageContext, VectorStoreIndex
        from llama_index.embeddings.huggingface import HuggingFaceEmbedding
        Settings.embed_model = HuggingFaceEmbedding(
            model_name="BAAI/bge-small-en-v1.5", device="cpu")
        store = get_store()
        _index = VectorStoreIndex.from_vector_store(
            store,
            storage_context=StorageContext.from_defaults(vector_store=store))
    return _index

def _node_text(n):
    if hasattr(n, "get_content"):
        try: return n.get_content()
        except Exception: pass
    return getattr(n, "text", "") or ""

def _node_score(n):
    try: return float(getattr(n, "score", 0.0) or 0.0)
    except Exception: return 0.0

_ESC = {"\\n": "\n", "\\t": "\t", "\\r": "\r",
        '\\"': '"', "\\'": "'", "\\\\": "\\"}

def _normalize(txt):
    for k, v in _ESC.items():
        txt = txt.replace(k, v)
    return re.sub(r"\s+", " ", txt).strip().lower()

def _shingles(norm):
    k = SHINGLE_K
    if len(norm) <= k: return frozenset([norm])
    return frozenset(norm[i:i+k]
                     for i in range(0, len(norm) - k + 1, SHINGLE_STEP))

def _dedup(nodes, across_sources=True, overlap=0.85):
    entries = []
    for n in nodes:
        raw = _node_text(n).strip()
        if not raw: continue
        norm = _normalize(raw)
        if len(norm) < 15: continue
        entries.append((n, norm, _shingles(norm)))
    entries.sort(key=lambda e: -len(e[1]))

    kept_nodes, kept_norms, kept_shingles = [], [], []
    for n, norm, sh in entries:
        is_dup = False
        for kn, ksh in zip(kept_norms, kept_shingles):
            lmin, lmax = sorted((len(norm), len(kn)))
            if lmax and lmin / lmax < 0.4:
                continue
            if norm in kn or kn in norm:
                is_dup = True; break
            small, large = (sh, ksh) if len(sh) <= len(ksh) else (ksh, sh)
            if not small:
                continue
            inter = len(small & large)
            if inter / len(small) >= overlap:
                is_dup = True; break
        if not is_dup:
            kept_nodes.append(n); kept_norms.append(norm); kept_shingles.append(sh)
    return kept_nodes

def _expand_from_disk(node, max_chars):
    src = (node.metadata or {}).get("source")
    txt = _node_text(node).strip()
    if not src or not txt: return txt[:max_chars]
    p = Path(src)
    if not p.is_file(): return txt[:max_chars]
    try:
        if p.stat().st_size > 50 * 1024 * 1024: return txt[:max_chars]
        full = p.read_text(encoding="utf-8", errors="replace")
    except OSError: return txt[:max_chars]
    pos = full.find(txt[:200])
    if pos < 0: return txt[:max_chars]
    half = max(200, max_chars // 4)
    return full[max(0, pos - half):max(0, pos - half) + max_chars]

def _pool_size(top_k, mode):
    if mode == "chunks":   return max(top_k * 5, 60)
    if mode == "snippets": return max(top_k * 12, 150)
    if mode == "merged":   return max(top_k * 10, 100)
    return max(top_k * 10, 60)

@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def rag_search(query: str, top_k: int = 20, mode: str = "snippets",
               max_chars: int = 2400, expand: bool = True,
               dedup_across_sources: bool = True,
               overlap: float = 0.85,
               source_filter: str = "") -> str:
    """
    Search Vanguard persistent vector memory (same store memory_index_memory writes).

    mode='snippets' (default) : top_k similarity-deduped chunks, ~max_chars each
    mode='merged'             : one long blob per source file
    mode='files'              : whole source file from disk
    mode='chunks'             : raw chunks, no dedup

    source_filter : keep only hits whose source path contains this substring
    overlap       : shingle-containment dedup threshold (default 0.85; lower=fewer results)
    """
    if not query.strip():
        return "ERROR: query is required."
    top_k = max(1, min(int(top_k), 50))
    max_chars = max(500, min(int(max_chars), 100000))
    overlap = max(0.5, min(float(overlap), 1.0))
    mode = (mode or "snippets").lower()

    nodes = get_index().as_retriever(
        similarity_top_k=_pool_size(top_k, mode)).retrieve(query)
    if source_filter:
        nodes = [n for n in nodes
                 if source_filter in str((n.metadata or {}).get("source", ""))]
    if not nodes:
        return "No relevant memory found."

    if mode == "chunks":
        return "\n\n".join(
            f"RESULT {i}\n{_node_text(n)[:max_chars]}"
            for i, n in enumerate(nodes[:top_k], 1))

    unique = _dedup(nodes, across_sources=dedup_across_sources, overlap=overlap)

    if mode == "snippets":
        unique = sorted(unique, key=_node_score, reverse=True)[:top_k]
        parts = []
        for i, n in enumerate(unique, 1):
            src = (n.metadata or {}).get("source", "?")
            body = (_expand_from_disk(n, max_chars) if expand
                    else _node_text(n)[:max_chars])
            parts.append(
                f"RESULT {i}  score={_node_score(n):.4f}\n"
                f"source: {src}\n{body}")
        return "\n\n".join(parts)

    if mode == "merged":
        from collections import OrderedDict
        groups = OrderedDict()
        for n in unique:
            groups.setdefault(
                (n.metadata or {}).get("source", "unknown"), []).append(n)
        merged = [(max(_node_score(x) for x in ns), src,
                   "\n".join(_node_text(x) for x in ns), len(ns))
                  for src, ns in groups.items()]
        merged.sort(key=lambda r: -r[0])
        merged = merged[:top_k]
        return "\n\n".join(
            f"RESULT {i}  score={s:.4f}  chunks={c}\n"
            f"source: {src}\n{body[:max_chars]}"
            for i, (s, src, body, c) in enumerate(merged, 1))

    if mode == "files":
        seen, seen_set = [], set()
        for n in unique:
            src = (n.metadata or {}).get("source", "")
            if not src or src in seen_set: continue
            seen_set.add(src); seen.append(src)
            if len(seen) >= top_k: break
        parts = []
        for i, src in enumerate(seen, 1):
            p = Path(src)
            if not p.is_file():
                parts.append(f"RESULT {i}\nsource: {src}\n(file missing)")
                continue
            try: text = p.read_text(encoding="utf-8", errors="replace")
            except OSError as e:
                parts.append(f"RESULT {i}\nsource: {src}\nERROR: {e}")
                continue
            parts.append(f"RESULT {i}\nsource: {src}\n{text[:max_chars]}")
        return "\n\n".join(parts) or "No relevant memory found."

    return f"ERROR: unknown mode '{mode}' (use snippets|merged|files|chunks)."

@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def rag_query(query: str, top_k: int = 20, mode: str = "snippets",
              max_chars: int = 2400, overlap: float = 0.85,
              source_filter: str = "") -> str:
    """Alias for rag_search."""
    return rag_search(query=query, top_k=top_k, mode=mode, max_chars=max_chars,
                      overlap=overlap, source_filter=source_filter)

@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def rag_sources(limit: int = 200, pattern: str = "") -> str:
    """List unique source files indexed in the store RAG reads."""
    store = get_store()
    coll = store._collection
    total = 0
    try: total = coll.count()
    except Exception: pass
    seen = set()
    BATCH = 2000
    offset = 0
    while offset < total and len(seen) < limit:
        try:
            r = coll.get(limit=BATCH, offset=offset, include=["metadatas"])
        except Exception as e:
            return f"ERROR during paginated get at offset {offset}: {e}"
        mds = r.get("metadatas") or []
        if not mds: break
        for md in mds:
            src = (md or {}).get("source")
            if not src: continue
            if pattern and pattern not in src: continue
            seen.add(src)
            if len(seen) >= limit: break
        offset += BATCH
    items = sorted(seen)[:max(1, min(int(limit), 5000))]
    header = (f"{len(seen)} unique source(s) matched "
              f"(pattern={pattern or '*'}); total rows: {total}\n")
    return header + "\n".join(items) if items else header + "(no matches)"

@mcp.tool(annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
def rag_stats() -> str:
    store = get_store()
    name = store._collection.name
    n = _count(store)
    where = ("primary (/workspace/rag_storage/chroma)"
             if name == PRIMARY_COLLECTION
             else "fallback (/workspace/memory/chroma)")
    return f"Collection: {name}\nVectors: {n}\nSource: {where}"

if __name__ == "__main__":
    mcp.run(transport="stdio")
