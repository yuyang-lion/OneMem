<div align="center">
  <img src="./docs/assets/logo.jpg" width="110" alt="OneMem Logo" />
  <h1>OneMem（一忆 · 跨端 AI 长期记忆中枢）</h1>
</div>

<p align="center"><a href="https://yuyang-lion.github.io/OneMem/"><strong>🌐 官方网站</strong></a></p>

<p align="center">
  <strong>简体中文</strong> |
  <a href="./README.en.md">English</a> |
  <a href="./README.ko.md">한국어</a> |
  <a href="./README.ru.md">Русский</a> |
  <a href="./README.ja.md">日本語</a>
</p>

[![Release](https://img.shields.io/github/v/release/yuyang-lion/OneMem)](https://github.com/yuyang-lion/OneMem/releases/latest)
[![CI](https://github.com/yuyang-lion/OneMem/actions/workflows/ci.yml/badge.svg)](https://github.com/yuyang-lion/OneMem/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(stdlib)-2ea44f)](#)
[![MCP Protocol](https://img.shields.io/badge/MCP-2024--11--05-6f42c1)](https://modelcontextprotocol.io/)

**在一个客户端记录决定，在另一个客户端接着做。** OneMem 把项目决策、偏好和操作经验保存到你选择的存储中。切换 Claude、Cursor、Codex 或 ChatGPT 等支持 MCP 的客户端后，可以按项目检索、核对原文和版本，再决定是否更新记忆。

[安装向导](https://yuyang-lion.github.io/OneMem/install-wizard.html?lang=zh) · [管理页预览](https://yuyang-lion.github.io/OneMem/#console) · [客户端配置](#客户端接入配置) · [21 个 MCP 工具](#mcp-工具一览) · [使用手册](docs/USER_MANUAL.md)

## 快速开始

1. **选一种存储**。SQLite 在本机离线运行，无需 WeKnora 或 API Key。已有 WeKnora 的用户可接入自己的知识库，按需配置语义召回和模型重排。一个安装只连接一个后端，故障时不会切到另一套存储。
2. **选安装方式**。Windows、macOS 和 Linux 的 x64、ARM64 [桌面安装包](#桌面离线安装包)目前属于 **1.1.0 预览版**。正式版本见 [GitHub Releases](https://github.com/yuyang-lion/OneMem/releases)。使用源码可按下方命令启动。
3. **连接客户端**。使用安装脚本输出的配置或桌面向导生成的 `onemem-client.json`，将 OneMem 条目合并到客户端。重新连接后，用 `tools/list` 核对工具清单。

在装有 Git 和 Python 3.9+ 的 macOS 或 Linux 上，首次体验 SQLite 可运行以下命令。启动后，在本机浏览器打开终端打印的临时链接。

```bash
git clone https://github.com/yuyang-lion/OneMem.git
cd OneMem
bash ./install.sh --backend sqlite --mode local
python3 src/server.py --console
```

[本机管理页](#本地记忆管理页)默认只读。可查看项目简报、查重建议、关系图和决策时间线。桌面应用启动后，回车进入只读查看，或点击「可写管理」。从右上角切换模式，保存前仍需核对预览。

> 升级前请备份用户配置和数据。旧版 WeKnora 用户请先检查[操作回执迁移说明](docs/USER_MANUAL.md#升级旧版-weknora-操作回执)。

---

## 动态产品架构图与核心记忆流转

![OneMem 全生命周期记忆流转动态图](./docs/assets/architecture-flow.svg)

![OneMem 独立双后端与 21 MCP 工具动态架构图](./docs/assets/architecture-v2.1-flow.svg)

> **在线动态交互演示（GitHub Pages）**：[动态产品架构图（支持 5 场景与双后端切换）](https://yuyang-lion.github.io/OneMem/#architecture) ｜ [记忆流转演示（五语言）](https://yuyang-lion.github.io/OneMem/memory-flow-interactive.html) ｜ [AI 记忆判定与路由（五语言）](https://yuyang-lion.github.io/OneMem/memory-decision-flow.html)
>
> **安装向导** [选择 SQLite（零部署）或 WeKnora，一键生成安装命令](https://yuyang-lion.github.io/OneMem/install-wizard.html?lang=zh)

| 场景 | 触发条件 | 核心链路与安全机制 | 关键调用 |
| :--- | :--- | :--- | :--- |
| **1. 自动读取** | 新会话涉及偏好/历史项目 | 读取核心画像前 1,500 字及最近最多 30 条目录，按需续读、分页和搜索 | `memory_get_core_profile()` / `memory_search()` |
| **2. 自动写入查重** | 产生新偏好、ADR、SOP 或口头“记住这个” | 写前检查凭据与相似记忆。相同范围的同名变更先展示差异，等待确认 | `memory_upsert(type, title, content)` / `memory_merge_commit` |
| **3. 冲突淘汰** | 偏好变更或旧技术选型被推翻 | `memory_list` 定位旧 `doc_id` → **先写入**带 `Supersedes` 演进说明的新版 → 成功后再移出旧记录 | `memory_supersede(old_doc_id, ...)` |
| **4. Mac 关机手机用** | Mac 关机或外出使用 iOS / ChatGPT Web | 手机端 `HTTPS + Bearer Token` → Tailscale Funnel / Caddy（Let's Encrypt 443）→ 常驻 OneMem 服务 → 所选存储 | `POST /memory-mcp`（恒定时间鉴权） |

### AI 记忆文档判定与路由动态架构图（什么存、什么不存）

![AI 记忆文档判定与路由动态架构图](./docs/assets/memory-decision-flow.svg)

> **交互式判定演示（五语言）**：打开 [docs/memory-decision-flow.html](./docs/memory-decision-flow.html) 可点击「长期偏好」「整份 PRD/手册」「推翻旧决策」「含敏感凭据」4 类场景，直观查看三道判定门控：
> 1. **敏感凭据硬拦截**：命中 `sk-*` / `sk_live_*` / `ghp_*` / `AIza*` / `AKIA*` / `xox*-` / `mmcp_` / JWT / 带凭据 DB URI / 私钥 / 明文密码直接 `Refused`；
> 2. **长期价值与信噪比评估**：整份 PRD / 手册 / 源码 / 流水账留在 GitHub（防记忆污染），仅按需提炼 `[L3-Project]` 摘要进 `mem`；
> 3. 新增记忆使用 `memory_upsert`。若返回待审阅差异，先请用户选择。明确推翻不同标题的旧决策时，可在同类型、同范围内使用 `memory_supersede`。

---

## 核心特性

- **接续项目**。简报列出决定和未完成事项。可沿来源 ID 和版本核对原文，再从关系图和时间线追溯变更。
- **隔离项目**。用独立凭据和存储位置限定每个项目的访问范围。普通查询的 `scope` 只用来筛选。
- **管理历史与任务**。先预览再导入历史对话，原始消息独立保存。可安排整理提醒，并用 worker 异步生成简报。[项目配置指南](docs/PROJECT_FEATURES.md)
- **两种存储各自独立**。SQLite 和 WeKnora 都提供 21 个 MCP 工具。只有 WeKnora 支持可选的向量召回和模型重排。
- **归档后再合并**。确认后先保存原文并验证新记录，再移出旧记录。新记录仍在索引中时，可以重试同一个预览。
- **5 层结构化记忆模型**：自动规范化前缀（`[L0-Profile]` / `[L1-Pref]` / `[L2-ADR]` / `[L3-Project]` / `[L4-SOP]`），单知识库清晰分层。
- **写前安全门控**。内置敏感凭据扫描、按类型和范围查重，以及支持超过 1000 条记忆的动态分页。
- **双协议传输**：同时支持本地 `stdio` 与云端 7×24 `Streamable HTTP`（恒定时间 Bearer Token 鉴权 + `/health` 探活）。
- **零依赖 & 一键部署**：提供交互式 `install.sh`、Docker Compose（含可选 Caddy 自动 HTTPS）、Linux `systemd`、Render / Railway 云平台一键部署与 `pip` 安装。
- **数据主权兜底**：SQLite 可使用数据库 `.backup`。WeKnora 可用 `backup_to_markdown.py` 导出活跃记忆，另行备份知识库及操作回执。

---

## 存储后端选择

| | **SQLite（零部署）** | **WeKnora（进阶）** |
| :--- | :--- | :--- |
| 适合 | 新用户、单机、离线使用 | 已有或愿意部署 WeKnora 的用户 |
| 需要 | Python 自带的 sqlite3，桌面包已内置 | `WEKNORA_BASE_URL` / `WEKNORA_API_KEY` / `WEKNORA_KB_ID` |
| 检索 | FTS5 trigram 关键词 / 中文子串（无语义向量） | Vector + BM25 混合语义检索 |
| 多设备共享 | 默认单机；跨设备请把 HTTP 服务部署到一台服务器，各端远程连接 | 所有端连同一个 WeKnora 与 MCP 服务即共用一份记忆 |

> [!NOTE]
> 不要用 iCloud / Dropbox 同步 `memory.db`，容易损坏或冲突。`MEMORY_BACKEND` 未设置时一律按 `weknora` 处理。

**不确定怎么选？** 打开 [在线安装向导](https://yuyang-lion.github.io/OneMem/install-wizard.html?lang=zh)：选后端与部署方式，自动生成安装命令、`.env` 预览与客户端配置。

```bash
# 只运行与你所选方案对应的一行
bash ./install.sh --backend sqlite  --mode local
bash ./install.sh --backend weknora --mode docker --caddy
```

## 桌面离线安装包

1.1.0 预览包均内置 Python。按操作系统和处理器选择一份安装包。

| 系统 | 安装包 | 首次启动 |
| --- | --- | --- |
| Windows x64 / ARM64 | `Setup.exe` | 运行图形向导，完成后从开始菜单打开 OneMem |
| macOS Intel / Apple 芯片 | `.pkg` | 安装后在「应用程序 → OneMem」打开 OneMem.app |
| Debian / Ubuntu x64 / ARM64 | `.deb` | 安装后以日常账户运行 `onemem --setup` |
| 其他 glibc Linux x64 / ARM64 | `.tar.gz` | 解压后运行 `./OneMem/install.sh` |

首次安装从 SQLite 和 WeKnora 中选择一种。预览包尚未完成发行签名和 macOS 公证。[六个平台的安装验证](https://github.com/yuyang-lion/OneMem/actions/runs/49096667333)覆盖首次安装、中文读写、后台任务和同版本重装。登录 GitHub 后可在该次运行的 Artifacts 区域下载测试包，查看包内的 `SHA256SUMS`。

[选择安装包、配置客户端及升级](docs/DESKTOP_INSTALL.md) · [各平台构建与验证](.github/workflows/desktop.yml)

## 其他部署方式

### 方式 1：交互式一键脚本（推荐 — 支持 Docker / systemd / 本地 stdio）

```bash
git clone https://github.com/yuyang-lion/OneMem.git
cd OneMem
bash ./install.sh
```

或直接一行命令远程安装：

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/yuyang-lion/OneMem/main/install.sh)
```

脚本将自动引导你：
1. 选择存储后端（`sqlite` 默认 / `weknora`）与部署模式（`docker` / `systemd` / `local`）；
2. 选 WeKnora 时填入地址、API Key、知识库 ID（选 SQLite 则无需填写），并自动生成高强度 `MEMORY_MCP_TOKEN`（写入 `chmod 600 .env`）；
3. 校验后端（WeKnora 连通性 / SQLite 可用性）与 `/health` 探活；
4. 输出可直接复制粘贴的多端 MCP 客户端配置。

也可以用 `--backend sqlite` 或 `--backend weknora` 直接指定方案。SQLite 只写入本地数据库配置，提供本地词法检索。WeKnora 使用自己的知识库，可按需启用语义召回和模型重排。用户选择的方案与保留的 `.env` 冲突时，安装脚本会停止。切换方案需要重新配置，已有记忆不会自动迁移。

### 方式 2：Docker Compose 一键启动（云主机 7×24）

```bash
test -e .env || (umask 077 && cp .env.example .env)
# 编辑 .env：WeKnora 后端填 WEKNORA_BASE_URL / WEKNORA_API_KEY / WEKNORA_KB_ID；
# SQLite 后端设 MEMORY_BACKEND=sqlite、MEMORY_DB_PATH=/app/data/memory.db（命名卷 memory_data 持久化）；另需 MEMORY_MCP_TOKEN

# 仅启动 HTTP MCP 服务（监听 127.0.0.1:3789）
docker compose up -d

# 或同时启用 Caddy 自动申请 Let's Encrypt HTTPS 证书（需配置 MCP_DOMAIN）
docker compose --profile caddy up -d
```

### 方式 3：云平台一键部署（无需自备服务器）

仓库已内置 `render.yaml` 与 `railway.json`，Fork 到你的 GitHub 后可直接接入云平台一键托管：

- **Render**：在 [Render Dashboard](https://dashboard.render.com/blueprints) 选择 Blueprint 导入本仓库（自动识别 `render.yaml` 并生成随机 `MEMORY_MCP_TOKEN`）。
- **Railway**：在 [Railway](https://railway.app/new) 选择从 GitHub 仓库部署（自动识别 `railway.json` 与 `deploy/Dockerfile`）。
- **Fly.io / Zeabur / Coolify / Dokploy / Portainer**：直接使用根目录 `deploy/Dockerfile` 构建即可。

### 方式 4：Linux 裸机 `systemd` + Tailscale Funnel（零 Docker）

```bash
bash ./install.sh --mode systemd
# 一键通过 Tailscale Funnel 获得正式 Let's Encrypt HTTPS 公网端点：
tailscale funnel --bg --https=443 --set-path /memory-mcp http://127.0.0.1:3789
```

### 方式 5：本地 `stdio` 模式 / `pip` 安装（macOS / Linux）

```bash
# 直接运行（零依赖）
bash ./install.sh --mode local
python3 src/server.py --check   # 诊断连通性
python3 src/server.py           # stdio 模式

# 或安装为系统命令行工具
pip install .
personal-memory-mcp --check
```

---

## 客户端接入配置

完整模板见 [client-configs/mcp-snippets.json](./client-configs/mcp-snippets.json)。

### 本地 `stdio`（Antigravity / Claude Desktop / Cursor / Gemini / Muse AI / dsh）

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

### 远程 `Streamable HTTP`（ChatGPT Web / iOS 及其他 Remote MCP 客户端）

- **Endpoint URL**：`https://<your-domain-or-tailscale-host>/memory-mcp`（或 `/mcp`）
- **Header**：`Authorization: Bearer <YOUR_MEMORY_MCP_TOKEN>`

---

## MCP 工具一览

| 工具名 | 用途 |
| :--- | :--- |
| `memory_get_core_profile` | 读取核心画像前 1,500 字、活跃记忆总数和最近更新的最多 30 条目录 |
| `memory_read_core_profile` | 按 `doc_id`、`offset`、`revision` 继续读取超长核心画像 |
| `memory_search` | 传入 `scope` 按精确项目和类型查找证据。省略范围时使用原有后端检索 |
| `memory_get_project_brief` | 读取指定项目的概况、当前决定、待续线索和参考做法，每条都附来源 |
| `memory_read_active` | 按范围、文档 ID 和版本分段核对活跃记忆原文 |
| `memory_upsert` | 新建记忆或返回现有 ID。遇到同范围的同名变更或疑似重复时返回差异供确认 |
| `memory_merge_preview` | 查看选定原文，再为同类型、同范围的记忆提供一份合并稿 |
| `memory_merge_commit` | 用户确认后提交原样草稿，归档旧记忆并发布新稿 |
| `memory_supersede` | 以不同标题替换同类型、同范围的已选记录。同名变更返回待确认预览 |
| `memory_list` | 按标题前缀查看活跃目录，传入 `limit` 开启分页 |
| `memory_stats` | 按需统计活跃记忆总数及各层条数 |
| `memory_review` | 按指定项目生成只读整理报告，按页查看归档、合并和待核对建议 |
| `memory_archive_preview` | 按所选活跃记录 ID 生成带编号的归档预览 |
| `memory_archive_commit` | 确认同一预览，逐条归档并报告结果 |
| `memory_archive_list` | 列出历史版本，传入 `archive_id` 可读取原始 Markdown |
| `memory_restore` | 恢复历史版本。若存在当前版本，确认后传入 `current_doc_id` 替换，并归档当前版本 |
| `memory_graph_retrieve` | 沿记忆中的显式关系查找同项目的关联原文 |
| `memory_history_search`、`memory_read_history` | 检索和分页读取独立历史库中的对话 |
| `memory_queue_generation`、`memory_generation_status` | 提交后台项目简报并查询结果 |

需要项目专属令牌、导入历史对话或运行常驻 worker 时，请按所选后端完成配置。 [项目功能配置](./docs/PROJECT_FEATURES.md)

新会话调用 `memory_get_core_profile({})`。若 `profile_has_more` 为真，用 `core_profile_doc_id`、`profile_next_offset` 和 `profile_revision` 调用 `memory_read_core_profile`。继续读取期间若原文已变更，从启动调用重新开始。SQLite 和 OneMem 创建的 WeKnora Markdown 记忆均可分段读回原文。WeKnora 导入文档若只提供索引分块，`profile_source` 标为 `indexed_chunks`。

用 `memory_list({"prefix":"[L3-Project]","limit":30})` 浏览项目目录，并将返回的 `next_cursor` 传入同一个筛选条件下的下一次调用，直到 `has_more` 为假。浏览的是实时目录，翻页期间若有写入，重新从第一页可以刷新顺序。按前缀浏览时，WeKnora 的单页响应中 `total` 为 `null`，需要精确层级统计时调用 `memory_stats({})`。`limit` 和 `cursor` 都省略时，`memory_list` 仍返回原有的完整列表。

SQLite 自动保存被替换的历史版本。WeKnora 使用独立知识库，各端将 `WEKNORA_ARCHIVE_KB_ID` 指向同一个归档库即可。历史记录以草稿保存，并排除在活跃记忆检索之外。归档校验失败时，当前记忆会保留。

### 换一个客户端继续项目

在连接同一部署的另一个客户端中说「读取 OneMem 的项目开工简报，继续部署验收」。客户端可调用 `memory_get_project_brief({"scope":"OneMem","task":"继续部署验收"})`，用简报中的当前决定和待续线索给出下一步。需要原文时，用该条的 `scope`、`doc_id` 和 `revision` 调用 `memory_read_active`。按任务补查时，为 `memory_search` 传入同一 `scope`。

使用 WeKnora 时，可以给 `memory_search` 或带任务的 `memory_get_project_brief` 传 `"semantic":true`，找回表达不同但含义相近的项目证据。大库的范围查询会使用后端的定向检索，SQLite 按项目范围定位，WeKnora 用索引补充目录上限外的候选。所有结果仍可按版本读取可信原文。

配置 WeKnora 重排模型后，用 `"rerank":true` 对项目候选重排。需要在后台维护简报快照时，运行 `python3 src/server.py --refresh-project OneMem --refresh-interval 60`。 [自动刷新用法](./docs/USER_MANUAL.md#77-自动刷新项目简报)

简报为只读操作。若返回 `partial`，说明只核对了部分材料；`empty` 表示读取完成但没有可用材料；`unavailable` 表示本次无法建立可用的目录视图。详见 [项目开工简报 SPEC](docs/PROJECT_BRIEF_SPEC.md)。

### 在 AI 对话里主动归档

让 AI 列出候选记忆，回复「归档第 1、3 条」，核对它展示的最终清单后确认。客户端用选中记录的 `doc_ids` 调用 `memory_archive_preview`，再用返回的 `preview_id` 和 `confirm: true` 调用 `memory_archive_commit`。每批最多 30 条。

- `archived` 表示原文已验证且活跃记录已移除。返回的 `archive_id` 可传给 `memory_archive_list` 或 `memory_restore`。
- `changed` 表示原文版本有变化，这条需要重新预览和确认。其他可安全归档的记录继续执行。
- `pending` 表示等待确认后端结果。用相同的 `preview_id` 重试。已完成的条目会返回原结果。
- 归档库不可用时，未处理的条目标记为 `blocked`。归档库恢复后可重试同一预览。

恢复异常时用相同参数重试。只有用户明确要求再次恢复同一个历史版本时，才传入新的 `request_id`。WeKnora 的恢复记录可能正在建立索引，可通过 `parse_status` 查看写回时的状态。

SQLite 把主动归档和恢复的操作记录保存在记忆数据库内。WeKnora 使用本机的 `MEMORY_ARCHIVE_STATE_PATH`，Docker 默认写入持久卷。备份记忆时一并备份该路径加 `.d` 的 JSON 回执目录。各客户端通过同一个 OneMem 服务执行预览、确认和重试，可共享操作结果。在 WeKnora 外部直接修改记录时，归档的版本检查与上游删除之间仍可能发生并发变更。WeKnora 导入文档若无法取得原始 Markdown，预览会把该条标记为不可归档。

### 在 AI 对话里查重与合并

例如，两个 AI 分别记下「项目 A 用 uv 安装依赖」和「项目 A 用 uv 管包」。写入时发现相似内容，AI 会展示差异，让你决定合并、保留不同标题或取消。同一项目的同名正文变更也需要确认。不同项目的同名记录各自保存。

已有记录可以从搜索结果选中 1–10 条。客户端先用 `memory_merge_preview({"doc_ids":[...]})` 读取原文，再传入拟定的 `title` 和 `content` 生成合并预览。请用户核对保留的信息、冲突和最终正文。确认后，把原样返回的 `draft`、`preview_id` 和 `confirm: true` 传给 `memory_merge_commit`。候选必须具有相同的已知类型和范围，旧记录缺少归属时需要先核对。

合并成功会返回新记忆的 `doc_id` 和各源的 `archive_id`。WeKnora 尚在索引新稿时会返回 `pending`，可用同一个已确认预览重试。预览后若原文或草稿改变，需要重新确认。WeKnora 用向量搜索提出候选，SQLite 用正文一致和词面相似度提出候选。写入新标题时如果查重服务失效，响应会明确提示降级。

### 在 AI 对话里整理项目记忆

对 AI 说「帮我整理项目 `project-A` 的记忆，先给我报告」。报告列出有明确结项、废弃或替换证据的归档候选，并比较同一项目、同一类型的相同正文、共同标签或标题词组。续读时也会查找跨页合并候选，每次最多回读本页之前最近的 1,000 条目录记录。90 天及以上未更新的条目会单独列为待核对，并显示最后更新时间。更新时间只用于提醒。

客户端调用 `memory_review({"scope":"project-A"})`，每页默认扫描 30 条活跃记录，最多 50 条。续读时保留同一个 `scope` 和页大小，并把响应的 `next_cursor` 传入请求的 `cursor`，直到 `complete` 为真。`comparison_records` 提供候选引用的前页来源，`comparison` 报告跨页比较覆盖情况。目录或原文临时读失败时，可用返回的游标继续。目录位置变动时，从第一页重新生成报告。

用 `python3 src/server.py --review-reminder project-A` 生成该项目的最新整理报告。有候选、待核对项或扫描不完整时，命令会输出提醒。可用 cron 等调度器定期执行，共享安装也可配置 HTTPS webhook 接收摘要。 [定期整理提醒](./docs/USER_MANUAL.md#75-启用定期整理提醒)

报告仅供查看。用户从报告中选出记录后，AI 再通过已有的归档或合并预览核对当前原文，并由用户确认操作。生成报告与翻页都可以在 SQLite 和 WeKnora 上使用。

---

## 升级与检查

用 `tools/list` 核对部署版本。1.1.0 预览版提供 21 个工具。可调用 `memory_review({"scope":"project-A","scan_limit":3})` 验证只读报告。WeKnora 归档使用独立归档知识库和持久化操作记录。 [使用手册](./docs/USER_MANUAL.md) · [技术规格](./docs/SPEC.md) · [Hindsight 能力与验收进度](./docs/PROJECT_BRIEF_PRD.md#当前完成率)

## 常用运维命令（Makefile）

```bash
make install    # 运行交互式一键安装向导
make up         # Docker Compose 启动 HTTP MCP
make up-caddy   # Docker Compose 启动 HTTP MCP + Caddy HTTPS
make check      # 校验 .env 配置与所选后端
make test       # 运行全部零依赖单元测试
make token      # 生成新的随机 Bearer Token
make backup     # 仅 WeKnora，导出活跃记忆为本地 Markdown
```

---

## 本地记忆管理页

已配置的用户可以双击 OneMem，或运行 `python3 src/server.py --desktop` 自动打开浏览器。点击「只读查看」或「可写管理」。需要切换时，点右上角当前模式。桌面启动链接允许选择写入权限，请勿分享。切换会使旧会话和未提交的预览失效。

如需固定只读，运行 `make console` 或 `python3 src/server.py --console`，在同一台电脑上打开终端打印的完整链接。可按项目核对原文、并排查看整理建议、用 MCP 相同的参数测试检索。此命令提供只读页面，单独启动，默认不会随 MCP 开启。链接有效期一小时，请勿分享。

要修改记忆，运行 `make console-write` 或 `python3 src/server.py --console-write --scope OneMem`，将 OneMem 换成项目名。变更先预览，再确认。可新建、编辑、合并、归档和恢复记忆，也能查看整理报告、排队生成项目简报、按范围导出备份。WeKnora 安装需要配置独立归档库才能编辑、合并、归档和恢复。

点击左侧 OneMem 下方的项目名可搜索切换，点右侧「＋」可新建并直接进入项目。可写模式保留空项目和最近选择。[项目管理说明](./docs/USER_MANUAL.md#新建和切换项目)

首次打开没有数据时，选择「接入与采集」。可接入 Codex、Claude Code、Cursor 或 WorkBuddy，查看最近通信和记忆来源，也能从选中的本机对话中提取候选、查重并保存。[接入和采集操作说明](./docs/USER_MANUAL.md#接入客户端和采集记忆)

可写模式下，记忆详情的「删除」只移除当前活跃记录。确认「永久删除」后无法撤销，不会创建归档。需要保留原文时请选择「归档」。[查看记忆来源与历史对话导入方法](./docs/USER_MANUAL.md#为什么看不到之前的聊天或记忆)

「关系图」可沿明确记录的关联查看来源，「决策时间线」可回看被替代的决策。「历史对话」独立浏览和搜索原始消息，可写模式支持导入前预览和导入结果核对。

[关系图、决策和历史导入](docs/USER_MANUAL.md#查看关系决策和历史对话) · [可写管理页使用说明](docs/USER_MANUAL.md#在管理页修改记忆) · [启动及项目权限](docs/USER_MANUAL.md#本机只读管理页面) · [功能与验收进度](docs/CONSOLE_PLAN.md)

![OneMem 本地记忆页，使用合成数据](docs/assets/console-memories.png)

## 版本发布

候选版本为 `1.1.0`。每次发版都使用 `vX.Y.Z` 标签，并在 GitHub Release 的标题中写明版本号，在正文中附上本次发布摘要。打标签前核对 `pyproject.toml` 和 `python3 src/server.py --version` 与标签一致。摘要说明主要变化、升级影响和已完成的验证。 [GitHub Releases](https://github.com/yuyang-lion/OneMem/releases)

## 项目文档

- **产品使用手册（User Manual）**：[Markdown 版](./docs/USER_MANUAL.md) ｜ [Word 版 (.docx)](./docs/Personal-Memory-MCP-User-Manual.docx)
- **在线安装向导**：[install-wizard.html](./docs/install-wizard.html)（[GitHub Pages](https://yuyang-lion.github.io/OneMem/install-wizard.html?lang=zh)）
- **动态交互式架构图**：[记忆流转 4 场景](./docs/memory-flow-interactive.html) ｜ [AI 记忆判定与路由](./docs/memory-decision-flow.html) ｜ [高清 SVG 图](./docs/assets/architecture-flow.svg)
- **产品需求文档（PRD）**：[Markdown 版](./docs/PRD.md) ｜ [Word 版 (.docx)](./docs/Personal-Memory-MCP-PRD.docx)
- **技术规格说明书（SPEC）**：[Markdown 版](./docs/SPEC.md) ｜ [Word 版 (.docx)](./docs/Personal-Memory-MCP-SPEC.docx)

---

## 目录结构

```text
OneMem/
├── install.sh                         # 一键部署脚本（Docker / systemd / local）
├── docker-compose.yml                 # 根目录一键 Docker Compose（含可选 Caddy HTTPS）
├── render.yaml                        # Render Blueprint 一键部署清单
├── railway.json                       # Railway 一键部署清单
├── pyproject.toml                     # Python 打包配置（零运行时依赖）
├── Makefile                           # 常用运维快捷命令
├── .env.example                       # 脱敏环境变量模板
├── LICENSE                            # MIT 开源协议
├── src/
│   ├── server.py                      # 核心 MCP 服务（stdio + HTTP + --check）
│   ├── onemem_console/                # 本机管理页及静态资源
│   ├── history_import.py              # 历史对话解析
│   ├── weknora_receipts.py            # WeKnora 操作回执
│   ├── migrate_weknora_receipts.py    # 旧版回执离线转换
│   └── backup_to_markdown.py          # 单向只读 Markdown 灾备导出
├── tests/
│   └── test_server.py                 # 零依赖单元测试
├── deploy/
│   ├── desktop/                        # 三平台安装包、启动器和校验脚本
│   ├── Dockerfile                     # 非 root 多端通用镜像 + HEALTHCHECK
│   ├── Caddyfile                      # Caddy 自动 HTTPS 反代配置
│   ├── personal-memory-mcp.service    # Linux systemd 模板
│   └── docker-compose.yml             # 兼容入口（include 根目录 compose）
├── client-configs/
│   └── mcp-snippets.json              # 多端通用脱敏 MCP 接入模板
├── docs/
│   ├── DESKTOP_INSTALL.md                   # 桌面安装、升级及校验
│   ├── install-wizard.html                   # 网页安装向导（选 SQLite / WeKnora，五语言）
│   ├── USER_MANUAL.md                        # 产品使用手册（Markdown）
│   ├── Personal-Memory-MCP-User-Manual.docx  # 产品使用手册（Word）
│   ├── memory-flow-interactive.html          # 动态交互式架构图（4 大场景可演示）
│   ├── assets/architecture-flow.svg          # 高清静态架构全景图（SVG）
│   ├── PRD.md                                # 产品需求文档（Markdown）
│   ├── SPEC.md                               # 技术规格说明书（Markdown）
│   ├── Personal-Memory-MCP-PRD.docx          # 产品需求文档（Word）
│   └── Personal-Memory-MCP-SPEC.docx         # 技术规格说明书（Word）
└── .github/workflows/                 # 跨平台验证、镜像构建与标签发布
```

## License

[MIT](./LICENSE)
