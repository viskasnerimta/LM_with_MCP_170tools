[![M8ven Score](https://m8ven.ai/badge/mcp/viskasnerimta/lm_with_mcp_170tools)](https://m8ven.ai/mcp/viskasnerimta/lm_with_mcp_170tools?s=readme)

# LM_with_MCP_170tools

One-shot installer that turns a fresh GPU server (tested on vast.ai, Ubuntu + CUDA) into a self-hosted LLM workstation:

- **llama.cpp** built from source with CUDA, serving any GGUF model through the built-in **WebUI** and an **OpenAI-compatible API**
- **Native MCP support**: 19 MCP servers with **255+ tools** in total: a stdlib-only "mega" server with **170 tools** (files, shell, git, web, data, Docker, llama.cpp control) plus 18 specialised servers with ~85 more (RAG, memory, code sandbox, browser control, missions…)
- **Every tool declares MCP annotations** (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`), so clients can ask before anything destructive
- **Up to 256k context** with automatic KV-cache / layer offloading to system RAM when VRAM is not enough
- **`vanguard` CLI**: a multi-step autonomous agent that uses the same tools as the WebUI
- **`vanguard-ctl`**: everyday control: status, change the context size, restart, logs, API key
- **Self-healing**: watchdog, health checks, automatic context + offload probing, tool-call schema hardening and auto-correction
- **Tested**: pytest suite that starts every server over real MCP stdio and calls its tools (runs in GitHub Actions)

Everything lives under `/workspace`.

## Screenshots

| WebUI chat using MCP tools | MCP servers in the WebUI |
|---|---|
| ![WebUI chat with tool calls](docs/screenshots/webui-chat-tools.png) | ![MCP servers toggles](docs/screenshots/webui-mcp-servers.png) |

Installer output: 256k context did not fit in VRAM, so it switched to `--fit` offload and kept 262,144 tokens:

![Context probe with offload](docs/screenshots/context-probe-256k.png)

## Capabilities (all tools)

Every tool below is exposed to **both** the llama.cpp WebUI and the `vanguard` CLI agent.

### `mega_*`: 170-tool built-in MCP server (Python stdlib, no extra dependencies)

| Group | Tools |
|---|---|
| Files (`fs_*`) | list_dir, tree, read_file, read_text_range, head, tail, write_file, append_file, patch_file, replace_regex, delete, copy, move, mkdir, touch, stat, hash, find, glob, grep, diff, read_json, write_json, disk_usage, chmod |
| Text (`text_*`) | regex_search, regex_replace, split, join, word_count, extract_urls, extract_emails, base64 encode/decode, url encode/decode, json_format, json_minify, yaml_parse, csv_profile, csv_to_json, csv_filter, markdown_toc, markdown_strip, html_to_text, diff, similarity, stats |
| Archives (`archive_*`) | list, create/extract zip, create/extract tar, gzip, gunzip, manifest |
| Network (`net_*`) | http_get, http_head, http_json, http_download, dns_lookup, dns_reverse, tcp_check, local port scan, url_parse, url_join, ping, traceroute, public_ip, fetch_text, web search, news, places, page links, sitemap |
| System (`sys_*`) | system/CPU/GPU/memory/disk info, GPU processes, env vars, process list/start/kill, service status, listening ports, uptime, kernel, load, sleep, watch_file |
| Git (`git_*`) | status, diff, log, show, branches, branch_create, checkout, commit, stash, fetch, pull, add, remotes, tags, blame, revert_file |
| Python (`py_*`) | run, compile, unittest, pip_install, pip_list, venv, module_check, ast, eval |
| Docker (`docker_*`) | ps, images, exec, logs, inspect, start, stop, restart |
| Data | sqlite tables/schema/query/execute, SQL over CSV and JSON, data_profile, parquet_profile |
| llama.cpp (`llama_*`) | health, props, slots, models, tools, tokenize, detokenize, chat/completion tests, props_set, KV slot save/restore |
| Self-management (`vanguard_*`) | status, logs, doctor, selftest, state, restart_service |
| Notes & tasks | note save/list/delete, todo add/list/done/remove, task create/list/get, schedules, artifacts register/verify/list/manifest/bundle |

### Specialised MCP servers

| Server | Tools |
|---|---|
| Web search (Serper) | web_search, web_news |
| Advanced web | web_search, web_news, web_fetch, web_extract, deep_research_bundle |
| RAG | rag_search, rag_query, rag_sources, rag_stats |
| Long-term memory | index_memory, memory_search, memory_stats, memory_list, memory_delete, todo |
| Code sandbox | run_python, install_package |
| Utilities | calculate, datetime_now, http_request |
| Documents | inspect_document, pdf_page_text, pdf_render_page, archive_extract, image_ocr |
| Data | data_profile, data_query, data_sample |
| Git | status, diff, log, show, branches, remotes, checkout, branch_create, commit, stash |
| Workspace | file_stat, file_hash, make_dir, copy_file, move_file, delete_path, find_files, archive_create |
| Verification | verify_file, verify_hash, verify_json, verify_command, verify_url |
| System | system_info, process_list, service_status, sleep_seconds |
| Browser (`browser_*`) | headless Chromium driven through the control plane |
| Control plane (`control_*`) | task create/list/get/update/run, schedules, artifacts, knowledge add/query, notify (ntfy / Discord webhook), health |
| Mission orchestrator (`orchestrator_*`) | mission start/status/list/cancel/resume/checkpoint, worker status: long multi-step jobs with parallel workers |
| Planner | create_plan |
| Router | model_routes, route_task, vision_analyze |
| Experience | experience_record, experience_search, experience_stats: the agent learns from past runs |
| Local agent tools (`local_*`) | edit_file (multi-mode), write_file with preview, bash, background jobs, glob, grep, list_dir, delegate, skills, ask_user |

### Agent features

- **Two front ends, one brain:** WebUI for chat with tools, `vanguard chat` for autonomous multi-step work.
- **Long tasks from the WebUI:** call `control_task_run(task="...")`, then poll `control_task_get(id=...)`.
- **Missions:** `orchestrator_mission_start` splits a goal into steps, runs up to `MAX_WORKERS` workers, checkpoints, retries (`MISSION_MAX_ATTEMPTS`) and verifies results (`AUTO_VERIFY`).
- **Memory:** automatic memory of important facts (`AUTO_MEMORY`) and a RAG store in `/workspace/rag_storage`.
- **Tool-call reliability:** hardened JSON schemas, argument coercion, instructive validation errors, automatic corrective turns, few-shot tool-call examples, `--tool-grammar` when supported.
- **Self-healing:** watchdog restarts crashed services, the server keeps the largest context that fits (offloading to RAM if needed), `vanguard doctor` / `vanguard selftest` for diagnostics.
- **Plan mode:** the agent can be restricted to read-only planning; shell and background jobs are blocked in that mode.

## Repository layout

| Path | What it is |
|---|---|
| `LM_with_MCP_170tools.sh` | **The installer. This is the only file you need to run.** It is self-contained and writes all files below itself. |
| `servers/` | Readable copies of the MCP servers the installer writes (e.g. `mega_mcp.py` = the 170-tool server, plus search, RAG, memory, code, git, web, browser, docs, data, workspace, system, router, planner and others) |
| `agent/` | The `vanguard` agent CLI, the mission supervisor and the control service |
| `config/` | System prompt and tool rules given to the model |
| `scripts/` | Watchdog and status helper scripts |
| `requirements.txt` | Python packages the servers use (installed automatically by the installer) |
| `tests/` | pytest suite: starts each MCP server over stdio, checks annotations and calls tools |
| `scripts/sync_sources.py` | keeps the readable files and the installer identical (`--check` / `--write`) |
| `Dockerfile`, `smithery.yaml`, `pyproject.toml` | run the 170-tool mega server on its own, without a GPU |

The files in `servers/`, `agent/`, `config/` and `scripts/` are byte-identical to what the installer writes, so the code can be read and reviewed without digging through a 5,800-line shell script. Edit the readable file, then run `python3 scripts/sync_sources.py --write`; the test suite fails if the two drift apart.

## Requirements

| What | Notes |
|---|---|
| Linux GPU server with CUDA | NVIDIA GPU; `CUDA_ARCH` defaults to `86` (RTX 30xx / A-series), set e.g. `89` for RTX 40xx, `120` for RTX 50xx |
| Disk | model size + ~15 GB for builds and tools |
| VRAM | roughly the GGUF file size + a few GB for context; with `OFFLOAD=auto` the rest of a long context goes to system RAM |
| `SERPER_API_KEY` | optional, for the web-search tools ([serper.dev](https://serper.dev)); asked for at start, Enter skips |
| `HF_TOKEN` | optional, only for gated or private Hugging Face repos |
| `VANGUARD_API_KEY` | optional; if empty, a random key is generated for you |

## Quick start

```bash
# export HF_TOKEN=hf_...            # only for gated/private models
bash LM_with_MCP_170tools.sh
```

All questions come first; after that the install runs unattended. First, which model to download:

```
================= MODEL SELECTION =================
  1) Gemma 4 31B abliterated (uncensored)          [paperscarecrow/Gemma-4-31B-it-abliterated]
  2) Gemma 4 31B Instruct (official weights)       [unsloth/gemma-4-31B-it-GGUF]
  3) Qwen3 32B (strong general + reasoning)        [unsloth/Qwen3-32B-GGUF]
  4) Qwen3 Coder 30B-A3B (coding, fast MoE)        [unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF]
  5) gpt-oss 20B (smaller, ~12 GB)                 [unsloth/gpt-oss-20b-GGUF]
  c) Custom Hugging Face repo (any GGUF repo, e.g. bartowski/...)
