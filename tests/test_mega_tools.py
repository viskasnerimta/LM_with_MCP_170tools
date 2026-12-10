"""Exercise the 170-tool mega server over real MCP stdio."""
import json
import pytest


@pytest.fixture
def mega(server):
    return server("mega_mcp.py")


def test_filesystem_roundtrip(mega, tmp_path):
    p = str(tmp_path / "a" / "note.txt")
    _, out = mega.call("fs_write_file", {"path": p, "content": "hello vanguard\n"})
    assert "ERROR" not in out.upper()[:20]
    _, out = mega.call("fs_read_file", {"path": p}); assert "hello vanguard" in out
    mega.call("fs_patch_file", {"path": p, "old": "hello", "new": "hi"})
    _, out = mega.call("fs_read_file", {"path": p}); assert "hi vanguard" in out
    _, out = mega.call("fs_grep", {"pattern": "vanguard", "path": str(tmp_path)}); assert "note.txt" in out
    mega.call("fs_delete", {"path": p})
    _, out = mega.call("fs_stat", {"path": p}); assert "hi vanguard" not in out


@pytest.mark.parametrize("name,args,expect", [
    ("text_word_count", {"text": "one two three"}, "3"),
    ("text_base64_encode", {"text": "vanguard"}, "dmFuZ3VhcmQ="),
    ("text_base64_decode", {"data": "dmFuZ3VhcmQ="}, "vanguard"),
    ("text_url_encode", {"text": "a b"}, "a%20b"),
    ("text_json_minify", {"text": '{ "a": 1 }'}, '{"a":1}'),
    ("text_extract_urls", {"text": "see https://example.com now"}, "https://example.com"),
    ("net_url_parse", {"url": "https://example.com:8080/x?y=1"}, "8080"),
])
def test_pure_text_tools(mega, name, args, expect):
    _, out = mega.call(name, args)
    assert expect in out, out


def test_env_secrets_are_redacted(mega):
    _, out = mega.call("sys_env_get", {"name": "SERPER_API_KEY"})
    assert "REDACTED" in out


def test_sqlite_query_is_read_only(mega, tmp_path):
    db = str(tmp_path / "t.db")
    mega.call("sqlite_execute", {"path": db, "sql": "CREATE TABLE t(x INTEGER); INSERT INTO t VALUES (1);"})
    res, out = mega.call("sqlite_query", {"path": db, "sql": "DROP TABLE t"})
    assert res.get("isError") or "read-only" in out


def test_every_tool_handles_bad_input_without_crashing(mega):
    """Call each tool whose required arguments are missing: it must answer with an error, not hang or die.
    Tools with no required arguments are called only when they are local and read-only."""
    for t in mega.tools():
        ann, req = t["annotations"], t["inputSchema"].get("required", [])
        if not req and not (ann["readOnlyHint"] and not ann["openWorldHint"]):
            continue
        if t["name"] in ("sys_sleep", "sys_watch_file", "net_port_scan_local"):
            continue
        res = mega.request("tools/call", {"name": t["name"], "arguments": {}})
        assert isinstance(res, dict) and "content" in res, t["name"]
    assert mega.proc.poll() is None, "server died"
