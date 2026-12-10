"""vanguard-ctl against a fake llama-server: status, context changes with offload fallback, stop/start."""
import os, shlex, socket, subprocess, sys, time, urllib.request
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parent.parent
CTL = ROOT / "scripts" / "vanguard_ctl.sh"
FAKE = ROOT / "tests" / "fake_llama_server.py"


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


@pytest.fixture
def deploy(tmp_path):
    port = free_port()
    for d in ("logs", "run", "bin", "vanguard_config"): (tmp_path / d).mkdir()
    server = tmp_path / "bin" / "llama-server"
    server.write_text(f"#!/usr/bin/env bash\nexec {shlex.quote(sys.executable)} {shlex.quote(str(FAKE))} \"$@\"\n")
    server.chmod(0o755)
    (tmp_path / "vanguard.env").write_text(
        f"export LLAMA_PORT='{port}'\nexport CTX_SIZE='32768'\nexport LOG_DIR='{tmp_path}/logs'\n"
        f"export RUN_DIR='{tmp_path}/run'\nexport VANGUARD_CONFIG_DIR='{tmp_path}/vanguard_config'\n"
        f"export VANGUARD_MODEL='fake-model'\nexport CONTROL_PORT='1'\nexport MISSION_PORT='1'\n")
    (tmp_path / "vanguard_secrets.env").write_text("export VANGUARD_API_KEY=test-key-123\n")
    cmd = [str(server), "--model", "/m.gguf", "--ctx-size", "32768", "--port", str(port), "--n-gpu-layers", "99"]
    (tmp_path / "run" / "llama-server.cmd").write_text(" ".join(shlex.quote(c) for c in cmd) + " ")
    env = dict(os.environ, VANGUARD_ROOT=str(tmp_path), HEALTH_WAIT="30",
               FAKE_VRAM_CTX="65536", FAKE_RAM_CTX="262144", VANGUARD_API_KEY="test-key-123")
    env.pop("LLAMA_PORT", None)

    def ctl(*a, check=True):
        r = subprocess.run(["bash", str(CTL), *a], env=env, capture_output=True, text=True, timeout=120)
        if check: assert r.returncode == 0, r.stdout + r.stderr
        return r
    yield tmp_path, port, ctl
    pid = (tmp_path / "run" / "llama.pid")
    if pid.exists():
        try: os.kill(int(pid.read_text().strip()), 9)
        except Exception: pass


def n_ctx(port):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/props", headers={"Authorization": "Bearer test-key-123"})
    import json
    return json.load(urllib.request.urlopen(req, timeout=5))["default_generation_settings"]["n_ctx"]


def test_start_status_key_tools(deploy):
    root, port, ctl = deploy
    ctl("start")
    out = ctl("status").stdout
    assert "running on port" in out and "32768" in out
    assert ctl("key").stdout.strip() == "test-key-123"
    assert "3 tools" in ctl("tools").stdout


def test_ctx_change_fits_on_gpu(deploy):
    root, port, ctl = deploy
    ctl("start")
    ctl("ctx", "64k")
    assert n_ctx(port) == 65536
    saved = (root / "run" / "llama-server.cmd").read_text()
    assert "--ctx-size 65536" in saved and "--no-kv-offload" not in saved
    assert "CTX_SIZE='65536'" in (root / "vanguard.env").read_text()
    assert "SAVED_CTX=65536" in (root / "vanguard_config" / "context_choice.env").read_text()


def test_ctx_change_falls_back_to_ram_offload(deploy):
    root, port, ctl = deploy
    ctl("start")
    out = ctl("ctx", "131072").stdout
    assert "system RAM" in out
    assert n_ctx(port) == 131072
    assert "--no-kv-offload" in (root / "run" / "llama-server.cmd").read_text()


def test_ctx_too_big_restores_previous(deploy):
    root, port, ctl = deploy
    ctl("start")
    r = ctl("ctx", "512k", check=False)
    assert r.returncode != 0 and "going back" in r.stdout
    assert n_ctx(port) == 32768
    assert "--ctx-size 32768" in (root / "run" / "llama-server.cmd").read_text()


def test_stop_marks_server_stopped(deploy):
    root, port, ctl = deploy
    ctl("start")
    ctl("stop")
    assert (root / "run" / "llama.stopped").exists()
    time.sleep(0.5)
    assert "stopped" in ctl("status").stdout


def test_bad_context_is_rejected(deploy):
    _, _, ctl = deploy
    r = ctl("ctx", "lots", check=False)
    assert r.returncode != 0 and "not a context size" in r.stderr