```

…then lists every `.gguf` in that repo with its size so you can pick the quantisation. Next, how much context to load the model with:

```
================= CONTEXT SIZE =================
  GPU: NVIDIA GeForce RTX 3090, 24576 MiB
  1)   16k  ( 16384)   fast, fits almost any GPU
  2)   32k  ( 32768)
  3)   64k  ( 65536)
  4)  128k  (131072)   long documents
  5)  256k  (262144)   longest; 24 GB GPUs need RAM offload (slower)
  6) the maximum this model was trained for (read from the GGUF)
  c) custom number (e.g. 100000 or 96k)
Choose context [5]:
If it does not fit even with RAM offload, fall back to a smaller size? [Y/n]:
```

Then an optional Serper key (hidden input, Enter skips), and, if llama.cpp is already built, whether to rebuild it (default no, which makes re-runs much faster).

Every answer is remembered for the next run (`/workspace/vanguard_config/model_choice.env`, `context_choice.env`), and keys are re-used from `/workspace/vanguard_secrets.env`, so a second run is mostly pressing Enter.

When it finishes you get a short summary: model, context, where the model ended up (GPU / RAM), tool count, URL, the first characters of the API key and the everyday commands.

## Everyday use: `vanguard-ctl`

```bash
vanguard-ctl status        # what is running, context, placement (GPU/RAM), GPU and RAM use
vanguard-ctl ctx 128k      # reload the model with another context size, no reinstall
vanguard-ctl restart       # restart llama-server with the same settings
vanguard-ctl stop | start  # the watchdog leaves a stopped server alone
vanguard-ctl logs          # follow the llama-server log (also: control, mission, watchdog)
vanguard-ctl key           # print the API key
vanguard-ctl tools         # tool count per MCP server, as the WebUI sees it
```

`vanguard-ctl ctx` keeps the current placement if the new size fits; if not it moves the context to system RAM (`--no-kv-offload`), then lets llama.cpp split the layers (`--fit on`), and if even that fails it goes back to the previous size. The working command is saved and becomes the default for the watchdog and for the next install run.

## Changing the model

**Interactively:** just run the script again and pick another model. The old llama-server is stopped and the new one is started; tools, memory and RAG data are kept.

**Without prompts** (e.g. in a vast.ai on-start script):

```bash
MODEL_REPO=unsloth/Qwen3-32B-GGUF \
MODEL_HF_PATH=Qwen3-32B-Q4_K_M.gguf \
MODEL_ALIAS=qwen3-32b \
bash LM_with_MCP_170tools.sh
```

- `MODEL_REPO`: Hugging Face repo that contains GGUF files
- `MODEL_HF_PATH`: path of the `.gguf` inside the repo (for split models give the `-00001-of-0000N.gguf` part; all parts are downloaded)
- `MODEL_ALIAS` (optional): the model name shown in the WebUI/API; defaults to the file name

Tip: if the model's own chat template handles tool calls badly, try `VANGUARD_CHAT_TEMPLATE=tool` (uses a tool-aware Hermes template).

## How many tools the WebUI shows

The CLI agent gets every server. The WebUI gets a **lean** set by default: `search`, `git` and `workspace` are left out because their tools duplicate `web_*` and the mega server's `git_*` / `fs_*`. That is ~275 tools instead of ~296, and fewer tool schemas sent with every request (each schema costs context; ~296 tools is about 20k tokens per turn).

```bash
WEBUI_MCP_SERVERS=all  bash LM_with_MCP_170tools.sh                     # everything
WEBUI_MCP_EXCLUDE=browser,local bash LM_with_MCP_170tools.sh            # lean + drop more
WEBUI_MCP_SERVERS=mega,web,rag,memory,code bash LM_with_MCP_170tools.sh # exactly these
```

You can also switch servers on and off in the WebUI under **+ → MCP Servers**.

## Loading your own files into memory

Ask the model in the WebUI, always with a path:

> Call memory_index_memory with path="/workspace/memory/my_notes.md" and tags="notes"

Files over ~2 MB are indexed in the background (so the WebUI call does not time out); ask for `memory_index_status` to see progress. Indexing writes in batches, uses the GPU for embeddings when ~1 GB of VRAM is free, and reports why a file was skipped. Search with `memory_search`.

The default embedding model (`BAAI/bge-small-en-v1.5`) is English-centric. For other languages set `MEMORY_EMBED_MODEL=BAAI/bge-m3` before installing and re-index (indexes built with different models are not compatible).

For a profile/context file you want the model to *always* know, paste it into **+ → System Message** instead; with 256k context even a ~100k-token file fits.

## Long context (up to 256k) and offloading

You pick the size in the start-up menu (default **262,144 tokens**); it is capped at what the model was trained for (read from the GGUF header). For each context size it tries, fastest first:

1. `gpu`: everything in VRAM
2. `fit`: llama.cpp `--fit on` decides how many layers stay on the GPU (newer llama.cpp builds)
3. `kv-ram`: all layers on the GPU, KV cache in system RAM (`--no-kv-offload`)
4. `ngl:N`: only part of the layers on the GPU, the rest in system RAM

Only if every strategy fails does it step down to a smaller context (answer `n` to the fallback question, or `CTX_FALLBACK=0`, to fail instead). The chosen command is saved to `/workspace/run/llama-server.cmd`. Example: Gemma 4 31B Q4_K_M (~19 GB) on a 24 GB RTX 3090 cannot hold a 256k KV cache in VRAM, so the probe moves the KV cache or some layers to system RAM and keeps the full context. Generation is slower than all-in-VRAM; leave enough system RAM (64 GB+ recommended for 256k).

```bash
CTX_SIZE=256k bash LM_with_MCP_170tools.sh                 # no menu: 256k, offload if needed
CTX_SIZE=max bash LM_with_MCP_170tools.sh                  # whatever the model was trained for
OFFLOAD=gpu bash LM_with_MCP_170tools.sh                   # never offload, shrink context instead
CTX_SIZE=131072 CTX_FALLBACK=0 bash LM_with_MCP_170tools.sh  # exactly this context or fail
vanguard-ctl ctx 64k                                       # later, without reinstalling
```

## Running the 170-tool server on its own

The mega server is pure Python standard library and speaks MCP over stdio, so it runs anywhere (no GPU, no llama.cpp):

```bash
python3 servers/mega_mcp.py                                   # from a clone
uvx --from git+https://github.com/viskasnerimta/LM_with_MCP_170tools vanguard-mega-mcp
docker build -t vanguard-mega-mcp . && docker run -i --rm -v "$PWD:/workspace" vanguard-mega-mcp
```

Claude Desktop / any MCP client:

```json
{ "mcpServers": { "vanguard-mega": { "command": "python3", "args": ["/path/to/servers/mega_mcp.py"],
                                     "env": { "VANGUARD_ROOT": "/path/to/a/workspace" } } } }
