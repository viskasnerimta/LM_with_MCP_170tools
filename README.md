[![M8ven Score](https://m8ven.ai/badge/mcp/viskasnerimta/lm_with_mcp_170tools)](https://m8ven.ai/mcp/viskasnerimta/lm_with_mcp_170tools?s=readme)

# LM_with_MCP_170tools

One-shot installer that turns a fresh GPU server (tested on vast.ai, Ubuntu + CUDA) into a self-hosted LLM workstation:

- **llama.cpp** built from source with CUDA, serving any GGUF model through the built-in **WebUI** and an **OpenAI-compatible API**
- **Native MCP support**: 19 MCP servers, including a dependency-light "mega" server with **170 tools** (files, shell, git, web search, scraping, RAG, memory, code sandbox, browser control and more)
- **`vanguard` CLI**: a multi-step autonomous agent that uses the same tools as the WebUI
- **Self-healing**: watchdog, health checks, automatic context-size probing, tool-call schema hardening and auto-correction

Everything lives under `/workspace`.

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
- **Self-healing:** watchdog restarts crashed services, context size is probed down automatically until the model fits, `vanguard doctor` / `vanguard selftest` for diagnostics.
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

The files in `servers/`, `agent/`, `config/` and `scripts/` are extracted verbatim from the installer so the code can be read and reviewed without digging through a 5,600-line shell script. If you change the installer, re-extract them.

## Requirements

| What | Notes |
|---|---|
| Linux GPU server with CUDA | NVIDIA GPU; `CUDA_ARCH` defaults to `86` (RTX 30xx / A-series), set e.g. `89` for RTX 40xx, `120` for RTX 50xx |
| Disk | model size + ~15 GB for builds and tools |
| VRAM | roughly the GGUF file size + a few GB for context |
| `SERPER_API_KEY` | required, for the web-search tools ([serper.dev](https://serper.dev)) |
| `HF_TOKEN` | optional, only for gated or private Hugging Face repos |
| `VANGUARD_API_KEY` | optional; if empty, a random key is generated for you |

## Quick start

```bash
export SERPER_API_KEY=your_serper_key
# export HF_TOKEN=hf_...            # only for gated/private models
bash LM_with_MCP_170tools.sh
```

The script asks which model to download:

```
================= MODEL SELECTION =================
  1) Gemma 4 31B abliterated (uncensored)          [paperscarecrow/Gemma-4-31B-it-abliterated]
  2) Gemma 4 31B Instruct (official weights)       [unsloth/gemma-4-31B-it-GGUF]
  3) Qwen3 32B (strong general + reasoning)        [unsloth/Qwen3-32B-GGUF]
  4) Qwen3 Coder 30B-A3B (coding, fast MoE)        [unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF]
  5) gpt-oss 20B (smaller, ~12 GB)                 [unsloth/gpt-oss-20b-GGUF]
  c) Custom Hugging Face repo (any GGUF repo, e.g. bartowski/...)
```

…then lists every `.gguf` in that repo with its size so you can pick the quantisation. Your choice is remembered for the next run (`/workspace/vanguard_config/model_choice.env`).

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

## Using it

- **WebUI:** `http://<server-ip>:10100`. Open *Settings → API Key* and paste the key printed at the end of the install (also stored in `/workspace/vanguard_config/api_key`).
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
/workspace/vanguard_status.sh
```

## Security

The model can run shell commands and edit files on the server. Treat it like giving someone a terminal:

- The server listens on `0.0.0.0:10100` and **always requires an API key**. Keep the key private.
- Use a dedicated, disposable machine. Do not put personal credentials on it.
- The control plane (`:8788`) and mission supervisor (`:8790`) listen on `127.0.0.1` only.
- Option 1 in the menu is an *abliterated* (safety-tuning removed) model. Pick a standard instruct model if you don't specifically need that.

## Useful settings

| Variable | Default | Meaning |
|---|---|---|
| `LLAMA_PORT` | `10100` | WebUI / API port |
| `CTX_SIZE` / `MAX_CONTEXT` | `131072` | context window (auto-probed down if it doesn't fit) |
| `KV_TYPE` | `q4_0` | KV-cache quantisation |
| `GPU_LAYERS` | `99` | layers offloaded to GPU |
| `CUDA_ARCH` | `86` | CUDA architecture for the build |
| `WATCHDOG_ENABLED` | `1` | auto-restart crashed services |

Logs: `/workspace/logs/` (llama-server, control, mission, watchdog).

## License

MIT, see `LICENSE`. Models are downloaded from Hugging Face and keep their own licenses.
