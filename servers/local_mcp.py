#!/usr/bin/env python3
"""Exposes Vanguard's LocalTools as MCP tools so the llama.cpp WebUI can call them."""
from __future__ import annotations
import importlib.util, inspect, os, sys
from typing import Any, Optional
_JSON_TYPES = {"string": str, "integer": int, "number": float, "boolean": bool, "array": list, "object": dict}
from fastmcp import FastMCP

AGENT_SCRIPT = os.environ.get("VANGUARD_AGENT_SCRIPT", "/workspace/agent/vanguard_agent.py")
os.environ.setdefault("VANGUARD_ROOT", "/workspace")
os.environ.setdefault("VANGUARD_CONFIG_DIR", "/workspace/vanguard_config")
os.environ.setdefault("VANGUARD_STATE_DIR", "/workspace/agent_state")
os.environ.setdefault("VANGUARD_WORKDIR", "/workspace/agent_workspace")

spec = importlib.util.spec_from_file_location("vanguard_agent", AGENT_SCRIPT)
va = importlib.util.module_from_spec(spec); sys.modules["vanguard_agent"] = va; spec.loader.exec_module(va)

class HeadlessUI(va.BaseUI):
    interactive = False; verbose = False
    def confirm(self, *a, **k): return False
    def ask(self, *a, **k): return None

ctx = va.Ctx(HeadlessUI(), mode=os.environ.get("VANGUARD_LOCAL_MODE", "yolo"))
tb = va.Toolbox(ctx); va.register_local(tb)

mcp = FastMCP("local")
for tool in tb.tools.values():
    if tool.group not in ("fs", "shell", "agent"): continue
    def make(fn=tool.fn):
        def call(**kwargs):
            kwargs = {k: v for k, v in kwargs.items() if v is not None}
            try: return str(fn(**kwargs))
            except Exception as e: return f"ERROR: {type(e).__name__}: {e}"
        return call
    fn = make()
    fn.__name__ = tool.name
    fn.__doc__ = tool.description
    # FastMCP rejects **kwargs tools: derive an explicit signature from the JSON schema.
    _props = (tool.parameters or {}).get("properties", {}) or {}
    _req = set((tool.parameters or {}).get("required", []) or [])
    _params = []
    for _k, _v in _props.items():
        _t = _JSON_TYPES.get((_v or {}).get("type"), Any)
        if _k in _req:
            _params.append(inspect.Parameter(_k, inspect.Parameter.KEYWORD_ONLY, annotation=_t))
        else:
            _params.append(inspect.Parameter(_k, inspect.Parameter.KEYWORD_ONLY, default=None, annotation=Optional[_t]))
    fn.__signature__ = inspect.Signature(_params)
    fn.__annotations__ = {p.name: p.annotation for p in _params}
    # Explicit MCP tool annotations derived from the agent's own mutating flag.
    _ro = not tool.mutating
    _ann = {"readOnlyHint": _ro, "destructiveHint": not _ro,
            "idempotentHint": _ro, "openWorldHint": tool.name in ("bash", "bg")}
    mcp.tool(fn, annotations=_ann)

if __name__ == "__main__":
    mcp.run(transport="stdio")
