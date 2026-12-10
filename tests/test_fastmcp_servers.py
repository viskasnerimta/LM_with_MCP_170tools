"""Smoke-test the light FastMCP servers with real tool calls."""
import subprocess


def test_util_calculate(server):
    _, out = server("util_mcp.py").call("calculate", {"expression": "2*(3+4)"})
    assert "14" in out


def test_workspace_and_verify(server, tmp_path):
    f = tmp_path / "x.json"; f.write_text('{"ok": true}')
    _, out = server("workspace_mcp.py").call("file_stat", {"path": str(f)})
    assert "x.json" in out or "size" in out.lower()
    _, out = server("verify_mcp.py").call("verify_json", {"path": str(f)})
    assert "\"valid\": true" in out.lower()


def test_git_status(server, tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    _, out = server("git_mcp.py").call("git_status", {"path": str(tmp_path)})
    assert out.strip()


def test_system_info(server):
    _, out = server("system_mcp.py").call("system_info", {})
    assert out.strip()


def test_memory_index_reports_missing_path(server, tmp_path):
    s = server("memory_mcp.py", extra_env={"MEMORY_STORAGE": str(tmp_path / "mem")})
    names = {t["name"] for t in s.tools()}
    assert {"index_memory", "index_status", "memory_search"} <= names
    _, out = s.call("index_memory", {"path": str(tmp_path / "nope.md")})
    assert "does not exist" in out
    _, out = s.call("index_status", {})
    assert "No indexing jobs" in out
