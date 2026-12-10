import pytest
from mcp_client import McpServer, ServerUnavailable


@pytest.fixture
def server(tmp_path):
    started = []
    def start(script, **kw):
        try: s = McpServer(script, tmp_path, **kw)
        except ServerUnavailable as e: pytest.skip(f"server not runnable here: {str(e)[:300]}")
        started.append(s); return s
    yield start
    for s in started: s.close()
