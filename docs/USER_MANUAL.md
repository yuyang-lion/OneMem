# OneMem（一忆 · 跨端 AI 长期记忆中枢） — 产品使用手册（User Manual v2.2）

> 适用项目：**OneMem (Cross-Client AI Long-Term Memory MCP)**（`personal-memory-mcp` v2.0.0-weknora）
> 开源仓库：`https://github.com/yuyang-lion/OneMem`
> 在线安装向导：`https://yuyang-lion.github.io/OneMem/install-wizard.html`

图关系检索、项目专属权限、历史对话导入和后台生成的配置见 [项目功能指南](PROJECT_FEATURES.md)。扩展能力的实际验证状态见 [项目验收矩阵](PROJECT_BRIEF_SPEC.md#54-扩展能力验收)。

---

## 1. 产品简介

**OneMem (Cross-Client AI Long-Term Memory MCP)** 是一款**零外部依赖**（纯 Python 3.9+ 标准库）的跨多端 AI 长期记忆 MCP 网关服务。支持 **WeKnora**（混合语义检索，进阶）或本地 **SQLite**（零部署、1 分钟上手，新用户推荐）双存储后端，通过标准的 Model Context Protocol（JSON-RPC 2.0）为你的所有 AI 工具提供统一的长期记忆读写能力：

- **本地 7 端（macOS / Linux）**：Antigravity、OpenCode、Cursor、WorkBuddy、Paseo（Codex / Claude Code）、Claude Desktop、Gemini App、Muse AI、DeepSeek Harness (dsh)
- **手机 / 远程端（7×24 在线）**：ChatGPT Web / Desktop / iOS 及任意支持 Remote Streamable HTTP MCP 的客户端

---

## 2. 系统架构与动态记忆流转全景

![Memory Flow Interactive 架构全景图](./assets/architecture-flow.svg)

> **交互式动态架构图**：在浏览器中直接打开本仓库的 [docs/memory-flow-interactive.html](./memory-flow-interactive.html)（或访问 GitHub Pages 链接），可点击 4 大场景标签及「下一步 / ▶ 演示」实时查看每一步的数据流向与工具调用。

### 2.1 核心组件拓扑

| 组件模块 | 部署位置 | 核心职责 |
| :--- | :--- | :--- |
| **本地 7 端客户端** | 个人电脑（macOS / Linux） | 通过 `stdio` 或远程 HTTPS API 调用 MCP 工具，在对话中无感读写记忆 |
| **手机 / ChatGPT 端** | iOS / Web / 任意远程设备 | 通过 `HTTPS + Bearer Token` 直连云端网关，Mac 彻底关机时照常读写 |
| **Tailscale Funnel / Caddy** | 云主机公网入口（443） | 自动签发正式 Let's Encrypt HTTPS 证书并将 `/memory-mcp` 或 `/mcp` 反代至本机 `:3789` |
| **Memory MCP v2.0** | 云主机 Docker / systemd（`:3789`）或本地 `stdio` | 写前敏感凭据拦截、按类型和范围查重、确认式合并、归档与恢复 |
| **存储后端（二选一）** | `MEMORY_BACKEND=weknora`（缺省）或 `sqlite` | **WeKnora**：`127.0.0.1:8080` 内网直连 + Vector/BM25 混合语义检索；**SQLite**：本地单文件 + WAL + FTS5 trigram / `LIKE` 回退 |

### 2.2 动态架构图四大核心场景详解

#### 场景 1：自动读取（新会话无缝加载背景）

| 步骤 | 阶段名称 | 详细流转说明 | 核心调用 / 返回 |
| :--- | :--- | :--- | :--- |
| **步骤 1/3** | 新会话触发自动读取 | 在 Antigravity / OpenCode / WorkBuddy / Cursor 提问涉及个人偏好或历史项目时，全局规则自动触发记忆读取，无需手动输入 `/` 命令。 | `memory_get_core_profile()` |
| **步骤 2/3** | 内网低延迟检索 WeKnora | Memory MCP v2.0 通过 `127.0.0.1:8080` 内网回环读取核心画像前 1,500 字和最多 30 条近期目录，并按需发起 Vector + BM25 混合语义检索。 | `memory_search(query, type?, top_k=5)` |
| **步骤 3/3** | 上下文注入完成 | WeKnora 按需继续返回画像片段与相关历史记录，AI 立即掌握你的技术栈、沟通习惯与历史决策。 | `{ core_profile, total_memories, results[] }` |

#### 场景 2：自动写入查重（防写烂与凭据拦截）

| 步骤 | 阶段名称 | 详细流转说明 | 核心调用 / 返回 |
| :--- | :--- | :--- | :--- |
| **步骤 1/3** | 识别高价值信息触发沉淀 | 对话中出现新的长期偏好、架构决策（ADR）、排障 SOP 或你口头说「记住这个」时，AI 自动调用写入工具。 | `memory_upsert(type, title, content)` |
| **步骤 2/3** | 写前校验与查重 | OneMem 拦截可识别的敏感凭据，在同类型、同范围内查找候选。 | `memory_upsert` |
| **步骤 3/3** | 审阅后合并或更新 | 若返回 `needs_review`，先核对差异。确认后保存原文，等新稿可用再移出旧记录。 | `memory_merge_preview` / `memory_merge_commit` |

#### 场景 3：冲突淘汰（偏好变更与旧决策下线）

| 步骤 | 阶段名称 | 详细流转说明 | 核心调用 / 返回 |
| :--- | :--- | :--- | :--- |
| **步骤 1/3** | 定位过时的旧文档 `doc_id` | 当你决定切换技术栈或推翻旧方案时，AI 先调用 `memory_list` 或 `memory_search` 精准找到需要淘汰的旧文档 ID。 | `memory_list(prefix="[L2-ADR]")` |
| **步骤 2/3** | 写入新版后移出旧记录 | 在相同已知类型和范围内，明确替换不同标题时写入带 `Supersedes` 的新记录，再移出旧记录。同名变更需要先预览与确认。 | `memory_supersede(old_doc_id, title, content, reason)` |
| **步骤 3/3** | 写入带演进说明的新版 | 新文档自动记录 `Supersedes: <old_doc_id>` 与替代原因。使用返回的 `delete_status` 核对旧记录是否已移出。 | `{ action: "superseded", deleted_old_doc_id, new_doc_id }` |

#### 场景 4：Mac 关机手机用（7×24 云端远程直连）

| 步骤 | 阶段名称 | 详细流转说明 | 核心调用 / 返回 |
| :--- | :--- | :--- | :--- |
| **步骤 1/3** | 手机 / ChatGPT 发起请求 | 外出或 Mac 彻底关机时，在 iPhone / ChatGPT Web / 任意支持 Remote MCP 的客户端携带 `Authorization: Bearer <token>` 请求公网端点。 | `POST https://<your-host>/memory-mcp` |
| **步骤 2/3** | HTTPS 证书终结 + Token 鉴权 | Tailscale Funnel（443）或 Caddy 自动签发 Let's Encrypt 正式证书并反代至本机 `:3789`；MCP 网关执行 `hmac.compare_digest` 恒定时间校验，非法请求直接返回 `HTTP 401`。 | `TLS 443 -> 127.0.0.1:3789 (401 on invalid)` |
| **步骤 3/3** | 云端同机内网读写 WeKnora | Docker / systemd 常驻的 Memory MCP 直接通过 `127.0.0.1:8080` 内网读写同机 WeKnora。手机端写入的记忆在索引可用后能从电脑端检索。 | `127.0.0.1:8080 -> 200 OK JSON-RPC 2.0` |

### 2.3 AI 记忆文档判定与路由动态架构图（什么存、什么不存）

![AI 记忆文档判定与路由动态架构图](./assets/memory-decision-flow.svg)

> **交互式动态判定演示**：在浏览器打开 [docs/memory-decision-flow.html](./memory-decision-flow.html)（支持中/英/韩/俄/日五语言切换），可点击「长期偏好」「整份 PRD/手册」「推翻旧决策」「含敏感凭据」4 个真实场景逐步演示 AI 的三道判定门控：

1. **① 敏感凭据门控（硬拦截）**：命中 `sk-*`、`sk_live_*`、`ghp_*`、`AIza*`、`AKIA*`、`xox*-`、`mmcp_`、JWT、带凭据 DB URI、私钥或明文密码/API Key 时，服务端直接返回 `Refused`，命中的内容不会写入存储后端。
2. **② 长期价值与信噪比判断（防记忆污染）**：整份 PRD / SPEC / 使用手册 / 源码 / 一次性流水账不整篇写入 `mem`（留在 GitHub 仓库或独立项目库），仅在需要跨端记忆时提炼 200 字左右 `[L3-Project]` 浓缩卡片。
3. **③ L0–L4 分层与冲突路由**。新增使用 `memory_upsert`，收到待审阅差异时等用户确认。明确推翻不同标题的历史决策时，先用 `memory_list` 找到同范围的旧记录，再用 `memory_supersede`。

---

## 3. 五层记忆模型说明

系统在单个 WeKnora 知识库（建议命名 `mem`）内，通过标题前缀实现严格分层：

| 层级前缀 | 对应 `type` | 适用内容 | 更新策略 |
| :--- | :--- | :--- | :--- |
| `[L0-Profile]` | `profile` | 个人核心画像（身份、常用技术栈、本机环境、长期原则） | 固定单文档 `[L0-Profile] 个人核心画像`，同名变更须确认 |
| `[L1-Pref]` | `preference` / `habit` | 沟通偏好、代码风格、工作习惯、AI 协作规范 | 同类型同范围的同名变更需要确认 |
| `[L2-ADR]` | `decision` | 关键架构决策记录（自动附加 `YYYY-MM-DD` 日期） | 推翻旧决策时调用 `memory_supersede` 淘汰旧版 |
| `[L3-Project]` | `project` | 跨会话项目上下文、关键架构总结、里程碑复盘 | 按项目名聚合，持续迭代更新 |
| `[L4-SOP]` | `playbook` | 可复用的排障手册、部署踩坑记录、标准操作流程 | 同范围的同名变更需要确认 |

---

## 4. 准备工作（选择存储后端）

- **方案 1：SQLite 零部署（推荐新用户，1 分钟上手）**：**无需任何准备工作**，安装脚本会自动创建 `memory.db`（FTS5 trigram + `LIKE` 回退）。注意：**不要用 iCloud / Dropbox 同步 `memory.db`**；如需跨设备共享，请通过 Docker / systemd 部署到一台服务器上，各端远程连接。
- **方案 2：WeKnora 知识库（进阶，混合语义检索）**：需自备 WeKnora 服务并准备以下 3 项参数（既有 WeKnora 用户无需改动）：
  1. **`WEKNORA_BASE_URL`**：WeKnora API 地址（同机裸机 `http://127.0.0.1:8080`，Docker 同机 `http://host.docker.internal:8080`，远程 `https://your-weknora-host`）。
  2. **`WEKNORA_API_KEY`**：WeKnora 控制台工作空间设置中获取的 API Key（用于 `X-API-Key` 请求头）。
  3. **`WEKNORA_KB_ID`**：在 WeKnora 中新建专用于记忆的知识库（推荐名称 `mem`），复制其 UUID。

---

## 5. 一键部署指南

### 方式 A：交互式一键脚本（最推荐）

```bash
git clone https://github.com/yuyang-lion/OneMem.git
cd OneMem
./install.sh
```

按屏幕提示先选择存储后端（`1) sqlite` 或 `2) weknora`），再选择部署方式（`1) docker`、`2) systemd` 或 `3) local`）。脚本将自动完成：
- 生成高强度随机 `MEMORY_MCP_TOKEN` 并以 `chmod 600` 权限写入 `.env`（选 SQLite 时自动设置 `MEMORY_DB_PATH`，无需填写任何 `WEKNORA_*`）；
- 校验后端可用性（WeKnora 连通性或 SQLite 数据库检查）与容器 `/health` 探活；
- 打印可直接粘贴的多端 MCP 配置。

> 也可直接打开 [在线安装向导](https://yuyang-lion.github.io/OneMem/install-wizard.html?lang=zh) 点选生成 `bash <(curl ...) --backend ... --mode ...` 命令。

每次安装选择一套方案。若保留的 `.env` 指向另一套方案，脚本会停止。确认重新配置后可切换方案，原有数据库或知识库中的记忆不会自动迁移。本地客户端配置使用所选安装目录的 `.env`。

### 方式 B：Docker Compose（推荐云主机 7×24）

```bash
cp .env.example .env && chmod 600 .env
# 编辑 .env 填入 WeKnora 参数与 MEMORY_MCP_TOKEN

# 启动 HTTP MCP（默认绑定 127.0.0.1:3789）
docker compose up -d

# 如需自带域名自动签发 Let's Encrypt HTTPS 证书：
# 先在 .env 中设置 MCP_DOMAIN=memory.yourdomain.com 并解析 DNS 到本机
docker compose --profile caddy up -d
```

### 方式 C：Linux 裸机 `systemd` + Tailscale Funnel（零 Docker）

```bash
./install.sh --mode systemd
# 通过 Tailscale Funnel 一键开启公网 HTTPS（自动签发正式证书）：
tailscale funnel --bg --https=443 --set-path /memory-mcp http://127.0.0.1:3789
```

### 方式 D：云平台一键托管（Render / Railway）

1. Fork 仓库 `https://github.com/yuyang-lion/OneMem`。
2. 在 **Render**（Blueprint 模式，自动读取 `render.yaml`）或 **Railway**（自动读取 `railway.json`）导入仓库。
3. 在平台环境变量面板填入 `WEKNORA_BASE_URL`、`WEKNORA_API_KEY`、`WEKNORA_KB_ID`，等待 `/health` 通过即可获得 HTTPS 公网端点。

### 方式 E：本地 `stdio` 模式（macOS / Linux）

```bash
cp .env.example .env && chmod 600 .env
python3 src/server.py --check   # 验证配置与 WeKnora 连通性
```

---

## 6. 多端客户端接入配置

### 6.1 Antigravity / Claude Desktop / Cursor / Gemini / Muse AI / dsh（本地 stdio）

```json
{
  "mcpServers": {
    "personal-memory": {
      "command": "python3",
      "args": ["/path/to/OneMem/src/server.py"]
    }
  }
}
```

### 6.2 OpenCode（本地 stdio）

```json
{
  "mcp": {
    "personal-memory": {
      "type": "local",
      "command": ["python3", "/path/to/OneMem/src/server.py"],
      "enabled": true
    }
  }
}
```

### 6.3 ChatGPT Web / iOS 及其他远程 MCP 客户端（Streamable HTTP）

- **Server URL**：`https://<your-domain-or-tailscale-host>/memory-mcp`（或 `/mcp`）
- **Authentication**：Bearer Token → 填入 `.env` 中的 `MEMORY_MCP_TOKEN`

### 6.4 Codex、WorkBuddy 与 Paseo

Codex 可将以下 TOML 加到 `~/.codex/config.toml`。安装脚本部署的用户应使用安装后的 `server.py` 绝对路径。

```toml
[mcp_servers.personal-memory]
command = "python3"
args = ["/path/to/OneMem/src/server.py"]
```

WorkBuddy 的本地 MCP 配置可使用 6.1 的 `mcpServers` 示例。Paseo 通过它启动的实际客户端接入 OneMem，例如 Codex 或 OpenCode。请检查该客户端读取的 MCP 配置和项目工作目录。

### 6.5 推荐配置的全局 AI 规则

OneMem 在 MCP 初始化时提供项目接续规则。可以把以下规则添加到客户端的 System Rules 或 Custom Instructions，供客户端在对话中使用。

```markdown
# 长期记忆规则
1. 当我明确说要继续某个项目时，先用项目的准确 `scope` 和任务调用 `memory_get_project_brief`。补查时给 `memory_search` 传相同的 `scope`。回源用 `memory_read_active`，传入来源 ID 和版本。答复给出下一步及来源 ID；证据不足、读取不完整或权限被拒时，说明能核对到哪里。项目记忆读取使用已接入的 OneMem 工具。
2. 当任务涉及我的个人偏好、本机环境、历史技术决策或跨项目背景时，自动调用 `memory_get_core_profile` 读取核心画像，或调用 `memory_search` 检索历史记忆。
3. 当我表达长期偏好、做出架构决策、解决可复用的问题，或说「记住这个」时，调用 `memory_upsert`。收到 `needs_review` 时展示差异，等我确认后再调用 `memory_merge_commit`。完成后告诉我已保存的标题。
4. 用户明确请求整理时，用 `memory_review` 生成指定项目的只读报告。由用户选定记录后，先预览，再等用户确认归档或合并。
5. 安全红线：严禁写入任何 API Key、密码、Cookie、Token、私钥等敏感凭据。
```

---

## 7. 在 AI 对话中管理记忆

### 7.1 继续读画像或浏览目录

新会话读取核心画像前 1,500 字和最近最多 30 条记忆目录。需要完整画像时，告诉 AI「继续读我的核心画像」。需要浏览更多项目时，可以说「按项目记忆列出 30 条，然后继续下一页」。AI 用返回的偏移或游标续读，分层计数由 `memory_stats` 按需获取。

### 7.2 整理一个项目的记忆

1. 告诉 AI「帮我整理项目 `project-A` 的记忆，先给我报告」。项目名要与保存记忆时的 `scope` 一致。
2. 查看归档候选、合并候选和待核对项。用 `next_cursor` 继续翻页，报告会比较本页和已扫描的较早记录，并在 `comparison_records` 列出候选组引用的前页来源。每次最多回读本页之前最近的 1,000 条目录记录。`comparison.complete` 为 `false` 时，按返回的原因说明覆盖缺口。90 天及以上未更新的记录单独列为待核对。
3. 需要更多结果时请 AI 继续查看。工具把 `next_cursor` 作为下一次请求的 `cursor`，保留相同的 `scope` 和页大小。报告只读取数据，显示扫描进度和跳过原因。

### 7.3 核对变更、合并与归档

- **同名更新**。AI 返回 `needs_review` 时，先核对差异，再决定合并、另存或取消。AI 在你确认后才提交原样草稿。
- **先看更新草稿**。从整理报告或搜索结果中选择同类型、同范围的 1–10 条活跃记忆，对 AI 说「按这些来源做一个只读更新草稿，我先核对」。客户端使用 `memory_merge_preview` 的 `draft_only: true` 模式。正文相同时可以直接生成草稿，正文有差异时先看出处，再决定草稿内容。
- **确认合并**。选定草稿后，客户端带上草稿和来源版本进入合并预览。若提示来源已变，重新查看材料。确认预览后才发布新稿并归档所选旧版。
- **主动归档**。对 AI 说「归档第 1、3 条，先让我核对」。每批最多 30 条。确认后逐条执行，预览后改过的记录需要重新核对。结果为 `pending` 时，用同一预览重试。

### 7.4 查看和恢复归档

对 AI 说「列出归档记忆」或「查看归档编号对应的原文」。确定要恢复哪一版后，用该 `archive_id` 恢复。若当前已有同名版本，先比较原文并确认要替换哪条。重试使用相同参数。WeKnora 恢复后的记录可能需要等待索引。

SQLite 把原文和操作记录保存在同一个数据库。WeKnora 需配置独立的 `WEKNORA_ARCHIVE_KB_ID`，并持久化 `MEMORY_ARCHIVE_STATE_PATH`。将客户端连到同一个 OneMem 服务，再跨端确认或重试同一项操作。

### 7.5 启用定期整理提醒

先用当前部署的配置试跑一次。将 `project-A` 换成记忆中保存的项目范围。

```bash
python3 src/server.py --env-file .env --review-reminder project-A --reminder-dir ./data/reviews
```

打开输出指向的 JSON 报告，核对归档候选、跨页合并候选和待核对项。每次运行都会保存该项目的最新报告。只有发现待处理事项或扫描不完整时才会输出提醒。扫描不完整时可根据 `issues` 查原因，页数不足时可通过 `--reminder-max-pages` 调高上限。收到提醒后，在 AI 客户端选定记录并核对预览，再确认归档或合并。

例如，在部署机器的用户 crontab 添加下列内容，每周一按该机器的本地时间 09:00 运行。按安装位置替换路径。配置邮件投递的 cron 可以把命令输出发给 `MAILTO` 指定的地址。

```cron
MAILTO=you@example.com
0 9 * * 1 cd /opt/onemem && /usr/bin/python3 src/server.py --env-file .env --review-reminder project-A --reminder-dir /opt/onemem/data/reviews
```

对于 Docker 部署，可让宿主机调度以下命令，报告保存在现有数据卷。对不同部署使用独立的报告目录。

```bash
docker compose exec -T personal-memory-mcp python3 /app/server.py --review-reminder project-A --reminder-dir /app/data/reviews
```

共享安装可在 `.env` 中设置 `MEMORY_REVIEW_WEBHOOK_URL`，把摘要发给通知服务。Docker 需要重新创建容器以加载新增的环境变量。接收端需支持带 `text` 字段的 HTTPS JSON POST。摘要包含项目名、候选数量和覆盖提示，原文和候选明细留在本地报告。启用项目清单时可通过调度器收集标准输出或读取保存的报告。

### 7.6 项目语义召回与大库查询

使用 WeKnora 时，可以说「在项目蓝仓里按语义查找机房中断时如何维持服务」。客户端可调用 `memory_search({"scope":"蓝仓","query":"机房中断时如何维持服务","semantic":true})`。项目简报也可同时传 `task` 和 `semantic: true`。引用前，用结果中的 `scope`、`doc_id` 和 `revision` 读取原文。

SQLite 超过 1,000 条目录记录时，检索直接按精确项目范围定位，再对项目内的文本排序。现有 SQLite 库可运行 `python3 src/server.py --check` 建立项目索引。WeKnora 大库带查询时会从索引补充目录上限之外的候选，再核对每条原文。`partial` 表示可用证据仅覆盖部分记录，`recall.status` 提供索引阶段的状态。

WeKnora 部署配置了重排模型时，可在上述调用中加入 `"rerank":true`，让模型按任务相关性重排已核验候选。通过 `rerank.status` 核对模型是否成功。WeKnora 重排不可用时会保留基础排序。SQLite 始终使用本地词法排序，客户端工具清单只提供 SQLite 可用的参数。

### 7.7 自动刷新项目简报

```bash
python3 src/server.py --env-file .env --refresh-project 蓝仓 --refresh-interval 60
```

命令启动后立即核对一次，每轮结束后等 60 秒再读。写入、更新、归档和恢复等跨客户端变更会反映在下一轮读取的简报里。简报默认保存在 `~/.config/memory-mcp/project-briefs`，也可用 `--refresh-dir` 指定目录。无变化时沿用原文件，遇到读故障时文件会显示本次的 `partial` 或 `unavailable` 状态。按 **Ctrl+C** 结束持续刷新。省略 `--refresh-interval` 可执行一次，便于交给 cron 或 systemd timer。

---

## 8. 日常运维与数据灾备

| 操作目标 | 命令 | 说明 |
| :--- | :--- | :--- |
| 诊断配置与连通性 | `make check` 或 `python3 src/server.py --check` | 校验 `.env` 必填项并实测后端（WeKnora 文档数 / SQLite 检索模式与记忆条数） |
| 生成新 Bearer Token | `make token` 或 `python3 src/server.py --generate-token` | 生成高强度随机 `mmcp_` 令牌 |
| 单向只读 Markdown 备份 | `make backup` 或 `python3 src/backup_to_markdown.py` | 将 WeKnora 全部记忆导出为本地 `.md` 文件（默认 `./backups`） |
| SQLite 数据库备份 | SQLite CLI 的 `.backup` 命令 | 备份 `MEMORY_DB_PATH` 指定的数据库文件 |
| 运行单元测试 | `make test` | 运行全部零依赖 `unittest` 套件 |
| 查看容器日志 | `make logs` | 实时查看 Docker Compose 运行日志 |

---

### 更新后的连接验证

1. 更新客户端实际启动的 OneMem 安装目录。扩展版的对话导入会使用同目录的 `history_import.py`。本地 stdio 客户端重新连接 MCP 或启动新会话，HTTP 部署重启 OneMem 服务。
2. 用 `tools/list` 核对当前部署。首版试点有 16 个工具，扩展版有 21 个，并新增 `memory_graph_retrieve`、`memory_history_search`、`memory_read_history`、`memory_queue_generation` 和 `memory_generation_status`。`/health` 用于在线检查。
3. 用一个已有项目调用 `memory_get_project_brief({"scope":"project-A"})`，检查来源与读取状态。用简报中的范围、文档 ID 和版本调用 `memory_read_active`，核对原文。远程客户端使用已配置的 HTTPS 地址及 Bearer Token。

## 9. 常见问题排查（FAQ）

1. **`--check` 报错 `Missing or placeholder configuration`**
   - 仅 `weknora` 后端需要填写 `WEKNORA_BASE_URL`、`WEKNORA_API_KEY`、`WEKNORA_KB_ID`；若想零配置本地体验，请在 `.env` 中设置 `MEMORY_BACKEND=sqlite`。
   - 若通过 Tailscale 访问 WeKnora，可把 `WEKNORA_BASE_URL` 配置为节点的 Tailscale IP 和服务端口。OneMem 直接连接这个 IP，其他地址沿用系统代理设置。
2. **远程 HTTP 请求返回 `401 Unauthorized`**
   - 请检查客户端请求头是否为 `Authorization: Bearer <令牌>`。共享安装使用 `.env` 的令牌，启用项目清单的安装使用目标项目的令牌。
3. **自签名证书环境报 `SSL: CERTIFICATE_VERIFY_FAILED`**
   - 在 `.env` 中设置 `WEKNORA_VERIFY_SSL=false` 并重启服务。
4. **写入时报错 `Refused: potential secret/credential detected`**
   - 触发了写前安全门控（检测到 `sk-*`、`sk_live_*`、`ghp_*`、`AIza*`、`AKIA*`、`xox*-`、`mmcp_`、JWT、带凭据数据库连接串、私钥或明文密码）。请脱敏替换后再写入。
5. **Docker 内连接宿主机 WeKnora 失败**
   - 请在 `.env` 中将 `WEKNORA_BASE_URL` 设为 `http://host.docker.internal:8080`（根目录 `docker-compose.yml` 已配置 `host-gateway` 映射，Linux 与 macOS 均适用）。
