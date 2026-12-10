"""Minimal stdio MCP client used by the tests (no extra dependencies)."""
import json, os, subprocess, sys, threading, queue
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVERS = ROOT / "servers"
HINTS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")


class ServerUnavailable(Exception):
    """The server could not start (usually a missing optional dependency)."""


class McpServer:
    def __init__(self, script, workspace, extra_env=None, timeout=60):
        env = dict(os.environ)
        env.update({
            "VANGUARD_ROOT": str(workspace), "VANGUARD_WORKDIR": str(workspace),
            "VANGUARD_STATE_DIR": str(workspace / "state"), "VANGUARD_CONFIG_DIR": str(workspace / "config"),
            "MEGA_MCP_LOG": str(workspace / "logs" / "mega.log"), "SERPER_API_KEY": env.get("SERPER_API_KEY", "test"),
            "PYTHONUNBUFFERED": "1",
        })
        env.update(extra_env or {})
        for d in ("state", "config", "logs"):
            (workspace / d).mkdir(parents=True, exist_ok=True)
        self.timeout = timeout
        self.proc = subprocess.Popen([sys.executable, str(SERVERS / script)], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                     cwd=str(workspace), env=env)
        self._q = queue.Queue(); self._id = 0
        threading.Thread(target=self._reader, daemon=True).start()
        try:
            self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "tests", "version": "1"}})
        except Exception as e:
            err = self.stderr_tail()
            self.close()
            raise ServerUnavailable(f"{script}: {e}\n{err}")
        self.notify("notifications/initialized")

    def _reader(self):
        for line in self.proc.stdout:
            line = line.strip()
            if line.startswith("{"):
                try: self._q.put(json.loads(line))
                except ValueError: pass
        self._q.put(None)

    def stderr_tail(self):
        try:
            if self.proc.poll() is not None: return (self.proc.stderr.read() or "")[-3000:]
        except Exception: pass
        return ""

    def notify(self, method, params=None):
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, "params": params or {}}) + "\n")
        self.proc.stdin.flush()

    def request(self, method, params=None):
        self._id += 1; rid = self._id
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}) + "\n")
        self.proc.stdin.flush()
        while True:
            msg = self._q.get(timeout=self.timeout)
            if msg is None: raise RuntimeError("server exited")
            if msg.get("id") == rid:
                if "error" in msg: raise RuntimeError(msg["error"])
                return msg["result"]

    def tools(self):
        return self.request("tools/list")["tools"]

    def call(self, name, args=None):
        res = self.request("tools/call", {"name": name, "arguments": args or {}})
        text = "\n".join(c.get("text", "") for c in res.get("content", []) if isinstance(c, dict))
        return res, text

    def close(self):
        try: self.proc.stdin.close()
        except Exception: pass
        try: self.proc.terminate(); self.proc.wait(timeout=10)
        except Exception: self.proc.kill()
