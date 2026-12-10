"""Every tool of every server must declare all four MCP behaviour hints explicitly."""
import pytest
from mcp_client import HINTS

# servers that start without the GPU stack / llama-server (others need heavy optional deps)
SERVERS = ["mega_mcp.py", "util_mcp.py", "workspace_mcp.py", "verify_mcp.py", "system_mcp.py", "git_mcp.py",
           "data_mcp.py", "docs_mcp.py", "code_mcp.py", "search_mcp.py", "web_mcp.py", "control_mcp.py",
           "browser_mcp.py", "experience_mcp.py", "orchestrator_mcp.py", "planner_mcp.py", "router_mcp.py",
           "memory_mcp.py", "rag_mcp.py"]


@pytest.mark.parametrize("script", SERVERS)
def test_every_tool_has_explicit_annotations(server, script):
    tools = server(script).tools()
    assert tools, f"{script} exposes no tools"
    for t in tools:
        ann = t.get("annotations") or {}
        for h in HINTS:
            assert isinstance(ann.get(h), bool), f"{script}:{t['name']} missing/implicit {h}: {ann}"
        if ann["readOnlyHint"]:
            assert ann["destructiveHint"] is False, f"{script}:{t['name']} read-only but destructive"


def test_mega_exposes_170_tools(server):
    tools = server("mega_mcp.py").tools()
    assert len(tools) == 170
    assert len({t["name"] for t in tools}) == 170


@pytest.mark.parametrize("script,name", [("code_mcp.py", "run_python"), ("workspace_mcp.py", "delete_path"),
                                         ("mega_mcp.py", "fs_delete"), ("mega_mcp.py", "py_run"),
                                         ("verify_mcp.py", "verify_command")])
def test_dangerous_tools_are_marked_destructive(server, script, name):
    ann = {t["name"]: t["annotations"] for t in server(script).tools()}[name]
    assert ann["destructiveHint"] is True and ann["readOnlyHint"] is False