```

File tools are confined to `VANGUARD_ROOT` (default `/workspace`, or `~/.vanguard/workspace` if `/workspace` is not writable).

## Tests

```bash
pip install pytest fastmcp requests pyyaml psutil
pytest -q
```

The suite starts every MCP server as a real stdio process, checks that each tool declares all four annotation hints, that dangerous tools (`run_python`, `fs_delete`, `py_run`, `verify_command`, …) are marked destructive, runs file/text/sqlite round-trips through the mega server, calls every tool with missing arguments to make sure it fails cleanly, and checks that the readable sources match the installer. Servers whose optional dependencies are missing are skipped.

## Using it

- **WebUI:** `http://<server-ip>:10100` (on vast.ai use the external port mapped to 10100, shown under the instance's IP/port button). Open *Settings → API Key* and paste the key from `vanguard-ctl key` (also stored in `/workspace/vanguard_config/api_key`; the install summary shows only its first characters, `SHOW_API_KEY=1` prints it whole).
- **API:** OpenAI-compatible, send `Authorization: Bearer <key>`.

```bash
curl http://<server-ip>:10100/v1/chat/completions \
  -H "Authorization: Bearer $VANGUARD_API_KEY" -H "Content-Type: application/json" \
  -d '{"model":"any","messages":[{"role":"user","content":"hello"}]}'
```

