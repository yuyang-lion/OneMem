<div align="center">
  <img src="./docs/assets/logo.jpg" width="110" alt="OneMem Logo" />
  <h1>OneMem — Cross-Client AI Long-Term Memory MCP</h1>
</div>

<p align="center"><a href="https://yuyang-lion.github.io/OneMem/?lang=en"><strong>🌐 Official Website</strong></a></p>

<p align="center">
  <a href="./README.md">简体中文</a> |
  <strong>English</strong> |
  <a href="./README.ko.md">한국어</a> |
  <a href="./README.ru.md">Русский</a> |
  <a href="./README.ja.md">日本語</a>
</p>

[![CI](https://github.com/yuyang-lion/OneMem/actions/workflows/ci.yml/badge.svg)](https://github.com/yuyang-lion/OneMem/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(stdlib)-2ea44f)](#)
[![MCP Protocol](https://img.shields.io/badge/MCP-2024--11--05-6f42c1)](https://modelcontextprotocol.io/)

**Save a decision in one MCP client and pick it up in another.** OneMem lets Claude, Cursor, Codex, ChatGPT and other MCP clients retrieve project briefs, check source revisions and review proposed changes.

Choose **one backend per installation**. SQLite runs offline without WeKnora or an API key. WeKnora connects to an existing knowledge base and supports optional semantic retrieval and model reranking. The service never switches backends on failure.

**1.1.0 preview** · Windows, macOS and Linux installers for x64 and ARM64 include Python. Preview packages lack distribution signatures. For a source install, run `python3 src/server.py --console` after setup to inspect memories, relationships and decision history locally. Use `--console-write` for confirmed changes.

[Desktop installation](docs/DESKTOP_INSTALL.md) · [Console preview](https://yuyang-lion.github.io/OneMem/?lang=en#console) · [Stable releases](https://github.com/yuyang-lion/OneMem/releases) · [Legacy WeKnora receipt migration](docs/USER_MANUAL.md#升级旧版-weknora-操作回执)

---

## Interactive Architecture & 4 Core Memory Flows

![Memory Flow Interactive Architecture](./docs/assets/architecture-flow.svg)

![OneMem v2.1 Pluggable Dual-Backend Animated Architecture](./docs/assets/architecture-v2.1-flow.svg)

> **Live Interactive Demos (GitHub Pages)**: [Memory Flow (5 Languages)](https://yuyang-lion.github.io/OneMem/memory-flow-interactive.html?lang=en) | [AI Memory Decision & Routing](https://yuyang-lion.github.io/OneMem/memory-decision-flow.html?lang=en)
>
> **Install Wizard**: [pick SQLite (zero setup) or WeKnora and get a ready-to-run install command](https://yuyang-lion.github.io/OneMem/install-wizard.html?lang=en)

| Scenario | Trigger | Core Flow & Safeguards | Key Call |
| :--- | :--- | :--- | :--- |
| **1. Auto Read** | New session involving preferences or past projects | Browse or extend the profile on demand. Sessions load up to 1,500 profile characters and 30 recent catalog entries. | `memory_get_core_profile()` / `memory_search()` |
| **2. Auto Write & Dedup** | New preference, ADR, SOP, or "remember this" | Review changes and similar records in the same type and scope before merging. | `memory_upsert(type, title, content)` |
| **3. Conflict Supersede** | Preference change or outdated tech decision | Save the new decision with its Supersedes note, then remove the selected old active record. | `memory_supersede(old_doc_id, ...)` |
| **4. Mobile 24/7 Access** | Mac powered off; using iPhone / ChatGPT Web | Remote client `HTTPS + Bearer Token` → Tailscale Funnel / Caddy (Let's Encrypt 443) → Cloud OneMem → selected backend | `POST /memory-mcp` (constant-time auth) |

### AI Memory Decision & Routing Flow (What Gets Stored vs. Filtered)

![AI Memory Decision & Routing Flow](./docs/assets/memory-decision-flow.svg)

> **Interactive Decision Demo**: Open [docs/memory-decision-flow.html](./docs/memory-decision-flow.html?lang=en) to inspect the 3-gate pipeline: **① Secret Gate** (`Refused` on keys/passwords) → **② Long-Term Value & Noise Filter** (full PRDs/manuals stay in GitHub; only concise `[L3-Project]` summaries enter `mem`) → **③ L0–L4 Tier & Conflict Routing** (`memory_upsert` vs. `memory_supersede`).

---

## Key Features

- **Single Source of Truth (SSOT)**: one storage backend handles both persistence and retrieval — **WeKnora** (Vector + BM25 hybrid semantic search, advanced) or local **SQLite** (FTS5 keyword / CJK substring search, zero setup) — zero sync drift.
- **Two storage backends (`MEMORY_BACKEND`)**: `sqlite` (zero setup) / `weknora` (default when unset, so existing deployments are unchanged). Both backends expose 21 MCP tools.
- Review changes and similar records in the same type and scope before merging.
- **5-Tier Memory Taxonomy**: Automatic prefixes (`[L0-Profile]`, `[L1-Pref]`, `[L2-ADR]`, `[L3-Project]`, `[L4-SOP]`) inside a single KB.
- **Pre-write secret scanning** detects common API keys, tokens, private keys and passwords before saving.
- **Dual Transport**: Local `stdio` + always-on 24/7 `Streamable HTTP` with constant-time Bearer Token auth and `/health` endpoint.
- **Multilingual (`zh` / `en` / `ko` / `ru` / `ja`)**: Configure `MEMORY_MCP_LANG=en` in `.env` for localized profile titles and supersede notes.
- **One-Click Deployment**: Interactive `install.sh`, Docker Compose (+ optional Caddy auto-HTTPS), Linux `systemd`, Render / Railway manifests, and `pip` install.

---

## Choosing a Storage Backend

| | **SQLite (zero setup)** | **WeKnora (advanced)** |
| :--- | :--- | :--- |
| Best for | New users, single machine, 1-minute trial | Users who run (or will deploy) WeKnora |
| Requires | Nothing | `WEKNORA_BASE_URL` / `WEKNORA_API_KEY` / `WEKNORA_KB_ID` |
| Search | FTS5 trigram keyword / CJK substring (no semantic vectors) | Vector + BM25 hybrid semantic search |
| Multi-device | Single machine by default; to share across devices run the HTTP service on one server and connect every client remotely | Point every client at the same WeKnora + MCP service to share one memory |

> [!NOTE]
> Do not sync `memory.db` via iCloud / Dropbox — it can corrupt or conflict. When `MEMORY_BACKEND` is unset it is treated as `weknora`.

**Not sure which to pick?** Open the [online install wizard](https://yuyang-lion.github.io/OneMem/install-wizard.html?lang=en): choose a backend and deployment mode to get the install command, a `.env` preview and the client config.

```bash
# Run only one of the following commands
bash ./install.sh --backend sqlite  --mode local
bash ./install.sh --backend weknora --mode docker --caddy
```

## One-Click Deployment

### Option 1: Interactive Installer (Recommended — Docker / systemd / local)

```bash
git clone https://github.com/yuyang-lion/OneMem.git
cd OneMem
bash ./install.sh
```

Or run directly via `curl`:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/yuyang-lion/OneMem/main/install.sh)
```

### Option 2: Docker Compose (24/7 Cloud Server)

```bash
test -e .env || (umask 077 && cp .env.example .env)
# Edit .env: for WeKnora set WEKNORA_BASE_URL / WEKNORA_API_KEY / WEKNORA_KB_ID;
# for SQLite set MEMORY_BACKEND=sqlite and MEMORY_DB_PATH=/app/data/memory.db (persisted by the memory_data volume).
# Also set MEMORY_MCP_TOKEN, MEMORY_MCP_LANG=en

docker compose up -d
# Or enable automatic Let's Encrypt HTTPS with Caddy (requires MCP_DOMAIN):
docker compose --profile caddy up -d
```

### Option 3: Cloud One-Click Hosting (Render / Railway)

- **Render**: Import this repo as a Blueprint (`render.yaml` auto-generates `MEMORY_MCP_TOKEN`).
- **Railway**: Deploy directly from GitHub (`railway.json` + `deploy/Dockerfile`).

### Option 4: Linux `systemd` + Tailscale Funnel

```bash
bash ./install.sh --mode systemd
tailscale funnel --bg --https=443 --set-path /memory-mcp http://127.0.0.1:3789
```

### Option 5: Local `stdio` / `pip`

```bash
bash ./install.sh --mode local
python3 src/server.py --check
python3 src/server.py
```

---

## Client Configuration

See [client-configs/mcp-snippets.json](./client-configs/mcp-snippets.json).

- **Local `stdio`** (Antigravity / Claude Desktop / Cursor / Gemini / Muse / dsh):
```json
{
  "mcpServers": {
    "personal-memory": {
      "command": "python3",
      "args": ["/path/to/OneMem/src/server.py", "--env-file", "/path/to/OneMem/.env"]
    }
  }
}
```
- **Remote `Streamable HTTP`** (ChatGPT Web / iOS):
  - URL: `https://<your-domain-or-tailscale-host>/memory-mcp`
  - Header: `Authorization: Bearer <YOUR_MEMORY_MCP_TOKEN>`

---

## 21 MCP tools

| Tools | Purpose |
| :--- | :--- |
| `memory_get_core_profile`, `memory_read_core_profile`, `memory_list` | Read profile and catalog pages |
| `memory_search`, `memory_stats`, `memory_upsert` | Search, count and save memories |
| `memory_merge_preview`, `memory_merge_commit`, `memory_supersede` | Preview and confirm merges |
| `memory_get_project_brief`, `memory_read_active` | Resume work with cited project evidence and inspect the original Markdown |
| `memory_review` | Generate a read-only project report |
| `memory_archive_preview`, `memory_archive_commit`, `memory_archive_list`, `memory_restore` | Preview, confirm, inspect and restore archived versions |
| `memory_graph_retrieve` | Traverse explicit links between active memories in a project |
| `memory_history_search`, `memory_read_history` | Search and read imported conversations |
| `memory_queue_generation`, `memory_generation_status` | Queue a background project brief and read its result |

See the [project features guide](./docs/PROJECT_FEATURES.md) to configure project credentials, import conversation history, and run the background worker on either backend.

To resume work, call `memory_get_project_brief({"scope":"project-A","task":"verify the deployment"})`. Use the same scope in `memory_search` when looking for additional evidence. Treat partial results as incomplete.

Generate a report with `memory_review({"scope":"project-A"})`. Items unchanged for 90 days or more are flagged for review. Follow `next_cursor` to find merge candidates across pages within the same project and memory type. Each comparison looks back up to 1,000 catalog entries. Select records and review the preview before confirming an archive or merge.

Refresh the MCP connection after upgrading and check that `tools/list` returns 21 tools. WeKnora uses a separate archive knowledge base for confirmed merges, archiving and restoration.

---

## Documentation

- **User Manual**: [Markdown](./docs/USER_MANUAL.md) | [Word (.docx)](./docs/Personal-Memory-MCP-User-Manual.docx)
- **Install Wizard**: [install-wizard.html](./docs/install-wizard.html) ([GitHub Pages](https://yuyang-lion.github.io/OneMem/install-wizard.html?lang=en))
- **Interactive Architecture**: [docs/memory-flow-interactive.html](./docs/memory-flow-interactive.html)
- **PRD**: [Markdown](./docs/PRD.md) | [Word (.docx)](./docs/Personal-Memory-MCP-PRD.docx)
- **SPEC**: [Markdown](./docs/SPEC.md) | [Word (.docx)](./docs/Personal-Memory-MCP-SPEC.docx)

## License

[MIT](./LICENSE)
