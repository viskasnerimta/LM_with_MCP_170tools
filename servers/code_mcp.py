import os, resource, subprocess, sys, tempfile, textwrap
from pathlib import Path
from fastmcp import FastMCP

SANDBOX_DIR = Path(os.environ.get("CODE_SANDBOX_DIR", "/workspace/code_sandbox"))
SANDBOX_PY = os.environ.get("CODE_SANDBOX_PY", sys.executable)
MAX_OUTPUT = 20000
MEM_LIMIT = int(os.environ.get("CODE_MEM_LIMIT_MB", "2048")) * 1024 * 1024
CPU_LIMIT = int(os.environ.get("CODE_CPU_LIMIT_SECONDS", "120"))
mcp = FastMCP("code")

def _limit():
    try: resource.setrlimit(resource.RLIMIT_AS, (MEM_LIMIT, MEM_LIMIT))
    except (ValueError, OSError): pass
    try: resource.setrlimit(resource.RLIMIT_CPU, (CPU_LIMIT, CPU_LIMIT))
    except (ValueError, OSError): pass
    try: os.setsid()
    except OSError: pass

def _clip(t):
    t = t or ""
    return t if len(t) <= MAX_OUTPUT else t[:MAX_OUTPUT] + f"\n...[+{len(t)-MAX_OUTPUT} chars omitted]"

@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True})
def run_python(code: str, timeout: int = 60) -> str:
    """Run Python code in an isolated sandbox subprocess. State does not persist between calls."""
    SANDBOX_DIR.mkdir(parents=True, exist_ok=True)
    timeout = max(1, min(int(timeout), 600))
    with tempfile.NamedTemporaryFile("w", suffix=".py", dir=SANDBOX_DIR, delete=False) as f:
        f.write(textwrap.dedent(code)); path = f.name
    try:
        proc = subprocess.run([SANDBOX_PY, "-I", path], cwd=str(SANDBOX_DIR),
                              capture_output=True, text=True, timeout=timeout,
                              preexec_fn=_limit if os.name == "posix" else None,
                              env={"PATH": os.environ.get("PATH", ""), "HOME": str(SANDBOX_DIR)})
        out = f"exit_code: {proc.returncode}\n\nstdout:\n{_clip(proc.stdout)}"
        if (proc.stderr or "").strip(): out += f"\n\nstderr:\n{_clip(proc.stderr)}"
        return out
    except subprocess.TimeoutExpired:
        return f"ERROR: execution exceeded {timeout}s."
    finally:
        try: os.remove(path)
        except OSError: pass

@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True})
def install_package(package: str) -> str:
    """Install a Python package (pip) into the sandbox's own environment."""
    if any(c in package for c in (";","|","&","$","`","\n")): return "ERROR: shell metacharacters refused."
    try:
        proc = subprocess.run([SANDBOX_PY, "-m", "pip", "install", "--no-input",
                               "--disable-pip-version-check", package],
                              capture_output=True, text=True, timeout=600)
        return f"{'OK' if proc.returncode == 0 else 'FAILED'}\n{_clip(proc.stdout+proc.stderr)}"
    except subprocess.TimeoutExpired:
        return "ERROR: pip install exceeded 600s."

if __name__ == "__main__":
    mcp.run(transport="stdio")