- **Agent CLI:**

```bash
source /workspace/vanguard.env
vanguard doctor      # check everything
vanguard chat        # interactive autonomous agent
vanguard run "task" --json
vanguard-ctl status
```

## Security

The model can run shell commands and edit files on the server. Treat it like giving someone a terminal:

- The server listens on `0.0.0.0:10100` and **always requires an API key**. Keep the key private.
- `VANGUARD_API_KEY` is that llama-server key. The agent, planner and mission supervisor read it from the environment only to call **your own** llama-server on `127.0.0.1`; it is never sent anywhere else, and the agent asks for approval before shell commands that touch it (unless you run it in `yolo` mode). Environment tools redact variables whose name contains `KEY`, `TOKEN`, `SECRET` or `PASSWORD`.
- Every tool carries MCP annotations; tools that write, delete or run code have `destructiveHint: true`, so MCP clients that honour hints will ask before running them.
- Use a dedicated, disposable machine. Do not put personal credentials on it.
- The control plane (`:8788`) and mission supervisor (`:8790`) listen on `127.0.0.1` only.
- Option 1 in the menu is an *abliterated* (safety-tuning removed) model. Pick a standard instruct model if you don't specifically need that.

## Useful settings

| Variable | Default | Meaning |
|---|---|---|
| `LLAMA_PORT` | `10100` | WebUI / API port |
| `CTX_SIZE` | menu, `262144` | context window: tokens, `128k` or `max` (capped at the model's trained context); skips the menu |
| `CTX_FALLBACK` | `1` | try smaller contexts if the chosen one does not fit even with offload |
| `LLAMA_UPDATE` | ask, `0` | `1` = pull and rebuild llama.cpp on this run |
| `LLAMA_TEMP` | `0.7` | sampling temperature (`TEMP` is ignored when it is a path such as `/tmp`) |
| `SHOW_API_KEY` | `0` | `1` = print the whole API key in the install summary |
| `OFFLOAD` | `auto` | `auto` = keep the context and offload KV/layers to RAM if VRAM is short; `gpu` = shrink context instead |
| `MIN_CONTEXT` | `16384` | smallest context the probe will accept |
| `HEALTH_WAIT` | `900` | seconds to wait for llama-server to load before trying the next strategy |
| `KV_TYPE` | `q4_0` | KV-cache quantisation |
| `GPU_LAYERS` | `99` | layers on the GPU for the `gpu` / `kv-ram` strategies |
| `CUDA_ARCH` | `86` | CUDA architecture for the build |
| `WATCHDOG_ENABLED` | `1` | auto-restart crashed services, including a crashed llama-server |
| `WATCHDOG_MAX_RESTARTS` | `3` | llama-server restarts in a row before the watchdog gives up |

Logs: `/workspace/logs/` (llama-server, control, mission, watchdog).

## License

MIT, see `LICENSE`. Models are downloaded from Hugging Face and keep their own licenses.
