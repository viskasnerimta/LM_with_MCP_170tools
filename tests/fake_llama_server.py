"""Stand-in for llama-server used by the vanguard-ctl tests.

Accepts the flags vanguard-ctl passes around; "fits" only when --ctx-size <= FAKE_VRAM_CTX,
or <= FAKE_RAM_CTX when the KV cache is moved to RAM (--no-kv-offload) or --fit is used.
"""
import json, os, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

args = sys.argv[1:]
def opt(name, default=None):
    return args[args.index(name) + 1] if name in args else default

if "--help" in args:
    print("--ctx-size --port --no-kv-offload --fit [on|off]"); sys.exit(0)
ctx = int(opt("--ctx-size", "4096")); port = int(opt("--port", "10100"))
limit = int(os.environ.get("FAKE_RAM_CTX" if ("--no-kv-offload" in args or "--fit" in args) else "FAKE_VRAM_CTX", "65536"))
time.sleep(0.3)
if ctx > limit:
    print(f"CUDA error: out of memory (ctx={ctx} > {limit})", flush=True); sys.exit(1)

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, body):
        b = json.dumps(body).encode(); self.send_response(code)
        self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path == "/health": return self._send(200, {"status": "ok"})
        if self.headers.get("Authorization") != "Bearer " + os.environ.get("VANGUARD_API_KEY", ""):
            return self._send(401, {"error": "unauthorized"})
        if self.path == "/props": return self._send(200, {"default_generation_settings": {"n_ctx": ctx}})
        if self.path == "/tools": return self._send(200, [{"name": "mega_fs_read"}, {"name": "mega_fs_write"}, {"name": "rag_query"}])
        self._send(404, {})
ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
