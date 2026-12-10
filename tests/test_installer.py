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
