import subprocess, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent


def test_readable_sources_match_installer():
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "sync_sources.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_installer_is_valid_bash():
    assert subprocess.run(["bash", "-n", str(ROOT / "LM_with_MCP_170tools.sh")]).returncode == 0


def test_python_sources_compile():
    for p in list((ROOT / "servers").glob("*.py")) + list((ROOT / "agent").glob("*.py")):
        subprocess.run([sys.executable, "-m", "py_compile", str(p)], check=True)


def _context_snippet():
    text = (ROOT / "LM_with_MCP_170tools.sh").read_text(encoding="utf-8")
    start = text.index('CONTEXT_CHOICE_FILE="${CONFIG_DIR}/context_choice.env"')
    end = text.index("\nchoose_context\n", start) + len("\nchoose_context\n")
    return text[start:end]


def _run_context(tmp_path, user_ctx="", saved=None, stdin_text=None):
    import pty, os
    cfg = tmp_path / "cfg"; cfg.mkdir(exist_ok=True)
    if saved is not None: (cfg / "context_choice.env").write_text(f"SAVED_CTX={saved}\n")
    script = tmp_path / "ctx.sh"
    script.write_text('set -Eeuo pipefail\nfatal(){ echo "FATAL: $*"; exit 1; }\n'
                      f'CONFIG_DIR="{cfg}"; USER_CTX_SIZE="{user_ctx}"; CTX_FALLBACK=1\n'
                      + _context_snippet() +
                      'echo "RESULT CTX_SIZE=$CTX_SIZE MAX=$MAX_CONTEXT WANT_MAX=$CTX_WANT_MAX FALLBACK=$CTX_FALLBACK"\n')
    if stdin_text is None:
        r = subprocess.run(["bash", str(script)], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        return r.stdout + r.stderr, (cfg / "context_choice.env").read_text()
    pid, fd = pty.fork()
    if pid == 0:
        os.execvp("bash", ["bash", str(script)])
    out = b""; os.write(fd, stdin_text.encode())
    while True:
        try: chunk = os.read(fd, 4096)
        except OSError: break
        if not chunk: break
        out += chunk
    os.waitpid(pid, 0)
    return out.decode(errors="replace"), (cfg / "context_choice.env").read_text()


def test_context_from_environment(tmp_path):
    out, saved = _run_context(tmp_path, user_ctx="128k")
    assert "RESULT CTX_SIZE=131072 MAX=131072 WANT_MAX=0" in out and "SAVED_CTX=131072" in saved


def test_context_noninteractive_reuses_saved_choice(tmp_path):
    out, _ = _run_context(tmp_path, saved="65536")
    assert "RESULT CTX_SIZE=65536" in out


def test_context_max_and_bad_value(tmp_path):
    out, saved = _run_context(tmp_path, user_ctx="max")
    assert "WANT_MAX=1" in out and "SAVED_CTX=max" in saved
    out, _ = _run_context(tmp_path, user_ctx="lots")
    assert "FATAL" in out


def test_context_menu_interactive(tmp_path):
    out, saved = _run_context(tmp_path, stdin_text="3\nn\n")
    assert "CONTEXT SIZE" in out and "RESULT CTX_SIZE=65536" in out and "FALLBACK=0" in out
    out, saved = _run_context(tmp_path, stdin_text="c\n96k\n\n")
    assert "RESULT CTX_SIZE=98304" in out and "FALLBACK=1" in out


def test_shell_scripts_are_valid_bash():
    for p in (ROOT / "scripts").glob("*.sh"):
        assert subprocess.run(["bash", "-n", str(p)]).returncode == 0, p
