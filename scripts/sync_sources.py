#!/usr/bin/env python3
"""Keep the readable sources (servers/, agent/, config/, scripts/) and the heredocs
embedded in LM_with_MCP_170tools.sh identical.

  python3 scripts/sync_sources.py --check   # exit 1 if anything differs (used by tests/CI)
  python3 scripts/sync_sources.py --write   # copy the readable files into the installer
"""
import re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INSTALLER = ROOT / "LM_with_MCP_170tools.sh"
MAP = {
    "SEARCH_PY": "servers/search_mcp.py", "RAG_PY": "servers/rag_mcp.py", "MEMORY_PY": "servers/memory_mcp.py",
    "CODE_PY": "servers/code_mcp.py", "UTIL_PY": "servers/util_mcp.py", "CONTROL_PY": "agent/control.py",
    "WEB_MCP_PY": "servers/web_mcp.py", "BROWSER_MCP_PY": "servers/browser_mcp.py",
    "CONTROL_MCP_PY": "servers/control_mcp.py", "DOCS_MCP_PY": "servers/docs_mcp.py",
    "DATA_MCP_PY": "servers/data_mcp.py", "GIT_MCP_PY": "servers/git_mcp.py",
    "WORKSPACE_MCP_PY": "servers/workspace_mcp.py", "VERIFY_MCP_PY": "servers/verify_mcp.py",
    "SYSTEM_MCP_PY": "servers/system_mcp.py", "MEGA_MCP_PY": "servers/mega_mcp.py",
    "MAX_SYS": "config/MAXIMUM_OPERATING_DIRECTIVE.md", "ROUTER_MCP_PY": "servers/router_mcp.py",
    "EXPERIENCE_MCP_PY": "servers/experience_mcp.py", "ORCH_MCP_PY": "servers/orchestrator_mcp.py",
    "PLANNER_MCP_PY": "servers/planner_mcp.py", "MISSION_PY": "agent/mission_supervisor.py",
    "AGENT_PY": "agent/vanguard_agent.py", "LOCAL_MCP_PY": "servers/local_mcp.py",
    "TOOL_RULES": "config/VANGUARD_TOOL_RULES.txt", "SYSTEM_PROMPT": "config/system_prompt.md",
    "WATCHDOG_SCRIPT": "scripts/vanguard_watchdog.sh", "STATUS_SCRIPT": "scripts/vanguard_status.sh",
    "VANGUARD_CTL": "scripts/vanguard_ctl.sh",
}
HEREDOC = re.compile(r"^(cat > \"[^\"]+\" <<'(\w+)'\n)(.*?)(\n\2)$", re.M | re.S)

def main(mode):
    text = INSTALLER.read_text(encoding="utf-8")
    diffs = []
    def repl(m):
        tag = m.group(2)
        if tag not in MAP: return m.group(0)
        body = (ROOT / MAP[tag]).read_text(encoding="utf-8").rstrip("\n")
        if body != m.group(3): diffs.append(MAP[tag])
        return m.group(1) + body + m.group(4)
    new = HEREDOC.sub(repl, text)
    seen = {m.group(2) for m in HEREDOC.finditer(text)}
    missing = sorted(set(MAP) - seen)
    if missing: print("heredocs not found in installer:", missing); return 1
    if mode == "--write":
        if diffs: INSTALLER.write_text(new, encoding="utf-8")
        print("updated:" if diffs else "already in sync", *diffs); return 0
    if diffs: print("out of sync (run scripts/sync_sources.py --write):", *diffs); return 1
    print("in sync"); return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "--check"))
