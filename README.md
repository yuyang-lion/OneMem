# Personal Long-Term Memory MCP

<p align="center">
  <strong>简体中文</strong> |
  <a href="./README.en.md">English</a> |
  <a href="./README.ko.md">한국어</a> |
  <a href="./README.ru.md">Русский</a> |
  <a href="./README.ja.md">日本語</a>
</p>

[![CI](https://github.com/yuyang-lion/Personal-Memory-MCP-App/actions/workflows/ci.yml/badge.svg)](https://github.com/yuyang-lion/Personal-Memory-MCP-App/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(stdlib)-2ea44f)](#)
[![MCP Protocol](https://img.shields.io/badge/MCP-2024--11--05-6f42c1)](https://modelcontextprotocol.io/)

**零外部依赖**（纯 Python 3.9+ 标准库）的跨多端 AI 长期记忆 MCP 服务。以云端 **WeKnora** 作为单一真相源（SSOT）与混合语义检索引擎，一套记忆无缝服务 **Antigravity / Claude Desktop / Cursor / OpenCode / WorkBuddy / Paseo (Codex & Claude Code) / Gemini / Muse AI / DeepSeek Harness (dsh) / ChatGPT（含 iOS / Web）** 等全部 AI 客户端。

**注意注意**。需要自己有自己的weknora 服务器，或者公司提供给你weknora 服务器。

---

## 动态架构图与四大记忆流转场景

![Memory Flow Interactive 架构全景图](./docs/assets/architecture-flow.svg)

> **在线动态交互演示（GitHub Pages）**：[记忆流转 4 场景（五语言）](https://yuyang-lion.github.io/Personal-Memory-MCP-App/memory-flow-interactive.html) ｜ [AI 记忆判定与路由](https://yuyang-lion.github.io/Personal-Memory-MCP-App/memory-decision-flow.html)（本地文件：[docs/memory-flow-interactive.html](./docs/memory-flow-interactive.html)）
>
> **安装向导**：[选择 SQLite（零部署）或 WeKnora，一键生成安装命令](https://yuyang-lion.github.io/Personal-Memory-MCP-App/install-wizard.html?lang=zh)

| 场景 | 触发条件 | 核心链路与安全机制 | 关键调用 |
| :--- | :--- | :--- | :--- |
| **1. 自动读取** | 新会话涉及偏好/历史项目 | 本地 7 端（`stdio` / API）→ Memory MCP v2.0 → WeKnora `<2ms` 内网拉取 `[L0-Profile]` + 混合检索 | `memory_get_core_profile()` / `memory_search()` |
| **2. 自动写入查重** | 产生新偏好、ADR、SOP 或口头“记住这个” | 写前正则拦截 `sk-*`/`ghp_*`/私钥/明文密码 → 自动补前缀 `[L1-Pref]`/`[L4-SOP]` → 同名查重删旧建新 | `memory_upsert(type, title, content)` |
| **3. 冲突淘汰** | 偏好变更或旧技术选型被推翻 | `memory_list` 定位旧 `doc_id` → `DELETE` 彻底清除旧切片 → 写入带 `Supersedes` 演进说明的新版 | `memory_supersede(old_doc_id, ...)` |
| **4. Mac 关机手机用** | Mac 关机或外出使用 iOS / ChatGPT Web | 手机端 `HTTPS + Bearer Token` → Tailscale Funnel / Caddy（Let's Encrypt 443）→ 云端 `:3789` → 同机 WeKnora `127.0.0.1:8080` | `POST /memory-mcp`（恒定时间鉴权） |

### AI 记忆文档判定与路由动态架构图（什么存、什么不存）

![AI 记忆文档判定与路由动态架构图](./docs/assets/memory-decision-flow.svg)

> **交互式判定演示**：打开 [docs/memory-decision-flow.html](./docs/memory-decision-flow.html) 可点击「长期偏好」「整份 PRD/手册」「推翻旧决策」「含敏感凭据」4 类场景，直观查看三道判定门控：
> 1. **敏感凭据硬拦截**：命中 `sk-*` / `ghp_*` / `AIza*` / `AKIA*` / 私钥 / 明文密码直接 `Refused`；
> 2. **长期价值与信噪比评估**：整份 PRD / 手册 / 源码 / 流水账留在 GitHub（防记忆污染），仅按需提炼 `[L3-Project]` 摘要进 `mem`；
> 3. **L0–L4 分层与冲突路由**：新增/更新走 `memory_upsert`，推翻旧决策先 `memory_list` 查旧 ID 再 `memory_supersede` 删旧建新。

---

## 核心特性

- **单一真相源（SSOT）**：直连 WeKnora 知识库，同时承担持久化存储与 Vector + BM25 混合语义检索，彻底消除多端同步漂移。
- **5 层结构化记忆模型**：自动规范化前缀（`[L0-Profile]` / `[L1-Pref]` / `[L2-ADR]` / `[L3-Project]` / `[L4-SOP]`），单知识库清晰分层。
- **防写烂与写前安全门控**：内置敏感凭据正则拦截（`sk-*`、`ghp_*`、`AIza*`、`AKIA*`、私钥块、明文密码）、同名查重删旧建新、`memory_supersede` 冲突淘汰。
- **双协议传输**：同时支持本地 `stdio` 与云端 7×24 `Streamable HTTP`（恒定时间 Bearer Token 鉴权 + `/health` 探活）。
- **零依赖 & 一键部署**：提供交互式 `install.sh`、Docker Compose（含可选 Caddy 自动 HTTPS）、Linux `systemd`、Render / Railway 云平台一键部署与 `pip` 安装。
- **数据主权兜底**：内置 `backup_to_markdown.py` 单向只读导出，随时将全部记忆导出为本地 Markdown，无供应商锁定。

---

## 一键部署（5 种方式任选）

### 方式 1：交互式一键脚本（推荐 — 支持 Docker / systemd / 本地 stdio）

```bash
git clone https://github.com/yuyang-lion/Personal-Memory-MCP-App.git
cd Personal-Memory-MCP-App
./install.sh
```

或直接一行命令远程安装：

```bash
curl -fsSL https://raw.githubusercontent.com/yuyang-lion/Personal-Memory-MCP-App/main/install.sh | bash
```

脚本将自动引导你：
1. 选择部署模式（`docker` / `systemd` / `local`）；
2. 填入 WeKnora 地址、API Key、知识库 ID，并自动生成高强度 `MEMORY_MCP_TOKEN`（写入 `chmod 600 .env`）；
3. 校验 WeKnora 连通性与 `/health` 探活；
4. 输出可直接复制粘贴的多端 MCP 客户端配置。

> 也支持非交互指定模式：`./install.sh --mode docker --caddy`、`./install.sh --mode systemd`、`./install.sh --mode local`。

### 方式 2：Docker Compose 一键启动（云主机 7×24）

```bash
cp .env.example .env && chmod 600 .env
# 编辑 .env 填入 WEKNORA_BASE_URL / WEKNORA_API_KEY / WEKNORA_KB_ID / MEMORY_MCP_TOKEN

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
./install.sh --mode systemd
# 一键通过 Tailscale Funnel 获得正式 Let's Encrypt HTTPS 公网端点：
tailscale funnel --bg --https=443 --set-path /memory-mcp http://127.0.0.1:3789
```

### 方式 5：本地 `stdio` 模式 / `pip` 安装（macOS / Linux）

```bash
# 直接运行（零依赖）
cp .env.example .env && chmod 600 .env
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
      "args": ["/path/to/personal-memory-mcp/src/server.py"]
    }
  }
}
```

### 远程 `Streamable HTTP`（ChatGPT Web / iOS 及其他 Remote MCP 客户端）

- **Endpoint URL**：`https://<your-domain-or-tailscale-host>/memory-mcp`（或 `/mcp`）
- **Header**：`Authorization: Bearer <YOUR_MEMORY_MCP_TOKEN>`

---

## 五大 MCP 工具一览

| 工具名 | 用途 |
| :--- | :--- |
| `memory_get_core_profile` | 一键拉取 `[L0-Profile] 个人核心画像` 全文与活跃记忆目录 |
| `memory_search` | 调用 WeKnora Vector + BM25 混合语义检索（支持按层级过滤） |
| `memory_upsert` | 写前敏感凭据拦截 + 标准化前缀 + 同名查重删旧建新写入 WeKnora |
| `memory_supersede` | 删除过时的旧记忆 `doc_id` 并写入带演进说明的新版 |
| `memory_list` | 列出知识库中全部活跃记忆（支持前缀筛选） |

---

## 常用运维命令（Makefile）

```bash
make install    # 运行交互式一键安装向导
make up         # Docker Compose 启动 HTTP MCP
make up-caddy   # Docker Compose 启动 HTTP MCP + Caddy HTTPS
make check      # 校验 .env 配置与 WeKnora 连通性
make test       # 运行全部零依赖单元测试
make token      # 生成新的随机 Bearer Token
make backup     # 单向只读导出全部记忆为本地 Markdown
```

---

## 项目文档

- **产品使用手册（User Manual）**：[Markdown 版](./docs/USER_MANUAL.md) ｜ [Word 版 (.docx)](./docs/Personal-Memory-MCP-User-Manual.docx)
- **动态交互式架构图**：[记忆流转 4 场景](./docs/memory-flow-interactive.html) ｜ [AI 记忆判定与路由](./docs/memory-decision-flow.html) ｜ [高清 SVG 图](./docs/assets/architecture-flow.svg)
- **产品需求文档（PRD）**：[Markdown 版](./docs/PRD.md) ｜ [Word 版 (.docx)](./docs/Personal-Memory-MCP-PRD.docx)
- **技术规格说明书（SPEC）**：[Markdown 版](./docs/SPEC.md) ｜ [Word 版 (.docx)](./docs/Personal-Memory-MCP-SPEC.docx)

---

## 目录结构

```text
personal-memory-mcp/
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
│   └── backup_to_markdown.py          # 单向只读 Markdown 灾备导出
├── tests/
│   └── test_server.py                 # 零依赖单元测试
├── deploy/
│   ├── Dockerfile                     # 非 root 多端通用镜像 + HEALTHCHECK
│   ├── Caddyfile                      # Caddy 自动 HTTPS 反代配置
│   ├── personal-memory-mcp.service    # Linux systemd 模板
│   └── docker-compose.yml             # 兼容入口（include 根目录 compose）
├── client-configs/
│   └── mcp-snippets.json              # 多端通用脱敏 MCP 接入模板
├── docs/
│   ├── USER_MANUAL.md                        # 产品使用手册（Markdown）
│   ├── Personal-Memory-MCP-User-Manual.docx  # 产品使用手册（Word）
│   ├── memory-flow-interactive.html          # 动态交互式架构图（4 大场景可演示）
│   ├── assets/architecture-flow.svg          # 高清静态架构全景图（SVG）
│   ├── PRD.md                                # 产品需求文档（Markdown）
│   ├── SPEC.md                               # 技术规格说明书（Markdown）
│   ├── Personal-Memory-MCP-PRD.docx          # 产品需求文档（Word）
│   └── Personal-Memory-MCP-SPEC.docx         # 技术规格说明书（Word）
└── .github/workflows/ci.yml           # GitHub Actions 自动化测试与镜像构建 CI
```

## License

[MIT](./LICENSE)
