# Runs the 170-tool mega MCP server over stdio (no GPU, no llama.cpp needed).
#   docker build -t vanguard-mega-mcp .
#   docker run -i --rm -v "$PWD:/workspace" vanguard-mega-mcp
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY servers/ /app/servers/
ENV VANGUARD_ROOT=/workspace PYTHONUNBUFFERED=1
RUN mkdir -p /workspace/logs
ENTRYPOINT ["python", "/app/servers/mega_mcp.py"]
